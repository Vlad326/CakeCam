# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Run inference in a separate process to avoid GUI contention for the GIL and isolate model
failures. Shared memory holds the latest frame. The control queue carries settings and the
result queue returns boxes, FPS and status. Load ML libraries only in the worker.
"""

from __future__ import annotations

import collections
import multiprocessing as mp
import os
import queue
import re
import time
from dataclasses import dataclass, field
from multiprocessing import shared_memory
from pathlib import Path
from typing import Callable, Optional

import numpy as np

# Keep low-confidence detections for recording. Apply UI confidence later for preview and
# switching. Zero floods max_det with noise.
RAW_CONF = 0.001
# Match Ultralytics NMS defaults in OpenVINO.
NMS_IOU = 0.7
MAX_DET = 300


@dataclass(frozen=True)
class DetectorConfig:
    model_path: str
    conf: float
    imgsz: tuple[int, int]   # Width and height in UI order
    # Mask outside the arena rectangle only for inference.
    roi: Optional[tuple[int, int, int, int]] = None
    # Unknown backend keys from older configurations default to auto.
    backend: str = "auto"


def apply_roi_mask(frame: np.ndarray, roi: Optional[tuple[int, int, int, int]]) -> None:
    """Black out pixels outside the ROI in a writable frame copy."""
    if roi is None:
        return
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = roi
    x1, x2 = max(0, min(int(x1), w)), max(0, min(int(x2), w))
    y1, y2 = max(0, min(int(y1), h)), max(0, min(int(y2), h))
    if x2 <= x1 or y2 <= y1:   # An empty ROI leaves no visible input.
        frame[:] = 0
        return
    if x1 > 0:
        frame[:, :x1] = 0
    if x2 < w:
        frame[:, x2:] = 0
    if y1 > 0:
        frame[:y1, :] = 0
    if y2 < h:
        frame[y2:, :] = 0


@dataclass(frozen=True)
class Detection:
    x1: float
    y1: float
    x2: float
    y2: float
    conf: float
    label: str

    @property
    def center(self) -> tuple[float, float]:
        return (self.x1 + self.x2) / 2, (self.y1 + self.y2) / 2


@dataclass
class DetectorState:
    status: str = "off"        # off | loading | ready | error
    message: str = ""          # Status or error details
    device: str = ""
    fps: float = 0.0
    detections: list[Detection] = field(default_factory=list)       # At or above UI confidence
    frame_seq: int = -1        # Frame ID for detections
    raw: list[Detection] = field(default_factory=list)              # All boxes above RAW_CONF
    # Active backend for the status bar, empty until loaded.
    backend: str = ""


class Detector:
    """GUI interface to the latest frame and asynchronous results."""

    def __init__(self) -> None:
        ctx = mp.get_context("spawn")
        self._ctrl = ctx.Queue()
        self._res = ctx.Queue()
        self._seq = ctx.Value("q", -1, lock=False)   # Shared frame ID
        self._lock = ctx.Lock()                       # Frame access lock
        self._proc = ctx.Process(target=_worker, args=(self._ctrl, self._res, self._seq, self._lock),
                                 name="CakeCam-YOLO", daemon=True)
        self._shm: Optional[shared_memory.SharedMemory] = None
        # Keep the previous block alive across one resize. Windows deletes it when the last
        # handle closes.
        self._shm_prev: Optional[shared_memory.SharedMemory] = None
        self._shape: Optional[tuple[int, ...]] = None
        self._config: Optional[DetectorConfig] = None
        self._last_seq: Optional[int] = None
        self._state = DetectorState()
        # Keep every returned detection batch for the recorder.
        self._results: collections.deque = collections.deque(maxlen=512)

    def start(self) -> None:
        self._proc.start()

    def configure(self, config: DetectorConfig) -> None:
        if config != self._config:
            self._config = config
            self._ctrl.put(("config", config))

    def submit(self, frame: Optional[np.ndarray], seq: int) -> None:
        if seq == self._last_seq:
            return
        self._last_seq = seq
        if frame is None:
            if self._shape is not None:
                self._shape = None
                self._ctrl.put(("noframe",))
            return
        frame = np.ascontiguousarray(frame, dtype=np.uint8)
        if frame.shape != self._shape:
            # Allocate a new block on resize. The worker retains its handle until notified.
            if self._shm_prev is not None:
                self._shm_prev.close()
            self._shm_prev = self._shm
            self._shm = shared_memory.SharedMemory(create=True, size=frame.nbytes)
            self._shape = frame.shape
            self._ctrl.put(("shm", self._shm.name, frame.shape))
        view = np.ndarray(self._shape, np.uint8, buffer=self._shm.buf)
        with self._lock:
            view[:] = frame
            self._seq.value = seq

    def state(self) -> DetectorState:
        # Drain pending results and display the latest.
        while True:
            try:
                st = self._res.get_nowait()
            except queue.Empty:
                break
            if st.status == "ready" and st.frame_seq != self._state.frame_seq:
                self._results.append((st.frame_seq, st.raw))
            self._state = st
        if not self._proc.is_alive() and self._proc.exitcode is not None:
            self._state = DetectorState("error", f"detector process exited ({self._proc.exitcode})")
        return self._state

    def take_results(self) -> list[tuple[int, list[Detection]]]:
        """Return frame IDs and raw boxes for all results received since the last call."""
        out = list(self._results)
        self._results.clear()
        return out

    def stop(self) -> None:
        try:
            self._ctrl.put(("stop",))
            self._proc.join(timeout=3.0)
        finally:
            if self._proc.is_alive():
                self._proc.terminate()
            for blk in (self._shm, self._shm_prev):
                if blk is not None:
                    blk.close()
                    try:
                        blk.unlink()
                    except FileNotFoundError:
                        pass


# Detector process

def _worker(ctrl, res, seq_val, lock) -> None:
    """Run inference. Import the selected backend lazily in _load_model."""
    cfg: Optional[DetectorConfig] = None
    shm: Optional[shared_memory.SharedMemory] = None
    view: Optional[np.ndarray] = None
    model, loaded_key = None, None
    state = DetectorState()
    last_seq = -1
    fps_t0, fps_n = time.monotonic(), 0

    def send(**kw) -> None:
        for k, v in kw.items():
            setattr(state, k, v)
        res.put(DetectorState(
            status=state.status, message=state.message, device=state.device, fps=state.fps,
            detections=list(state.detections), frame_seq=state.frame_seq,
            raw=list(state.raw), backend=state.backend))

    while True:
        # Poll immediately when a frame is ready. Otherwise wait 2 ms with a model or 50 ms
        # without one.
        msgs = []
        frame_waiting = model is not None and view is not None and seq_val.value != last_seq
        try:
            if not frame_waiting:
                msgs.append(ctrl.get(timeout=0.002 if model is not None else 0.05))
            while True:
                msgs.append(ctrl.get_nowait())
        except queue.Empty:
            pass
        for m in msgs:
            if m[0] == "stop":
                if shm is not None:
                    shm.close()
                return
            if m[0] == "config":
                cfg = m[1]
            elif m[0] == "shm":
                if shm is not None:
                    view = None
                    shm.close()
                    shm = None
                try:
                    shm = shared_memory.SharedMemory(name=m[1])
                    view = np.ndarray(m[2], np.uint8, buffer=shm.buf)
                except FileNotFoundError:
                    # Two quick resizes may invalidate a block before the worker opens it.
                    shm, view = None, None
                last_seq = -1
            elif m[0] == "noframe":
                view = None
                send(detections=[], raw=[])
        if cfg is None:
            continue

        # Reload on path, backend or image size changes. OpenVINO compiles for a specific
        # input shape.
        key = (cfg.model_path, cfg.backend, cfg.imgsz)
        if key != loaded_key:
            model, loaded_key = None, key
            if not cfg.model_path:
                send(status="off", message="no model", detections=[], raw=[], fps=0.0,
                     device="", backend="")
                continue
            if not os.path.exists(cfg.model_path):
                send(status="error", message="model file not found", detections=[], raw=[], fps=0.0,
                     device="", backend="")
                continue
            def loading(kind: str) -> None:
                # Report the backend and device being loaded.
                send(status="loading", message=os.path.basename(cfg.model_path),
                     detections=[], raw=[], fps=0.0, device="", backend=kind)
            model, err = _load_model(cfg.model_path, cfg.imgsz, cfg.backend, loading)
            if model is None:
                send(status="error", message=err, detections=[], raw=[], fps=0.0,
                     device="", backend="")
                continue
            print(f"Detector backend: {model.backend} on {model.device}: {cfg.model_path}")
            send(status="ready", message=os.path.basename(cfg.model_path), device=model.device,
                 backend=model.backend)
            fps_t0, fps_n = time.monotonic(), 0
        if model is None or view is None or seq_val.value == last_seq:
            continue

        # Latest frame
        with lock:
            seq = seq_val.value
            frame = view.copy()
        last_seq = seq
        apply_roi_mask(frame, cfg.roi)
        try:
            dets = model.predict(frame, cfg.imgsz)
        except Exception as ex:   # For example, an incompatible input size
            print(f"WARNING: YOLO inference failed: {ex}")
            label = "OpenVINO" if model.backend == "openvino" else "YOLO"
            send(status="error", message=f"{label}: inference failed: {ex}",
                 detections=[], raw=[])
            time.sleep(0.5)
            continue

        fps_n += 1
        now = time.monotonic()
        if now - fps_t0 >= 1.0:
            state.fps = fps_n / (now - fps_t0)
            fps_t0, fps_n = now, 0
        send(status="ready", message=os.path.basename(cfg.model_path), frame_seq=seq, raw=dets,
             detections=[d for d in dets if d.conf >= cfg.conf])


# Model loading

class _UltralyticsModel:
    """Wrap ultralytics.YOLO and return a list of detections."""

    def __init__(self, model, device, device_name: str, backend: str) -> None:
        self._model = model
        self._device = device
        self.device = device_name
        self.backend = backend

    def predict(self, frame: np.ndarray, imgsz: tuple[int, int]) -> list[Detection]:
        w, h = imgsz
        r = self._model.predict(frame, imgsz=[h, w], conf=RAW_CONF, verbose=False,
                                device=self._device)[0]
        dets: list[Detection] = []
        if r.boxes is not None and len(r.boxes):
            xyxy = r.boxes.xyxy.cpu().numpy()
            confs = r.boxes.conf.cpu().numpy()
            cls = r.boxes.cls.cpu().numpy().astype(int)
            for (x1, y1, x2, y2), c, k in zip(xyxy, confs, cls):
                dets.append(Detection(float(x1), float(y1), float(x2), float(y2), float(c),
                                      str(r.names.get(int(k), k))))
        return dets


class _OpenVINOModel:
    """Handle letterboxing and YOLO output decoding for OpenVINO."""

    def __init__(self, compiled, input_hw: tuple[int, int], names: dict[int, str],
                 device_name: str, layout: str = "NCHW", channels: int = 3,
                 dtype: str = "float32") -> None:
        self._compiled = compiled
        self._input_name = compiled.input(0).get_any_name()
        self._output = compiled.output(0)
        self._input_hw = input_hw          # Network order is height then width.
        self._layout = layout              # Detect NCHW or NHWC layout.
        self._channels = channels          # Grayscale, RGB or RGBA
        self._dtype = dtype                # float32 | float16 | uint8
        self._names = names
        self.device = device_name
        self.backend = "openvino"

    def predict(self, frame: np.ndarray, imgsz: tuple[int, int]) -> list[Detection]:
        import cv2

        orig_h, orig_w = frame.shape[:2]
        th, tw = self._input_hw
        ratio = min(tw / orig_w, th / orig_h)
        nw = max(1, int(round(orig_w * ratio)))
        nh = max(1, int(round(orig_h * ratio)))

        # Preserve aspect ratio and pad with gray 114 as in Ultralytics.
        dw, dh = (tw - nw) // 2, (th - nh) // 2
        if self._channels == 1:
            # Use one channel for grayscale models.
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            resized = cv2.resize(gray, (nw, nh), interpolation=cv2.INTER_LINEAR)
            canvas = np.full((th, tw), 114, np.uint8)
            canvas[dh:dh + nh, dw:dw + nw] = resized
            data = canvas
        else:
            resized = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_LINEAR)
            canvas = np.full((th, tw, 3), 114, np.uint8)
            canvas[dh:dh + nh, dw:dw + nw] = resized
            # Convert BGR to RGB for standard ONNX exports.
            data = canvas[:, :, ::-1]
            if self._channels == 4:
                # Use opaque alpha for four-channel inputs.
                alpha = np.full((th, tw, 1), 255, np.uint8)
                data = np.concatenate([data, alpha], axis=2)

        # Normalize according to the model input type.
        if self._dtype in ("uint8", "int8", "u8", "i8"):
            blob = data
        else:
            blob = data.astype(np.float32) / 255.0
            if self._dtype in ("float16", "f16"):
                blob = blob.astype(np.float16)

        if self._channels == 1:
            blob = blob[None, :, :, None] if self._layout == "NHWC" else blob[None, None]
        else:
            blob = blob[None] if self._layout == "NHWC" else blob.transpose(2, 0, 1)[None]
        blob = np.ascontiguousarray(blob)
        result = self._compiled({self._input_name: blob})
        return self._decode(result[self._output], orig_w, orig_h, ratio, dw, dh)

    def _decode(self, out, orig_w: int, orig_h: int, ratio: float,
                dw: int, dh: int) -> list[Detection]:
        arr = np.asarray(out)
        if arr.ndim == 3:
            arr = arr[0]
        if arr.ndim != 2 or arr.size == 0:
            return []
        # Convert both Ultralytics output orientations to rows of detections.
        if arr.shape[0] < arr.shape[1]:
            arr = arr.T
        if arr.shape[1] < 5:
            return []

        names = self._names
        boxes = None
        # Exports with built-in NMS return [N, 6] with xyxy, score and class.
        if arr.shape[1] == 6 and arr.shape[0] <= 1000:
            boxes = arr[:, :4].astype(np.float32)
            conf = arr[:, 4].astype(np.float32)
            cls = arr[:, 5].astype(np.int64)
        else:
            # YOLOv8/v11 use 4 + nc values. YOLOv5 adds objectness.
            has_obj = bool(names) and arr.shape[1] == len(names) + 5
            if has_obj:
                scores = arr[:, 5:] * arr[:, 4:5]
            else:
                scores = arr[:, 4:]
            if scores.size == 0:
                return []
            cls = scores.argmax(axis=1)
            conf = scores[np.arange(scores.shape[0]), cls]
            boxes = None

        keep = conf >= RAW_CONF
        if not keep.any():
            return []
        if boxes is None:
            # Convert center and size to letterbox corners.
            xywh = arr[keep, :4].astype(np.float32)
            boxes = np.empty_like(xywh)
            boxes[:, 0] = xywh[:, 0] - xywh[:, 2] / 2
            boxes[:, 1] = xywh[:, 1] - xywh[:, 3] / 2
            boxes[:, 2] = xywh[:, 0] + xywh[:, 2] / 2
            boxes[:, 3] = xywh[:, 1] + xywh[:, 3] / 2
        else:
            boxes = boxes[keep]
        conf = conf[keep].astype(np.float32)
        cls = cls[keep].astype(np.int64)

        # Map letterbox coordinates to source pixels.
        boxes[:, [0, 2]] = (boxes[:, [0, 2]] - dw) / ratio
        boxes[:, [1, 3]] = (boxes[:, [1, 3]] - dh) / ratio
        boxes[:, [0, 2]] = boxes[:, [0, 2]].clip(0, orig_w)
        boxes[:, [1, 3]] = boxes[:, [1, 3]].clip(0, orig_h)

        idx = _nms(boxes, conf, cls, NMS_IOU)[:MAX_DET]
        dets: list[Detection] = []
        for i in idx:
            k = int(cls[i])
            label = str(names.get(k, k)) if names else str(k)
            dets.append(Detection(float(boxes[i, 0]), float(boxes[i, 1]),
                                  float(boxes[i, 2]), float(boxes[i, 3]),
                                  float(conf[i]), label))
        return dets


def _nms(boxes: np.ndarray, scores: np.ndarray, classes: np.ndarray,
         iou_thres: float) -> np.ndarray:
    """Apply class-aware NMS for OpenVINO. Ultralytics handles its own NMS."""
    if len(boxes) == 0:
        return np.empty(0, dtype=int)
    areas = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
    order = np.argsort(scores)[::-1]
    keep: list[int] = []
    for c in np.unique(classes):
        idx = order[classes[order] == c]
        while idx.size:
            i = int(idx[0])
            keep.append(i)
            if idx.size == 1:
                break
            rest = idx[1:]
            xx1 = np.maximum(boxes[i, 0], boxes[rest, 0])
            yy1 = np.maximum(boxes[i, 1], boxes[rest, 1])
            xx2 = np.minimum(boxes[i, 2], boxes[rest, 2])
            yy2 = np.minimum(boxes[i, 3], boxes[rest, 3])
            inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
            iou = inter / np.maximum(areas[i] + areas[rest] - inter, 1e-6)
            idx = rest[iou <= iou_thres]
    return np.array(sorted(keep), dtype=int)


def _is_onnx(path: str) -> bool:
    return Path(path).suffix.lower() == ".onnx"


def _is_pt(path: str) -> bool:
    """Check the format for CPU-only Ultralytics inference."""
    return Path(path).suffix.lower() == ".pt"


def _is_yolo_native(path: str) -> bool:
    """Check for native Ultralytics weights."""
    return Path(path).suffix.lower() in (".pt", ".pth")


def _load_model(path: str, imgsz: tuple[int, int], preferred: str,
                on_attempt: Optional[Callable[[str], None]] = None):
    """Return the backend and error. Auto uses OpenVINO on CPU for ONNX and tries GPU then CPU
    for PyTorch. Report each attempt to the GUI. Reject incompatible formats without
    conversion.
    """
    preferred = (preferred or "auto").strip().lower()
    if preferred not in ("auto", "ultralytics", "ultralytics-cpu", "openvino"):
        preferred = "auto"

    suffix = Path(path).suffix.lower() or path
    # Route ONNX to OpenVINO and PT to Ultralytics.
    openvino_readable = _is_onnx(path)

    # Import only the backend needed for the selected format.
    if preferred == "ultralytics":
        if not _is_yolo_native(path):
            return None, (f"YOLO: unsupported model format: {suffix} "
                          "(use .pt or switch to OpenVINO for .onnx)")
        u_ok, u_err = _probe_ultralytics()
        if not u_ok:
            return None, f"YOLO: unavailable ({u_err})"
        order = ["ultralytics-gpu", "ultralytics-cpu"]
    elif preferred == "ultralytics-cpu":
        if not _is_pt(path):
            return None, (f"YOLO: unsupported model format: {suffix} "
                          "(use .pt)")
        u_ok, u_err = _probe_ultralytics()
        if not u_ok:
            return None, f"YOLO: unavailable ({u_err})"
        order = ["ultralytics-cpu"]
    elif preferred == "openvino":
        if not openvino_readable:
            return None, (f"OpenVINO: unsupported model format: {suffix} "
                          "(use .onnx)")
        ov_ok, ov_err = _probe_openvino()
        if not ov_ok:
            return None, f"OpenVINO: unavailable ({ov_err})"
        order = ["openvino"]
    elif openvino_readable:
        # Ultralytics CPU fallback applies only to PT weights.
        ov_ok, ov_err = _probe_openvino()
        if not ov_ok:
            return None, (f"OpenVINO: required for {suffix} ({ov_err})")
        order = ["openvino"]
    else:
        # Validate legacy paths before importing libraries.
        if not _is_yolo_native(path):
            return None, f"YOLO: unsupported model format: {suffix} (use .pt or .onnx)"
        u_ok, u_err = _probe_ultralytics()
        if not u_ok:
            return None, f"YOLO: unavailable ({u_err})"
        order = ["ultralytics-gpu", "ultralytics-cpu"] if _is_pt(path) else ["ultralytics-gpu"]

    errors: list[tuple[str, str]] = []
    for kind in order:
        if on_attempt is not None:
            on_attempt(kind)
        if kind == "ultralytics-gpu":
            backend, err = _load_ultralytics(path, gpu=True)
        elif kind == "ultralytics-cpu":
            backend, err = _load_ultralytics(path, gpu=False)
        else:
            backend, err = _load_openvino(path, imgsz)
        if backend is not None:
            return backend, ""
        print(f"Detector: {kind} unavailable: {err}")
        errors.append((kind, err))

    # Report the CPU attempt for manual Ultralytics selection and the last attempt otherwise.
    msg = errors[-1][1] if errors else "no backend could be initialized"
    if preferred in ("ultralytics", "ultralytics-cpu"):
        for kind, err in errors:
            if kind == "ultralytics-cpu":
                msg = err
                break
    if not msg.startswith(("cannot load model", "unsupported model format")):
        msg = f"cannot load model: {msg}"
    # Identify the failing backend in the status bar.
    label = "OpenVINO" if errors and errors[-1][0] == "openvino" else "YOLO"
    return None, f"{label}: {msg}"


def _probe_ultralytics() -> tuple[bool, str]:
    """Check whether the worker can import Ultralytics and PyTorch."""
    try:
        import torch  # noqa: F401
        from ultralytics import YOLO  # noqa: F401
        return True, ""
    except ImportError as ex:
        return False, f"ultralytics/torch not installed ({ex.name})"
    except Exception as ex:
        return False, f"ultralytics/torch import failed: {ex}"


def _probe_openvino() -> tuple[bool, str]:
    try:
        import openvino  # noqa: F401
        return True, ""
    except ImportError as ex:
        return False, f"openvino not installed ({ex.name})"
    except Exception as ex:
        return False, f"openvino import failed: {ex}"


def _ultralytics_device_used(model) -> tuple[Optional[bool], str]:
    """Check the actual PyTorch device after warm-up."""
    predictor = getattr(model, "predictor", None)
    device = getattr(predictor, "device", None)
    if device is None:
        return None, ""
    return str(device).startswith("cuda"), str(device)


def _load_ultralytics(path: str, gpu: bool):
    try:
        import torch
        from ultralytics import YOLO
    except ImportError as ex:
        return None, f"ultralytics/torch not installed ({ex.name})"
    try:
        if gpu:
            if not torch.cuda.is_available():
                return None, "CUDA is not available"
            device = 0
            name = torch.cuda.get_device_name(0)
            backend = "ultralytics-gpu"
        else:
            device = "cpu"
            # Explain when a CUDA build cannot use its driver.
            no_cuda = bool(torch.version.cuda) and not torch.cuda.is_available()
            name = "CPU (CUDA unavailable)" if no_cuda else "CPU"
            backend = "ultralytics-cpu"
        model = YOLO(path)
        # Warm up GPU allocation and cuDNN before timing inference.
        model.predict(np.zeros((64, 64, 3), np.uint8), imgsz=64, verbose=False, device=device)
        if gpu:
            # Allow fallback if the model ended up on CPU.
            on_gpu, detail = _ultralytics_device_used(model)
            if on_gpu is False:
                try:
                    torch.cuda.empty_cache()
                except Exception:
                    pass
                return None, f"ultralytics did not use GPU ({detail})"
        return _UltralyticsModel(model, device, name, backend), ""
    except Exception as ex:
        if gpu:
            # Release memory after failed CUDA initialization.
            try:
                torch.cuda.empty_cache()
            except Exception:
                pass
        return None, f"cannot load model: {ex}"


def _dim_value(dim) -> Optional[int]:
    """Return a static OpenVINO dimension or None for a dynamic axis."""
    try:
        if hasattr(dim, "is_dynamic") and dim.is_dynamic:
            return None
        return int(dim.get_length() if hasattr(dim, "get_length") else dim)
    except Exception:
        return None


def _openvino_input_info(model, imgsz: tuple[int, int]):
    """Return height, width, layout, static dimensions and channels. Fill dynamic axes from UI
    settings.
    """
    req_w, req_h = imgsz
    h, w = req_h, req_w
    layout = "NCHW"
    static_hw = None
    channels = 3
    try:
        dims = [_dim_value(d) for d in list(model.input(0).get_partial_shape())]
        if len(dims) != 4:
            return h, w, layout, static_hw, channels
        # Identify the channel axis from counts of 1, 3 or 4.
        if dims[3] in (1, 3, 4) and dims[1] not in (1, 3, 4):
            layout = "NHWC"
        # Default to the standard Ultralytics NCHW layout.
        if layout == "NHWC":
            channels = dims[3] if dims[3] else 3
            h = dims[1] if dims[1] else req_h
            w = dims[2] if dims[2] else req_w
            if dims[1] and dims[2]:
                static_hw = (dims[1], dims[2])
        else:
            channels = dims[1] if dims[1] else 3
            h = dims[2] if dims[2] else req_h
            w = dims[3] if dims[3] else req_w
            if dims[2] and dims[3]:
                static_hw = (dims[2], dims[3])
    except Exception:
        pass
    return h, w, layout, static_hw, channels


def _ov_input_dtype(model) -> str:
    """Return the OpenVINO input data type."""
    try:
        return str(model.input(0).get_element_type().get_type_name())
    except Exception:
        return "float32"


def _load_openvino(path: str, imgsz: tuple[int, int]):
    try:
        import openvino as ov
    except ImportError as ex:
        return None, f"openvino not installed ({ex.name})"
    try:
        core = ov.Core()
        p = Path(path)
        model_path, meta_path = _find_openvino_model(path)
        if model_path is None:
            suffix = Path(path).suffix.lower() or path
            return None, (f"unsupported model format: {suffix} "
                          "(use .onnx)")
        try:
            model = core.read_model(str(model_path))
        except Exception as ex:
            return None, f"cannot load model: {ex}"

        # Try reshaping static inputs to the requested size. Fall back to the exported dimensions.
        req_w, req_h = imgsz
        h, w, layout, static_hw, channels = _openvino_input_info(model, imgsz)
        if channels not in (1, 3, 4):
            return None, f"cannot load model: unsupported input channels ({channels})"
        if static_hw is not None and static_hw != (req_h, req_w):
            try:
                if layout == "NHWC":
                    shape = [1, req_h, req_w, channels]
                else:
                    shape = [1, channels, req_h, req_w]
                model.reshape(shape)
                h, w = req_h, req_w
            except Exception:
                pass

        names = _openvino_names(model, meta_path, model_path)
        dtype = _ov_input_dtype(model)

        # Force OpenVINO to use CPU so its device label stays distinct from CUDA.
        compiled = core.compile_model(model, "CPU")
        backend = _OpenVINOModel(compiled, (h, w), names, "OpenVINO (CPU)",
                                 layout, channels, dtype)
        # Warm-up validates input shape, data type and output parsing.
        backend.predict(np.zeros((h, w, 3), np.uint8), (w, h))
        return backend, ""
    except Exception as ex:
        return None, f"cannot load model: {ex}"


def _find_openvino_model(path: str):
    """Resolve an ONNX path for direct OpenVINO loading."""
    p = Path(path)
    if p.is_dir():
        return None, None
    if p.suffix.lower() == ".onnx":
        return p, p.parent / "metadata.yaml"
    return None, None


def _names_from_value(names) -> dict[int, str]:
    """Parse class names from a mapping, list or serialized mapping."""
    if isinstance(names, str):
        try:
            import ast
            names = ast.literal_eval(names)
        except Exception:
            return {}
    if isinstance(names, dict):
        return {int(k): str(v) for k, v in names.items()}
    if isinstance(names, (list, tuple)):
        return {i: str(v) for i, v in enumerate(names)}
    return {}


def _openvino_names(model, meta_path: Path, model_path: Path) -> dict[int, str]:
    """Look for labels in metadata.yaml, ONNX metadata and then rt_info."""
    names = _read_metadata_names(meta_path)
    if names:
        return names
    if model_path.suffix.lower() == ".onnx":
        names = _read_onnx_names(model_path)
        if names:
            return names
    try:
        labels = model.get_rt_info(["model_info", "labels"])
        if hasattr(labels, "value"):
            labels = labels.value
            if callable(labels):
                labels = labels()
        return _names_from_value(labels)
    except Exception:
        pass
    return {}


def _read_onnx_names(path: Path) -> dict[int, str]:
    """Read names embedded in ONNX metadata_props by Ultralytics."""
    try:
        import onnx
        model = onnx.load(str(path), load_external_data=False)
        for prop in model.metadata_props:
            if prop.key == "names":
                return _names_from_value(prop.value)
    except Exception:
        pass
    return {}


def _read_metadata_names(path: Path) -> dict[int, str]:
    if not path.is_file():
        return {}
    data = None
    try:
        import yaml
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception:
        data = None
    if isinstance(data, dict):
        names = _names_from_value(data.get("names"))
        if names:
            return names
    # Allow simple parsing when PyYAML is unavailable.
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    names = {}
    inside = False
    for line in text.splitlines():
        if not inside:
            if line.strip().startswith("names:"):
                rest = line.split(":", 1)[1].strip()
                if rest.startswith("{"):
                    for k, v in re.findall(r"(\d+)\s*:\s*([^,}]+)", rest):
                        names[int(k)] = v.strip().strip("'\"")
                    return names
                inside = True
            continue
        if not line.strip():
            continue
        if not line[0].isspace():
            break
        m = re.match(r"\s+(\d+)\s*:\s*(.+?)\s*$", line)
        if m:
            names[int(m.group(1))] = m.group(2).strip().strip("'\"")
    return names
