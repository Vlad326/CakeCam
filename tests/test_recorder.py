# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Test session folders, video and detection logs, part boundaries and resolution changes."""

import json
import time
from datetime import datetime

import av
import cv2
import numpy as np
import pytest

from cakecam.detector import Detection
from cakecam import recorder as recording
from cakecam.recorder import Recorder, new_session_dir


def test_session_dir_numbering(tmp_path):
    (tmp_path / "001_2026-11-01_10-00").mkdir()
    (tmp_path / "007_2026-11-02_10-00").mkdir()
    (tmp_path / "notes").mkdir()
    (tmp_path / "012_file.txt").write_text("not a folder")
    p = new_session_dir(tmp_path, datetime(2026, 11, 8, 14, 5))
    assert p.name == "008_2026-11-08_14-05" and p.is_dir()
    assert new_session_dir(tmp_path / "fresh", datetime(2026, 1, 2, 3, 4)).name == "001_2026-01-02_03-04"


def frame(i, w=64, h=48):
    return np.full((h, w, 3), i % 250, np.uint8)


def read_log(path):
    lines = [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines()]
    return lines[0], lines[1:]


def video_frames(path):
    cap = cv2.VideoCapture(str(path))
    n = 0
    while cap.read()[0]:
        n += 1
    cap.release()
    return n


def wait_done(rec):
    rec.stop(wait=True)
    assert not rec.status().recording
    assert not rec.status().error


@pytest.fixture
def recorder(tmp_path):
    rec = Recorder(tmp_path / "Recordings")
    rec._encoder = "libx264"
    yield rec
    rec.stop(wait=True)


def test_video_and_boxes(recorder):
    recorder.start()
    det = Detection(10, 5, 30, 25, 0.876543, "robot")
    for seq in range(1, 31):
        recorder.push_frame(frame(seq), seq, 30.0)
        if seq % 3 == 0:                          # Inference processed every third frame.
            recorder.push_detections(seq, [det] if seq % 2 else [])
        time.sleep(0.005)
    wait_done(recorder)

    session = next((recorder.root).iterdir())
    assert session.name.startswith("001_")
    header, rows = read_log(session / "part001.jsonl")
    assert header["video"] == "part001.mkv" and (header["width"], header["height"]) == (64, 48)
    assert [r["frame"] for r in rows] == list(range(30))
    by_seq = {r["seq"]: r["boxes"] for r in rows}
    assert by_seq[3] == [[10.0, 5.0, 30.0, 25.0, 0.877, "robot"]]
    assert by_seq[6] == []                          # Processed with no detections
    assert by_seq[4] is None                        # Skipped by inference
    assert video_frames(session / "part001.mkv") == 30
    st = recorder.status()
    assert st.frames == 30 and st.dropped == 0 and st.part == 1


def test_parts_and_size_change(tmp_path):
    rec = Recorder(tmp_path)
    rec._encoder = "libx264"
    rec.part_seconds = 0.25
    rec.start()
    seq = 0
    t0 = time.monotonic()
    while time.monotonic() - t0 < 0.7:           # About three timed parts
        seq += 1
        rec.push_frame(frame(seq), seq, 30.0)
        time.sleep(1 / 30)
    for _ in range(5):                            # Resolution changes start a new part immediately.
        seq += 1
        rec.push_frame(frame(seq, 32, 24), seq, 30.0)
        time.sleep(1 / 30)
    wait_done(rec)

    session = next(tmp_path.iterdir())
    logs = sorted(session.glob("part*.jsonl"))
    assert len(logs) >= 3
    total = 0
    for lg in logs:
        header, rows = read_log(lg)
        assert [r["frame"] for r in rows] == list(range(len(rows)))   # Restart timestamps in each part.
        assert video_frames(session / header["video"]) == len(rows)
        total += len(rows)
    assert total == seq
    last_header, last_rows = read_log(logs[-1])
    assert (last_header["width"], last_header["height"]) == (32, 24) and len(last_rows) == 5


def test_same_session_folder_until_restart(tmp_path):
    rec = Recorder(tmp_path)
    rec._encoder = "libx264"
    for _ in range(2):                            # Two recordings in one application session
        rec.start()
        for seq in range(1, 6):
            rec.push_frame(frame(seq), seq, 30.0)
        wait_done(rec)
    sessions = list(tmp_path.iterdir())
    assert len(sessions) == 1
    assert sorted(p.name for p in sessions[0].glob("*.mkv")) == ["part001.mkv", "part002.mkv"]
    assert rec.status().encoder == "libx264"


def test_frames_ignored_when_not_recording(tmp_path):
    rec = Recorder(tmp_path)
    rec.push_frame(frame(1), 1, 30.0)
    assert not tmp_path.exists() or not any(tmp_path.iterdir())   # Create the folder only when recording starts.


def test_capture_timing_and_split(recorder, monkeypatch):
    # Submit a burst to simulate capture delays across a part boundary.
    now = 100.0
    monkeypatch.setattr(recording.time, "perf_counter", lambda: now)
    recorder.max_fps = 50
    recorder.part_seconds = 1
    recorder.start()
    for seq, ms in enumerate([0, 34, 79, 114, 850, 900, 1050, 1090, 1175]):
        now = 100 + ms / 1000
        recorder.push_frame(frame(seq), seq, 30.0)
        recorder.push_detections(seq, [])
    now = 101.25
    wait_done(recorder)
    st = recorder.status()
    assert st.received == st.frames == 9
    assert st.limited == st.dropped == 0
    assert st.camera_fps == st.recording_fps == pytest.approx(7.2)
    session = next(recorder.root.iterdir())
    for name, pts, duration in [("part001", [0, 34, 79, 114, 850, 900], 1050),
                                ("part002", [0, 40, 125], 200)]:
        header, rows = read_log(session / f"{name}.jsonl")
        assert header["vfr"] and header["fps"] == 30
        assert [row["pts_ms"] for row in rows] == pts
        with av.open(str(session / header["video"])) as src:
            assert [round(f.pts * f.time_base * 1000) for f in src.decode(video=0)] == pts
            assert src.duration == duration * 1000


def test_limit_and_queue_are_counted_separately(recorder, monkeypatch):
    # While encoding stalls, the limiter skips one frame and the queue drops another.
    monkeypatch.setattr(recording, "QUEUE_FRAMES", 1)
    monkeypatch.setattr(recorder, "_run", lambda: None)
    now = 100.0
    monkeypatch.setattr(recording.time, "perf_counter", lambda: now)
    recorder.max_fps = 10
    recorder.start()
    for seq, now in enumerate([100.0, 100.04, 100.10]):
        recorder.push_frame(frame(seq), seq, 30)
    st = recorder.status()
    assert (st.received, st.limited, st.dropped, recorder._q.qsize()) == (3, 1, 1, 1)


def test_nvenc_unavailable(tmp_path, monkeypatch):
    attempts = []
    sink = recording.PyAVSink

    def open_sink(path, w, h, fps, encoder):
        attempts.append(encoder)
        if encoder.endswith("_nvenc"):
            raise OSError("NVENC unavailable")
        return sink(path, w, h, fps, encoder)

    monkeypatch.setattr(recording, "PyAVSink", open_sink)
    rec = Recorder(tmp_path)
    rec.start()
    rec.push_frame(frame(1), 1, 30)
    rec.push_detections(1, [])
    wait_done(rec)
    assert attempts == ["hevc_nvenc", "h264_nvenc", "libx264"]
    assert rec.status().encoder == "libx264"
    assert video_frames(next(tmp_path.glob("*/*.mkv"))) == 1


def test_limit_tolerates_jitter_but_caps_sustained_excess():
    # Pairs spaced 5 ms apart at an average of 30 FPS
    limiter = recording.FrameLimiter()
    for i in range(60):
        t = 100 + (i // 2) / 15 + (i % 2) * 0.005
        assert limiter.accept(t, 50)

    # Driver delayed five frames while opening a new part.
    limiter = recording.FrameLimiter()
    for t in [100.0, 100.16, 100.161, 100.162, 100.163, 100.164, 100.2]:
        assert limiter.accept(t, 50)

    # Deliver 60 FPS in pairs after irregular delays.
    limiter = recording.FrameLimiter()
    count = sum(limiter.accept(100 + (i // 2) / 30 + (i % 2) * 0.001, 50) for i in range(600))
    assert abs(count - 500) <= 1


@pytest.mark.parametrize("fps", [24, 30, 50, 60000/1001, 60, 90, 100, 120])
def test_accumulated_limit(fps):
    limiter = recording.FrameLimiter()
    count = sum(limiter.accept(100 + i / fps, 50) for i in range(round(fps * 10)))
    assert abs(count - min(fps, 50) * 10) <= 1


def test_limit_reset_and_low_rates():
    limiter = recording.FrameLimiter()
    assert sum(limiter.accept(i / 3, 1) for i in range(30)) == 10
    assert limiter.accept(10, 1)
    assert not limiter.accept(10.01, 1)
    assert limiter.accept(10.02, 1, epoch=1)
    assert limiter.accept(10.03, 30, epoch=1)
    assert all(limiter.accept(10.04, 0) for _ in range(50))


def test_camera_and_file_use_same_timing(recorder, monkeypatch):
    # Identical timestamps delivered in a burst during file playback.
    monkeypatch.setattr(recorder, "_run", lambda: None)
    recorder.max_fps = 50
    now = 100.0
    monkeypatch.setattr(recording.time, "perf_counter", lambda: now)
    selected = []
    for video in (False, True):
        now = 100.0
        recorder.start()
        for seq in range(60):
            t = 100 + seq * 1001 / 60000
            if not video:
                now = t
            recorder.push_frame(frame(seq), seq, 59.94, t if video else None)
        selected.append([item[1] for item in recorder._q.queue])
        wait_done(recorder)
    assert selected[0] == selected[1]
    assert len(selected[0]) == 50
