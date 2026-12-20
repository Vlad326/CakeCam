# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""The capture thread owns DirectShow because open and read can block. The GUI reads the latest
frame and submits settings. File playback loops by presentation time and supports pause.
Camera ID -1 disables capture. Five failed or slow reads trigger reconnection with exponential
backoff from 100 ms to 5 s.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

import av
import cv2
import numpy as np

READ_FAILURE_THRESHOLD = 5
MAX_ACCEPTABLE_READ_S = 0.5
BACKOFF_START_S = 0.1
BACKOFF_MAX_S = 5.0
DEFAULT_VIDEO_FPS = 30.0


@dataclass(frozen=True)
class CameraSettings:
    camera_id: int
    width: int
    height: int
    exposure: int
    video_path: str = ""      # A file path overrides camera settings.


@dataclass
class CameraStatus:
    opened: bool = False
    disabled: bool = False          # ID -1 explicitly disables capture.
    camera_id: int = -1
    actual_width: int = 0
    actual_height: int = 0
    actual_fps: float = 0.0
    exposure_requested: int = 0
    exposure_actual: float = 0.0
    exposure_mismatch: bool = False
    # Video file
    video_path: str = ""
    video_pos: float = 0.0          # Seconds
    video_duration: float = 0.0     # Seconds, zero if unknown
    paused: bool = False
    error: str = ""                 # File playback error


FrameSink = Callable[[np.ndarray, int, float, float, int], None]


class _Video:
    """Read one frame ahead to determine its presentation time."""

    def __init__(self, path: str) -> None:
        self.file = av.open(path)
        if not self.file.streams.video:
            self.file.close()
            raise ValueError("No video stream found in the file")
        self.stream = self.file.streams.video[0]
        self.stream.thread_type = "AUTO"
        self.fps = float(self.stream.average_rate or self.stream.guessed_rate or DEFAULT_VIDEO_FPS)
        if not 1 <= self.fps <= 480:
            self.fps = DEFAULT_VIDEO_FPS
        self.start = self.stream.start_time or 0
        self.duration = (float(self.stream.duration * self.stream.time_base)
                         if self.stream.duration else (self.file.duration or 0) / av.time_base)
        self.frames = self.file.decode(self.stream)
        self.pending = None
        self.pos = None
        self.due = 0.0
        self.pause_start = None
        self.step = 1 / self.fps

    def release(self) -> None:
        self.file.close()

    def _seek(self, seconds: float) -> None:
        offset = self.start + int(seconds / self.stream.time_base)
        self.file.seek(offset, stream=self.stream)
        self.frames = self.file.decode(self.stream)

    def prepare(self, seek: Optional[float]) -> None:
        if seek is not None:
            if self.duration:
                seek = min(seek, max(0.0, self.duration - 1 / self.fps))
            self._seek(seek)
        frame = next(self.frames, None)
        loop = frame is None
        if loop:
            self._seek(0.0)
            frame = next(self.frames, None)
            if frame is None:
                raise ValueError("No readable video frames found")
        # Seek to a keyframe and decode forward to the target.
        if seek is not None and not loop:
            while frame.pts is not None and (frame.pts - self.start) * frame.time_base < seek - 1e-6:
                following = next(self.frames, None)
                if following is None:
                    break
                frame = following

        if frame.pts is not None:
            pos = float((frame.pts - self.start) * frame.time_base)
        elif seek is not None or self.pos is None or loop:
            pos = seek or 0.0
        else:
            pos = self.pos + self.step
        if self.pos is None or seek is not None:
            self.due = time.perf_counter()
        elif loop:
            # Keep the rate limiter accumulator across loops.
            tail = self.duration - self.pos
            self.due += tail if tail > 0 else self.step
        else:
            if pos <= self.pos:
                pos = self.pos + self.step
            self.due += pos - self.pos
        self.step = float(frame.duration * frame.time_base) if frame.duration else 1 / self.fps
        self.pos = pos
        self.pending = frame


class CameraWorker(threading.Thread):
    def __init__(self) -> None:
        super().__init__(name="CameraWorker", daemon=True)
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._wake = threading.Event()
        self._request: Optional[CameraSettings] = None
        self._frame: Optional[np.ndarray] = None
        self._frame_seq = 0
        self._epoch = 0  # Reset the timeline on source changes and seeks.
        self._status = CameraStatus()
        self._paused = False
        self._seek_to: Optional[float] = None   # Most recent seek request in seconds
        # This callback must not block capture. Recorder.push_frame only enqueues the frame.
        self._frame_sink: Optional[FrameSink] = None

    # GUI thread API

    def set_frame_sink(self, sink: Optional[FrameSink]) -> None:
        self._frame_sink = sink

    def apply(self, settings: CameraSettings) -> None:
        with self._lock:
            self._request = settings
        self._wake.set()

    def set_paused(self, paused: bool) -> None:
        """Pause file playback only."""
        with self._lock:
            self._paused = paused
            self._status.paused = paused
        self._wake.set()

    def seek(self, seconds: float) -> None:
        """Seek in a file. Coalesce slider updates into one pending request."""
        with self._lock:
            self._seek_to = max(0.0, seconds)
            self._status.video_pos = self._seek_to   # Keep the slider steady until the next frame arrives.
        self._wake.set()

    def latest_frame(self) -> tuple[Optional[np.ndarray], int]:
        with self._lock:
            return self._frame, self._frame_seq

    def status(self) -> CameraStatus:
        with self._lock:
            return CameraStatus(**self._status.__dict__)

    def stop(self) -> None:
        self._stop_event.set()
        self._wake.set()
        self.join(timeout=3.0)

    # Capture thread

    def _set_status(self, **kw) -> None:
        with self._lock:
            for k, v in kw.items():
                setattr(self._status, k, v)

    def _publish_frame(self, frame: Optional[np.ndarray], captured: Optional[float] = None) -> None:
        if captured is None:
            captured = time.perf_counter()
        with self._lock:
            self._frame = frame
            self._frame_seq += 1
            seq, fps = self._frame_seq, self._status.actual_fps
        sink = self._frame_sink
        if sink is not None and frame is not None:
            sink(frame, seq, fps, captured, self._epoch)

    def _take_request(self) -> Optional[CameraSettings]:
        with self._lock:
            req, self._request = self._request, None
            return req

    def _set_exposure_verified(self, cap: cv2.VideoCapture, exposure: int) -> None:
        # Read back the value, retry once, then warn if the camera rejected or reset it.
        actual = 0.0
        for attempt in (1, 2):
            cap.set(cv2.CAP_PROP_EXPOSURE, exposure)
            actual = cap.get(cv2.CAP_PROP_EXPOSURE)
            if int(actual) == exposure:
                print(f"Camera exposure set and confirmed: {exposure}")
                self._set_status(exposure_requested=exposure, exposure_actual=actual,
                                 exposure_mismatch=False)
                return
            print(f"WARNING: camera reports exposure {actual} instead of {exposure} "
                  f"(attempt {attempt}/2)")
        print(f"WARNING: camera did NOT accept exposure {exposure}")
        self._set_status(exposure_requested=exposure, exposure_actual=actual, exposure_mismatch=True)

    def _open(self, s: CameraSettings) -> Optional[cv2.VideoCapture]:
        print(f"Opening camera {s.camera_id} ...")
        cap = cv2.VideoCapture(s.camera_id, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap.release()
            return None
        # Set exposure first. Reversing the order previously reduced capture to about 1 FPS.
        self._set_exposure_verified(cap, s.exposure)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, s.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, s.height)
        self._report_opened(cap, s)
        return cap

    def _report_opened(self, cap: cv2.VideoCapture, s: CameraSettings) -> None:
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        fps = cap.get(cv2.CAP_PROP_FPS)
        print(f"Camera {s.camera_id} opened: {w}x{h} @ {fps:.0f} fps")
        if (w, h) != (s.width, s.height):
            print(f"WARNING: requested {s.width}x{s.height}, camera gives {w}x{h}")
        self._set_status(opened=True, disabled=False, camera_id=s.camera_id,
                         actual_width=w, actual_height=h, actual_fps=fps)

    def _open_video(self, path: str) -> Optional[_Video]:
        try:
            video = _Video(path)
        except (OSError, ValueError, av.FFmpegError) as ex:
            print(f"Could not open video: {ex}")
            self._set_status(opened=False, video_path=path, error="cannot open video")
            return None
        self._set_status(opened=True, disabled=False, camera_id=-1,
                         actual_width=video.stream.width, actual_height=video.stream.height,
                         actual_fps=video.fps, video_path=path, video_pos=0.0,
                         video_duration=video.duration, error="", exposure_mismatch=False)
        return video

    def _run_video(self, video: _Video) -> None:
        with self._lock:
            paused = self._paused
            seek, self._seek_to = self._seek_to, None
        now = time.perf_counter()
        if seek is not None:
            self._epoch += 1
            video.pause_start = None
        elif paused:
            if video.pause_start is None:
                video.pause_start = now
            self._wake.wait(0.05)
            self._wake.clear()
            return
        elif video.pause_start is not None:
            video.due += now - video.pause_start
            video.pause_start = None

        if video.pending is None or seek is not None:
            video.prepare(seek)
            if paused:
                video.pause_start = video.due
        delay = video.due - time.perf_counter()
        if delay > 0:
            self._wake.wait(min(delay, 0.05))
            self._wake.clear()
            return
        frame = video.pending.to_ndarray(format="bgr24")
        video.pending = None
        self._set_status(video_pos=video.pos)
        # Preview and recording share the frame timestamp, independent of wake-up and BGR
        # conversion delays.
        self._publish_frame(frame, video.due)

    def run(self) -> None:
        cap: cv2.VideoCapture | _Video | None = None
        settings: Optional[CameraSettings] = None
        video_failed = False
        backoff = BACKOFF_START_S
        next_try = 0.0
        failures = 0

        def close() -> None:
            nonlocal cap
            self._epoch += 1
            if cap is not None:
                cap.release()
                cap = None
            self._set_status(opened=False, video_path="", video_pos=0.0, video_duration=0.0, error="")
            self._publish_frame(None)

        while not self._stop_event.is_set():
            req = self._take_request()
            if req is not None:
                if req.video_path:
                    need_reopen = settings is None or cap is None or req.video_path != settings.video_path
                else:
                    need_reopen = (settings is None or cap is None or settings.video_path != "" or
                                   (req.camera_id, req.width, req.height) !=
                                   (settings.camera_id, settings.width, settings.height))
                settings = req
                if need_reopen:
                    close()
                    backoff, next_try, failures = BACKOFF_START_S, 0.0, 0
                    video_failed = False
                elif not req.video_path:
                    self._set_exposure_verified(cap, req.exposure)

            if settings is None:
                self._wake.wait(0.05)
                self._wake.clear()
                continue

            # Video file
            if settings.video_path:
                if cap is None:
                    if video_failed:          # Wait for a new source after open fails.
                        self._wake.wait(0.2)
                        self._wake.clear()
                        continue
                    cap = self._open_video(settings.video_path)
                    video_failed = cap is None
                    continue
                try:
                    self._run_video(cap)
                except (OSError, ValueError, av.FFmpegError) as ex:
                    print(f"Could not read video: {ex}")
                    close()
                    video_failed = True
                    self._set_status(video_path=settings.video_path, error="cannot read video")
                continue

            # Camera
            if cap is None:
                if settings.camera_id < 0:
                    self._set_status(opened=False, disabled=True, camera_id=-1)
                    self._wake.wait(0.2)
                    self._wake.clear()
                    continue
                self._set_status(disabled=False, camera_id=settings.camera_id)
                now = time.monotonic()
                if now < next_try:
                    self._wake.wait(min(0.05, next_try - now))
                    self._wake.clear()
                    continue
                cap = self._open(settings)
                if cap is None:
                    print(f"WARNING: Cannot open camera {settings.camera_id}. No Camera mode, "
                          f"retry in {backoff:.1f}s")
                    next_try = time.monotonic() + backoff
                    backoff = min(backoff * 2, BACKOFF_MAX_S)
                    continue
                backoff, failures = BACKOFF_START_S, 0
                continue

            # A disconnected camera may stall instead of returning False. Measure read duration too.
            t0 = time.monotonic()
            ok, frame = cap.read()
            took = time.monotonic() - t0
            ok = ok and frame is not None and frame.size > 0
            if not ok or took > MAX_ACCEPTABLE_READ_S:
                failures += 1
                print(f"WARNING: cap.read() {'failed' if not ok else f'took {took * 1000:.0f}ms'} "
                      f"({failures}/{READ_FAILURE_THRESHOLD})")
                if failures >= READ_FAILURE_THRESHOLD:
                    print("WARNING: Lost camera connection! Entering No Camera mode.")
                    close()
                    next_try = time.monotonic() + backoff
                continue
            failures = 0
            self._publish_frame(frame)

        if cap is not None:
            cap.release()
