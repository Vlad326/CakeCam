# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Test detector lifecycle and state without PyTorch or live model inference."""

import importlib.util
import time

import numpy as np

from cakecam.detector import Detector, DetectorConfig, apply_roi_mask


def wait_state(det: Detector, status: str, message: str = "", timeout: float = 30.0):
    """Wait for the requested worker state and optional message fragment. Initial status is off."""
    t0 = time.monotonic()
    st = det.state()
    while time.monotonic() - t0 < timeout:
        st = det.state()
        if st.status == status and message in st.message and st.message:
            return st
        time.sleep(0.05)
    return st


def test_roi_mask_blacks_outside_rectangle():
    frame = np.full((10, 12, 3), 255, np.uint8)
    apply_roi_mask(frame, (2, 3, 8, 7))
    assert (frame[3:7, 2:8] == 255).all()
    assert not frame[:3].any() and not frame[7:].any()
    assert not frame[:, :2].any() and not frame[:, 8:].any()


def test_roi_mask_none_and_degenerate():
    frame = np.full((10, 12, 3), 255, np.uint8)
    apply_roi_mask(frame, None)
    assert (frame == 255).all()
    apply_roi_mask(frame, (5, 5, 5, 8))       # Empty rectangle
    assert not frame.any()


def test_states_without_model(tmp_path):
    det = Detector()
    det.start()
    try:
        det.configure(DetectorConfig("", 0.5, (640, 640)))
        st = wait_state(det, "off", "no model")
        assert st.status == "off" and st.message == "no model"

        det.configure(DetectorConfig(str(tmp_path / "missing.pt"), 0.5, (640, 640)))
        st = wait_state(det, "error", "not found")
        assert st.status == "error" and "not found" in st.message

        # Accept frames of different sizes even without a model.
        det.submit(np.zeros((48, 64, 3), np.uint8), 1)
        det.submit(np.zeros((96, 128, 3), np.uint8), 2)
        det.submit(None, 3)
    finally:
        det.stop()
    assert not det._proc.is_alive()


def test_bad_model_file_reports_error(tmp_path):
    fake = tmp_path / "fake.pt"
    fake.write_bytes(b"not a model")
    det = Detector()
    det.start()
    try:
        det.configure(DetectorConfig(str(fake), 0.5, (640, 640)))
        st = wait_state(det, "error", timeout=60.0)
        assert st.message
        assert st.status == "error"
        if importlib.util.find_spec("ultralytics") is None:
            assert "not installed" in st.message
        else:
            assert "cannot load model" in st.message
    finally:
        det.stop()


def test_survives_fast_frame_size_changes():
    """Rapid source resizes must not crash a worker that has yet to open shared memory."""
    det = Detector()
    det.start()
    try:
        det.configure(DetectorConfig("", 0.5, (640, 640)))
        sizes = [(1024, 1280), (720, 1280), (48, 64), (1024, 1280), (720, 1280)] * 4
        for seq, (h, w) in enumerate(sizes, start=1):
            det.submit(np.zeros((h, w, 3), np.uint8), seq)
        det.submit(None, len(sizes) + 1)
        det.submit(np.zeros((720, 1280, 3), np.uint8), len(sizes) + 2)
        time.sleep(1.0)
        assert det._proc.is_alive()
        assert det.state().status != "error"
    finally:
        det.stop()


def test_results_for_recording_are_unfiltered():
    """Record raw boxes and display only those above the threshold."""
    from cakecam.detector import Detection, Detector, DetectorState
    d = Detector()
    lo, hi = Detection(0, 0, 1, 1, 0.02, "Robot"), Detection(0, 0, 2, 2, 0.9, "Robot")
    d._res.put(DetectorState("ready", frame_seq=7, detections=[hi], raw=[lo, hi]))
    d._res.put(DetectorState("ready", frame_seq=7, detections=[hi], raw=[lo, hi]))   # Do not duplicate a frame on an FPS update.
    d._res.put(DetectorState("ready", frame_seq=8, detections=[], raw=[lo]))
    for _ in range(100):
        if d.state().frame_seq == 8:
            break
        time.sleep(0.01)
    assert d.state().detections == []
    assert d.take_results() == [(7, [lo, hi]), (8, [lo])]
    assert d.take_results() == []


def test_engine_rejected_before_backend_import(monkeypatch):
    """Reject unsupported legacy paths before loading libraries."""
    import cakecam.detector as det

    def unexpected_probe():
        raise AssertionError("Unsupported formats must not load inference libraries")

    monkeypatch.setattr(det, "_probe_ultralytics", unexpected_probe)
    monkeypatch.setattr(det, "_probe_openvino", unexpected_probe)
    for backend in ("auto", "ultralytics", "ultralytics-cpu", "openvino"):
        for path in ("robot.engine", "robot.ENGINE"):
            model, err = det._load_model(path, (640, 640), backend)
            assert model is None and "unsupported model format: .engine" in err


def test_auto_onnx_uses_openvino_only(monkeypatch):
    """Auto uses only OpenVINO for ONNX."""
    import cakecam.detector as det

    calls = []
    ov_model = object()

    monkeypatch.setattr(det, "_probe_openvino", lambda: (True, ""))

    def probe_ultralytics():
        raise AssertionError("Ultralytics must not be used for .onnx")

    monkeypatch.setattr(det, "_probe_ultralytics", probe_ultralytics)

    def load_openvino(path, imgsz):
        calls.append("openvino")
        return ov_model, ""

    monkeypatch.setattr(det, "_load_openvino", load_openvino)

    model, err = det._load_model("robot.onnx", (640, 640), "auto")
    assert model is ov_model and err == ""
    assert calls == ["openvino"]


def test_manual_ultralytics_cpu_rejects_onnx(monkeypatch):
    """Manual Ultralytics CPU accepts only PT."""
    import cakecam.detector as det

    monkeypatch.setattr(det, "_probe_ultralytics", lambda: (True, ""))

    def load_ultralytics(path, gpu):
        raise AssertionError("model must not be loaded")

    monkeypatch.setattr(det, "_load_ultralytics", load_ultralytics)

    model, err = det._load_model("robot.onnx", (640, 640), "ultralytics-cpu")
    assert model is None
    assert "unsupported model format" in err and ".pt" in err


def test_auto_pt_falls_back_to_cpu(monkeypatch):
    """Auto tries GPU then CPU for PT. OpenVINO cannot load it."""
    import cakecam.detector as det

    calls = []
    cpu_model = object()

    monkeypatch.setattr(det, "_probe_ultralytics", lambda: (True, ""))

    def load_ultralytics(path, gpu):
        calls.append("ultralytics-gpu" if gpu else "ultralytics-cpu")
        return (None, "CUDA is not available") if gpu else (cpu_model, "")

    def load_openvino(path, imgsz):
        raise AssertionError("OpenVINO must not be used for .pt")

    monkeypatch.setattr(det, "_load_ultralytics", load_ultralytics)
    monkeypatch.setattr(det, "_load_openvino", load_openvino)

    model, err = det._load_model("robot.pt", (640, 640), "auto")
    assert model is cpu_model and err == ""
    assert calls == ["ultralytics-gpu", "ultralytics-cpu"]


def test_manual_ultralytics_cpu_forces_cpu(monkeypatch):
    """Manual Ultralytics CPU never probes the GPU."""
    import cakecam.detector as det

    calls = []
    cpu_model = object()

    monkeypatch.setattr(det, "_probe_ultralytics", lambda: (True, ""))

    def load_ultralytics(path, gpu):
        calls.append("ultralytics-gpu" if gpu else "ultralytics-cpu")
        return cpu_model, ""

    def load_openvino(path, imgsz):
        raise AssertionError("OpenVINO must not be used here")

    monkeypatch.setattr(det, "_load_ultralytics", load_ultralytics)
    monkeypatch.setattr(det, "_load_openvino", load_openvino)

    model, err = det._load_model("robot.pt", (640, 640), "ultralytics-cpu")
    assert model is cpu_model and err == ""
    assert calls == ["ultralytics-cpu"]
