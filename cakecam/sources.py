# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""List available cameras followed by video files for the preview source selector."""

from __future__ import annotations

import configparser
import os
from dataclasses import dataclass

from .devices import CameraDevice

SECTION = "Videos"


@dataclass(frozen=True)
class Source:
    kind: str          # "camera" | "video"
    camera_id: int = -1
    path: str = ""
    name: str = ""     # Camera name or file name

    @property
    def title(self) -> str:
        return f"Camera {self.camera_id}" if self.kind == "camera" else os.path.basename(self.path)


class VideoList:
    def __init__(self) -> None:
        self.paths: list[str] = []

    def add(self, paths: list[str]) -> list[str]:
        """Skip duplicate files and return only newly added entries."""
        added = []
        for p in paths:
            p = os.path.normpath(p)
            if p and p not in self.paths:
                self.paths.append(p)
                added.append(p)
        return added

    def remove(self, path: str) -> None:
        if path in self.paths:
            self.paths.remove(path)

    def save(self, p: configparser.ConfigParser) -> None:
        if not p.has_section(SECTION):   # Settings may already have written Current.
            p.add_section(SECTION)
        p.set(SECTION, "Count", str(len(self.paths)))
        for n, path in enumerate(self.paths, start=1):
            p.set(SECTION, f"Video{n}", path)

    def load(self, p: configparser.ConfigParser) -> None:
        self.paths = []
        if not p.has_section(SECTION):
            return
        try:
            count = max(0, int(p.get(SECTION, "Count", fallback="0")))
        except ValueError:
            return
        for n in range(1, count + 1):
            path = p.get(SECTION, f"Video{n}", fallback="").strip()
            if path:
                self.add([path])


def build_sources(cameras: list[CameraDevice], videos: VideoList, current_camera_id: int) -> list[Source]:
    """List physical cameras and videos. Keep the selected camera visible even when disconnected."""
    srcs = [Source("camera", d.index, name=d.name) for d in cameras if not d.virtual]
    if current_camera_id >= 0 and all(s.camera_id != current_camera_id for s in srcs):
        name = next((d.name for d in cameras if d.index == current_camera_id), "")
        srcs.append(Source("camera", current_camera_id, name=name))
        srcs.sort(key=lambda s: s.camera_id)
    srcs += [Source("video", path=p, name=os.path.basename(p)) for p in videos.paths]
    return srcs


def current_index(sources: list[Source], camera_id: int, video: str) -> int:
    for i, s in enumerate(sources):
        if video and s.kind == "video" and s.path == video:
            return i
        if not video and s.kind == "camera" and s.camera_id == camera_id:
            return i
    return -1
