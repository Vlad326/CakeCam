# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Read and write camera, YOLO, OBS, recording, window, video, arena and zone settings in
config.ini. Migrate legacy [PanelValues] and [Camera] sections on the next save.
"""

from __future__ import annotations

import configparser
from pathlib import Path

from typing import Optional

from .arena import Arena
from .settings import Settings
from .sources import VideoList
from .zones import TriggerZoneManager

LEGACY_SECTION = "PanelValues"
RENAMED_SECTIONS = {"MainCamera": "Camera"}   # Current name to legacy name


def _parser() -> configparser.ConfigParser:
    p = configparser.ConfigParser(interpolation=None)
    p.optionxform = str  # Preserve key case.
    return p


def load_config(settings: Settings, zones: TriggerZoneManager, path: Path,
                videos: Optional[VideoList] = None, arena: Optional[Arena] = None) -> None:
    if not path.exists():
        print(f"Config file {path} not found, using defaults")
        return
    p = _parser()
    try:
        p.read(path, encoding="utf-8")
    except configparser.Error as ex:
        # Exception messages may include a password line.
        line = getattr(ex, "lineno", None)
        location = f"{path}:{line}" if line else str(path)
        print(f"ERROR: cannot parse {location} ({type(ex).__name__}). Using defaults")
        return

    for name, section, key, legacy in Settings.keyed_fields():
        # Prefer current keys over legacy locations.
        places = [(section, key), (RENAMED_SECTIONS.get(section, ""), key), (LEGACY_SECTION, legacy)]
        where = next(((sec, k) for sec, k in places if p.has_option(sec, k)), None)
        if where is None:
            continue
        raw = p.get(*where)
        label = f"[{where[0]}] {where[1]}"
        try:
            value = Settings.parse(name, raw)
        except ValueError:
            display = "********" if name == "obs_password" else raw
            print(f"Config: {label} = '{display}' is invalid, default kept")
            continue
        if settings.set(name, value):
            display = "********" if name == "obs_password" else value
            print(f"Loading config: {label} = {display}")
    # Legacy polygons use camera pixels.
    zones.load(p, legacy_size=(settings.main_camera_width, settings.main_camera_height))
    if arena is not None:
        arena.load(p, legacy_size=(settings.main_camera_width, settings.main_camera_height))
    if videos is not None:
        videos.load(p)


def save_config(settings: Settings, zones: TriggerZoneManager, path: Path, quiet: bool = False,
                videos: Optional[VideoList] = None, arena: Optional[Arena] = None) -> None:
    p = _parser()
    for name, section, key, _legacy in Settings.keyed_fields():
        if not p.has_section(section):
            p.add_section(section)
        p.set(section, key, str(getattr(settings, name)))
    if videos is not None:
        videos.save(p)   # Append the video list after Current.
    zones.save(p)
    if arena is not None:
        arena.save(p)    # Append coordinates to the existing [Arena] section.
    try:
        with open(path, "w", encoding="utf-8") as f:
            p.write(f, space_around_delimiters=False)
    except OSError as ex:
        print(f"ERROR: Cannot save config to {path}: {ex}")
        return
    if not quiet:
        print(f"Config saved to {path} ({len(zones.zones)} trigger zones)")
