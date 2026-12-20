# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Record clean video in numbered parts with matching JSONL detection logs. A worker encodes
queued frames and joins delayed detector results by frame ID.
"""

from __future__ import annotations

import collections
import json
import queue
import re
import shutil
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from typing import Optional, Sequence

import av
import numpy as np

from .detector import RAW_CONF, Detection

QUEUE_FRAMES = 60                 # About one second at 60 FPS. Drop excess frames.
MIN_FREE_BYTES = 2 * 1024 ** 3    # Stop recording below 2 GB of free space.
DISK_CHECK_S = 10.0
DET_WAIT_S = 1.0                  # Time to wait before logging null for missing detections
DEFAULT_FPS = 30.0
MS = Fraction(1, 1000)           # Matroska timestamp precision
ENCODERS = {
    "hevc_nvenc": {"preset": "p4", "rc": "vbr", "cq": "26", "b": "0"},
    "h264_nvenc": {"preset": "p4", "rc": "vbr", "cq": "23", "b": "0"},
    "libx264": {"preset": "veryfast", "crf": "23"},
}


def nominal_fps(camera_fps: float, max_fps: int) -> float:
    """Estimate encoder rate and GOP length. PTS determines presentation time."""
    fps = camera_fps if 1.0 <= camera_fps <= 480.0 else DEFAULT_FPS
    return min(fps, float(max_fps)) if max_fps > 0 else fps


class FrameLimiter:
    """Limit recording by frame timestamps across all sources."""

    def __init__(self) -> None:
        self._limit = 0
        self._epoch = -1
        self._last = 0.0
        self._credit = 0.0

    def accept(self, t: float, limit: int, epoch: int = 0) -> bool:
        elapsed = t - self._last
        self._last = t
        # Reset after a source change, seek, new limit or long pause.
        if (limit != self._limit or epoch != self._epoch or elapsed < 0
                or (limit > 0 and elapsed > max(0.25, 1 / limit))):
            self._limit, self._epoch = limit, epoch
            self._credit = 0.0
            return True
        if limit <= 0:
            return True

        # Accumulate frame credit at the configured rate, cap surplus at a quarter second and
        # carry the remainder forward.
        self._credit = min(self._credit + elapsed * limit, 1 + 0.25 * limit)
        # Allow closely spaced frames by borrowing credit from the next interval.
        tolerance = min(0.75, 0.015 * limit)
        if self._credit + tolerance < 1 - 1e-6:
            return False
        self._credit -= 1
        return True


def new_session_dir(root: Path, now: Optional[datetime] = None) -> Path:
    """Create Recordings/NNN_YYYY-MM-DD_HH-MM using the next available sequence number."""
    root.mkdir(parents=True, exist_ok=True)
    nums = [int(m.group(1)) for p in root.iterdir() if p.is_dir()
            for m in [re.match(r"^(\d+)_", p.name)] if m]
    n = max(nums, default=0) + 1
    path = root / f"{n:03d}_{(now or datetime.now()):%Y-%m-%d_%H-%M}"
    path.mkdir()
    return path


def fmt_duration(seconds: float) -> str:
    s = int(max(seconds, 0))
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"


# --------------------------------------------------------------------- sinks

class PyAVSink:
    """Write a part with capture timestamps in milliseconds."""

    def __init__(self, path: Path, w: int, h: int, fps: float, encoder: str) -> None:
        self._out = av.open(str(path), "w", format="matroska")
        try:
            stream = self._out.add_stream(encoder, rate=Fraction(fps).limit_denominator(1001),
                                          options=ENCODERS[encoder].copy())
            stream.width, stream.height = w, h
            stream.pix_fmt = "yuv420p"
            stream.gop_size = max(round(fps * 2), 1)
            stream.time_base = stream.codec_context.time_base = MS
            # Validate driver and resolution before opening the sidecar.
            self._out.start_encoding()
            self._stream = stream
        except Exception:
            self._out.close()
            raise
        self.last_pts = -1
        self._last_packet = None

    def write(self, frame: np.ndarray, pts_ms: int) -> None:
        image = av.VideoFrame.from_ndarray(frame, format="bgr24")
        image.time_base = MS
        image.pts = pts_ms
        if self._last_packet is not None:
            self._out.mux(self._last_packet)
            self._last_packet = None
        for packet in self._stream.encode(image):
            # A low-latency encoder may return the last frame immediately.
            if packet.pts == pts_ms:
                self._last_packet = packet
            else:
                self._out.mux(packet)
        self.last_pts = pts_ms

    def close(self, end_ms: int) -> None:
        # Keep adjacent parts aligned with the next capture time, accounting for delayed B-frames.
        try:
            packets = self._stream.encode(None)
            if self._last_packet is not None:
                packets.insert(0, self._last_packet)
            for packet in packets:
                if packet.pts == self.last_pts:
                    packet.duration = max(1, end_ms - self.last_pts)
                self._out.mux(packet)
        finally:
            self._out.close()


# ------------------------------------------------------------------ recorder

@dataclass
class RecorderStatus:
    recording: bool = False
    session_dir: str = ""
    part: int = 0
    elapsed: float = 0.0          # Since pressing Record
    frames: int = 0
    received: int = 0
    limited: int = 0             # Skipped by Max FPS
    dropped: int = 0             # Dropped because the queue was full
    camera_fps: float = 0.0
    recording_fps: float = 0.0
    encoder: str = ""
    error: str = ""


@dataclass
class _Pending:
    """A recorded frame awaiting detections for its log entry."""
    seq: int
    t: float
    index: int
    pts_ms: int
    log: object
    queued_at: float


class Recorder:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.part_seconds = 30 * 60.0
        self.max_fps = 0                  # Zero keeps the source rate.
        self.yolo_conf = 0.0              # Store UI confidence only in the part header.
        self._lock = threading.Lock()
        self._q: queue.Queue = queue.Queue(maxsize=QUEUE_FRAMES)
        self._dets: collections.deque = collections.deque(maxlen=1024)
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._recording = False
        self._session: Optional[Path] = None      # One folder per application run
        self._encoder = ""
        self._limiter = FrameLimiter()
        self._fps_sample = (0.0, 0, 0)
        self._t_stop = 0.0
        self._part_no = 0
        self._st = RecorderStatus()
        self._t_start = 0.0

    # GUI thread
    def set_root(self, root: Path) -> None:
        """Use the new base folder on the next start."""
        self.root = root

    def start(self) -> None:
        if self._recording:
            return
        if self._thread is not None:      # Previous session still draining
            self._thread.join(timeout=30)
            if self._thread.is_alive():
                return
            self._thread = None
        # Create a session folder under the new recording path.
        if self._session is not None and self._session.parent != self.root:
            self._session = None
        try:
            if self._session is None:
                self._session = new_session_dir(self.root)
        except OSError as ex:
            with self._lock:
                self._st.error = f"cannot create folder: {ex}"
            return
        self._stop.clear()
        self._q = queue.Queue(maxsize=QUEUE_FRAMES)
        self._dets.clear()
        self._limiter = FrameLimiter()
        self._t_start = time.perf_counter()
        self._wall_start = time.time()
        self._fps_sample = (self._t_start, 0, 0)
        self._t_stop = 0.0
        with self._lock:
            self._st = RecorderStatus(session_dir=str(self._session), part=self._part_no,
                                      encoder=self._st.encoder)
        self._recording = True
        self._thread = threading.Thread(target=self._run, name="CakeCam-Recorder", daemon=True)
        self._thread.start()
        print(f"Recording started in {self._session.name}")

    def stop(self, wait: bool = False) -> None:
        """Stop accepting frames. The worker drains its queue and closes the current part
        asynchronously.
        """
        if self._recording:
            self._t_stop = time.perf_counter()
            self._recording = False
            print("Recording stopped")
        self._stop.set()
        if wait and self._thread is not None:
            self._thread.join(timeout=30)
            if self._thread.is_alive():
                return
            self._thread = None

    def toggle(self) -> None:
        self.stop() if self._recording else self.start()

    def push_detections(self, seq: int, detections: Sequence[Detection]) -> None:
        # Accept late detections while the worker finishes after Stop.
        if self._thread is not None and self._thread.is_alive():
            self._dets.append((seq, list(detections)))

    def status(self) -> RecorderStatus:
        with self._lock:
            now = self._t_stop or time.perf_counter()
            t0, received, frames = self._fps_sample
            if self._recording and now - t0 >= 1.0:
                self._st.camera_fps = (self._st.received - received) / (now - t0)
                self._st.recording_fps = (self._st.frames - frames) / (now - t0)
                self._fps_sample = (now, self._st.received, self._st.frames)
            st = RecorderStatus(**vars(self._st))
            st.recording = self._recording
            if st.recording:
                st.elapsed = now - self._t_start
            elif self._t_stop > self._t_start:
                # Show session averages once recording stops.
                st.camera_fps = st.received / (self._t_stop - self._t_start)
                st.recording_fps = st.frames / (self._t_stop - self._t_start)
            return st

    # Capture thread
    def push_frame(self, frame: np.ndarray, seq: int, fps: float,
                   captured: Optional[float] = None, epoch: int = 0) -> None:
        if not self._recording:
            return
        if captured is None:
            captured = time.perf_counter()
        keep = self._limiter.accept(captured, self.max_fps, epoch)
        with self._lock:
            self._st.received += 1
            if not keep:
                self._st.limited += 1
                return
            try:
                self._q.put_nowait((frame, seq, captured, fps))
            except queue.Full:
                self._st.dropped += 1

    # Recording worker
    def _run(self) -> None:
        sink = None
        log = None
        shape = None
        part_t0 = 0.0
        index = 0
        pending: collections.deque[_Pending] = collections.deque()
        boxes: dict[int, list[Detection]] = {}
        last_det_seq = -1
        closing_logs: list = []
        next_disk_check = 0.0

        def error(msg: str) -> None:
            print(f"Recording warning: {msg}")
            with self._lock:
                self._st.error = msg

        def halt(msg: str) -> None:
            error(msg)
            self._t_stop = self._t_stop or time.perf_counter()
            self._recording = False
            self._stop.set()

        def close_part(end: float) -> None:
            nonlocal sink, log
            if sink is not None:
                try:
                    sink.close(round((end - part_t0) * 1000))
                except Exception as ex:
                    error(f"closing part failed: {ex}")
                sink = None
            if log is not None:
                closing_logs.append(log)   # Close after logging pending frames.
                log = None

        def open_part(frame: np.ndarray, fps: float, captured: float) -> None:
            nonlocal sink, log, shape, part_t0, index
            self._part_no += 1
            h, w = frame.shape[:2]
            source_fps = fps if 1.0 <= fps <= 480.0 else DEFAULT_FPS
            fps = nominal_fps(source_fps, self.max_fps)
            name = f"part{self._part_no:03d}"
            path = self._session / f"{name}.mkv"
            # Probe with a real frame and reuse the successful encoder for subsequent parts.
            encoders = list(ENCODERS)
            start = encoders.index(self._encoder) if self._encoder else 0
            for enc_name in encoders[start:]:
                try:
                    sink = PyAVSink(path, w, h, fps, enc_name)
                    self._encoder = enc_name
                    break
                except Exception as ex:
                    print(f"Could not start {enc_name}: {ex}")
                    if enc_name == encoders[-1]:
                        raise
            log = open(self._session / f"{name}.jsonl", "w", encoding="utf-8")
            log.write(json.dumps({"part": self._part_no, "video": path.name, "width": w, "height": h,
                                  "fps": round(fps, 3), "camera_fps": round(source_fps, 3),
                                  "max_fps": self.max_fps, "encoder": self._encoder, "vfr": True,
                                  "started": datetime.now().isoformat(timespec="seconds"),
                                  "raw_conf": RAW_CONF, "yolo_conf": self.yolo_conf}) + "\n")
            shape, part_t0, index = frame.shape, captured, 0
            with self._lock:
                self._st.part = self._part_no
                self._st.encoder = self._encoder

        def flush_log(force: bool) -> None:
            nonlocal last_det_seq
            while True:
                try:
                    seq, dets = self._dets.popleft()
                except IndexError:
                    break
                boxes[seq] = dets
                last_det_seq = max(last_det_seq, seq)
            now = time.monotonic()
            while pending:
                p = pending[0]
                if p.seq in boxes:
                    b = [[round(d.x1, 1), round(d.y1, 1), round(d.x2, 1), round(d.y2, 1),
                          round(d.conf, 3), d.label] for d in boxes.pop(p.seq)]
                elif force or last_det_seq >= p.seq or now - p.queued_at > DET_WAIT_S:
                    b = None   # Latest-frame inference skipped this frame.
                else:
                    break      # Results may still arrive.
                p.log.write(json.dumps({"frame": p.index, "seq": p.seq, "time": round(p.t, 3),
                                        "pts_ms": p.pts_ms, "boxes": b}) + "\n")
                pending.popleft()
            # Close a completed part's log when no frames remain pending.
            for lg in list(closing_logs):
                if not any(p.log is lg for p in pending):
                    lg.close()
                    closing_logs.remove(lg)
            for s in [s for s in boxes if s < last_det_seq - 1000]:
                del boxes[s]
            if log is not None:
                log.flush()

        try:
            while not self._stop.is_set() or not self._q.empty():
                try:
                    frame, seq, captured, fps = self._q.get(timeout=0.2)
                except queue.Empty:
                    flush_log(force=False)
                    continue

                now = time.monotonic()
                if now >= next_disk_check:
                    next_disk_check = now + DISK_CHECK_S
                    if shutil.disk_usage(self._session).free < MIN_FREE_BYTES:
                        halt("Recording stopped. Not enough disk space.")
                        break
                if sink is not None and (frame.shape != shape or captured - part_t0 >= self.part_seconds):
                    close_part(captured)
                if sink is None:
                    open_part(frame, fps, captured)
                # Matroska uses millisecond ticks. The encoder requires strictly increasing
                # timestamps.
                pts_ms = max(sink.last_pts + 1, round((captured - part_t0) * 1000))
                sink.write(frame, pts_ms)
                t = self._wall_start + (captured - self._t_start)
                pending.append(_Pending(seq, t, index, pts_ms, log, now))
                index += 1
                with self._lock:
                    self._st.frames += 1
                flush_log(force=False)

            # Wait for results for the final frames.
            t_end = time.monotonic() + DET_WAIT_S
            while pending and time.monotonic() < t_end:
                flush_log(force=False)
                time.sleep(0.02)
        except Exception as ex:
            halt(f"Recording failed: {ex}")
        finally:
            close_part(self._t_stop or time.perf_counter())
            try:
                flush_log(force=True)
            except Exception as ex:
                error(f"Could not write the recording log: {ex}")
                for lg in closing_logs:
                    lg.close()
