# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Test playback timing, duration, pause, looping and errors in CameraWorker."""

import time
from fractions import Fraction

import av
import cv2
import numpy as np
import pytest

from cakecam.camera import CameraSettings, CameraWorker

FPS = 10.0
FRAMES = 20   # Two seconds


@pytest.fixture(scope="module")
def video(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("video") / "clip.avi")
    wr = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), FPS, (64, 48))
    assert wr.isOpened()
    for i in range(FRAMES):
        img = np.full((48, 64, 3), i * 10, np.uint8)
        wr.write(img)
    wr.release()
    return path


def start(path: str) -> CameraWorker:
    w = CameraWorker()
    w.start()
    w.apply(CameraSettings(camera_id=0, width=1280, height=1024, exposure=-6, video_path=path))
    return w


def wait(pred, timeout=5.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if pred():
            return True
        time.sleep(0.01)
    return False


def test_plays_at_file_fps_and_reports_duration(video):
    w = start(video)
    try:
        assert wait(lambda: w.latest_frame()[0] is not None)
        st = w.status()
        assert st.opened and st.video_path == video
        assert (st.actual_width, st.actual_height) == (64, 48)
        assert st.actual_fps == pytest.approx(FPS, rel=0.01)
        assert st.video_duration == pytest.approx(FRAMES / FPS, rel=0.1)
        _, s0 = w.latest_frame()
        time.sleep(1.0)
        _, s1 = w.latest_frame()
        assert 7 <= s1 - s0 <= 13          # Expect about ten frames per second.
    finally:
        w.stop()


def test_pause_and_loop(video):
    w = start(video)
    try:
        assert wait(lambda: w.latest_frame()[0] is not None)
        w.set_paused(True)
        time.sleep(0.2)
        _, s0 = w.latest_frame()
        time.sleep(0.5)
        frame, s1 = w.latest_frame()
        assert s1 == s0 and frame is not None and w.status().paused   # Keep the paused frame visible.
        w.set_paused(False)
        # Allow time for a two-second clip to loop and keep producing frames.
        positions = []
        t0 = time.monotonic()
        while time.monotonic() - t0 < 3.0:
            positions.append(w.status().video_pos)
            time.sleep(0.05)
        assert max(positions) >= 1.5
        assert any(b < a for a, b in zip(positions, positions[1:]))   # Loop observed
    finally:
        w.stop()


def test_missing_file_reports_error(tmp_path):
    w = start(str(tmp_path / "nope.mp4"))
    try:
        assert wait(lambda: w.status().error != "")
        st = w.status()
        assert not st.opened and st.error == "cannot open video"
        assert w.latest_frame()[0] is None
    finally:
        w.stop()


def test_seek_shows_frame_even_when_paused(video):
    w = start(video)
    try:
        assert wait(lambda: w.latest_frame()[0] is not None)
        w.set_paused(True)
        time.sleep(0.2)
        _, s0 = w.latest_frame()
        w.seek(1.5)                                    # Frame 15 has brightness 150.
        assert wait(lambda: w.latest_frame()[1] != s0)
        frame, _ = w.latest_frame()
        assert abs(int(frame.mean()) - 150) <= 15
        assert w.status().video_pos == pytest.approx(1.6, abs=0.15)
        assert w.status().paused

        w.seek(0.2)                                    # Seek backward while paused.
        assert wait(lambda: abs(int(w.latest_frame()[0].mean()) - 20) <= 15)

        w.set_paused(False)                            # Continue from the new position.
        time.sleep(0.5)
        assert 0.4 <= w.status().video_pos <= 1.2

        w.seek(100.0)                                  # Seeking past the end shows the last frame before looping.
        time.sleep(0.6)
        assert w.status().opened and not w.status().error
    finally:
        w.stop()


def test_vfr_timestamps_and_loop(tmp_path):
    # Variable frame intervals with a long pause inside the scene.
    path = tmp_path / "vfr.mkv"
    ms = Fraction(1, 1000)
    times = [0, 17, 33, 50, 152, 181, 201, 239]
    with av.open(str(path), "w") as out:
        stream = out.add_stream("libx264", rate=30)
        stream.width, stream.height = 64, 48
        stream.time_base = stream.codec_context.time_base = ms
        for t in times:
            frame = av.VideoFrame.from_ndarray(np.full((48, 64, 3), t, np.uint8), format="bgr24")
            frame.time_base, frame.pts = ms, t
            out.mux(stream.encode(frame))
        out.mux(stream.encode(None))

    received = []
    w = CameraWorker()
    w.set_frame_sink(lambda frame, seq, fps, t, epoch: received.append((t, epoch)))
    w.start()
    try:
        w.apply(CameraSettings(-1, 64, 48, 0, str(path)))
        assert wait(lambda: len(received) >= 2 * len(times))
        duration = w.status().video_duration
        for i in (0, len(times)):
            assert [round((t - received[i][0]) * 1000) for t, _ in received[i:i+len(times)]] == times
        assert received[len(times)][0] - received[0][0] == pytest.approx(duration, abs=0.001)
        assert received[0][1] == received[len(times)][1]

        w.set_paused(True)
        time.sleep(0.1)
        before = received[-1]
        w.seek(0.15)
        assert wait(lambda: received[-1][1] != before[1])
        assert w.status().video_pos == pytest.approx(0.152)
        assert received[-1][0] > before[0]
    finally:
        w.stop()
