# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Test the preview source list."""

import configparser
import os

from cakecam.devices import CameraDevice
from cakecam.sources import VideoList, build_sources, current_index

CAMS = [CameraDevice(0, "USB Camera", False), CameraDevice(1, "OBS Virtual Camera", True),
        CameraDevice(2, "Arena Cam", False)]


def videos(*paths):
    v = VideoList()
    v.add(list(paths))
    return v


def test_cameras_then_videos_without_virtual():
    v = videos(r"D:\f\fight 03.mp4", r"D:\f\final.mp4")
    src = build_sources(CAMS, v, 0)
    assert [(s.kind, s.camera_id) for s in src[:2]] == [("camera", 0), ("camera", 2)]
    assert [s.title for s in src[2:]] == ["fight 03.mp4", "final.mp4"]
    assert src[0].name == "USB Camera"


def test_current_camera_kept_even_if_not_listed():
    src = build_sources(CAMS, VideoList(), 1)      # Manually selected virtual camera
    assert [s.camera_id for s in src] == [0, 1, 2]
    src = build_sources([], VideoList(), 5)        # No devices reported by Windows
    assert [s.camera_id for s in src] == [5]


def test_current_index():
    v = videos(r"D:\f\a.mp4")
    src = build_sources(CAMS, v, 2)
    assert current_index(src, 2, "") == 1
    assert current_index(src, 2, os.path.normpath(r"D:\f\a.mp4")) == 2
    assert current_index(src, 7, "") == -1


def test_video_list_dedup_remove_and_config():
    v = videos(r"D:\f\a.mp4", r"D:/f/a.mp4", r"D:\f\b.mp4")
    assert len(v.paths) == 2                        # Deduplicate identical paths.
    v.remove(os.path.normpath(r"D:\f\a.mp4"))
    assert v.paths == [os.path.normpath(r"D:\f\b.mp4")]

    v = videos("C:\\\u0412\u0438\u0434\u0435\u043e\\\u0431\u043e\u0439 1.mp4", r"D:\f\b.mp4")
    p = configparser.ConfigParser(interpolation=None)
    p.optionxform = str
    v.save(p)
    v2 = VideoList()
    v2.load(p)
    assert v2.paths == v.paths
