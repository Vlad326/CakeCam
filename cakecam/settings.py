# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Application settings with per-field config.ini keys, validation bounds and legacy mappings."""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Optional, Union

from .camera import CameraSettings


Number = Union[int, float]


def _field(section: str, key: str, legacy: str, default,
           lo: Optional[Number] = None, hi: Optional[Number] = None):
    """Describe a setting's section, key, legacy PanelValues key and validation limits."""
    return field(default=default, metadata={"section": section, "key": key, "legacy": legacy,
                                            "min": lo, "max": hi})


@dataclass
class Settings:
    # --- Main Camera ---
    # Exposure requires Apply. Valid ranges depend on the device.
    main_camera_id: int = _field("MainCamera", "Id", "CameraId", 0, -1, 63)        # -1 = No Camera
    main_camera_exposure: int = _field("MainCamera", "Exposure", "CameraExposure", -6)
    main_camera_width: int = _field("MainCamera", "Width", "CameraWidth", 1280, 1, 10000)
    main_camera_height: int = _field("MainCamera", "Height", "CameraHeight", 1024, 1, 10000)
    # Minimum main shot duration prevents rapid cuts at zone boundaries.
    main_camera_min_hold: float = _field("MainCamera", "MinHold", "MainCameraMinHold", 1.0, 0.0, 60.0)
    # Stay on the active shot if automatic return is disabled.
    main_camera_return: bool = _field("MainCamera", "ReturnToMain", "MainCameraReturnToMain", True)

    # --- YOLO ---
    yolo_model: str = _field("YOLO", "Model", "YoloModel", "")                  # PT or ONNX path
    # Auto routes PT to Ultralytics with CPU fallback and ONNX to OpenVINO on CPU.
    yolo_backend: str = _field("YOLO", "Backend", "YoloBackend", "auto")
    yolo_conf: float = _field("YOLO", "Confidence", "YoloConf", 0.5, 0.01, 1.0)  # Confidence threshold
    # Inference size, typically a multiple of 32.
    yolo_imgsz_width: int = _field("YOLO", "ImageWidth", "YoloImgszWidth", 640, 32, 4096)
    yolo_imgsz_height: int = _field("YOLO", "ImageHeight", "YoloImgszHeight", 640, 32, 4096)

    # OBS WebSocket settings. Scene names follow AICam_<camera id>.
    obs_host: str = _field("OBS", "Host", "ObsHost", "localhost")
    obs_port: int = _field("OBS", "Port", "ObsPort", 4455, 1, 65535)
    obs_password: str = _field("OBS", "Password", "ObsPassword", "")
    # Disable automatic cuts while keeping the connection open.
    obs_auto_switch: bool = _field("OBS", "AutoSwitch", "ObsAutoSwitch", False)

    # Recording part length, configurable only in the INI file.
    record_part_minutes: int = _field("Recording", "PartMinutes", "RecordPartMinutes", 30, 1, 240)
    # Limit encoder load. Zero preserves the source rate.
    record_max_fps: int = _field("Recording", "MaxFps", "RecordMaxFps", 0, 0, 120)
    # Default uses Recordings beside the application. Otherwise use record_dir.
    record_dir_default: bool = _field("Recording", "DefaultDir", "RecordDefaultDir", True)
    record_dir: str = _field("Recording", "Folder", "RecordFolder", "")

    # Draggable sidebar width
    sidebar_width: int = _field("Window", "SidebarWidth", "SidebarWidth", 340, 280, 900)

    # Selected file in [Videos]. An empty value selects camera_id.
    source_video: str = _field("Videos", "Current", "SourceVideo", "")

    @staticmethod
    def limits(name: str) -> tuple[Optional[Number], Optional[Number]]:
        m = Settings.__dataclass_fields__[name].metadata
        return m["min"], m["max"]

    @staticmethod
    def parse(name: str, raw: str):
        """Parse a setting from config.ini or raise ValueError."""
        kind = type(Settings.__dataclass_fields__[name].default)
        raw = raw.strip()
        if kind is bool:   # Parse explicitly because bool("False") is true.
            low = raw.lower()
            if low in ("1", "true", "yes", "on"):
                return True
            if low in ("0", "false", "no", "off"):
                return False
            raise ValueError(raw)
        return raw if kind is str else kind(raw)

    def set(self, name: str, value) -> bool:
        """Store valid values and return False for rejected input."""
        if name == "yolo_backend":
            # Normalize backend names to lowercase and reject unknown values.
            value = str(value).strip().lower()
            if value not in ("auto", "ultralytics", "ultralytics-cpu", "openvino"):
                print(f"WARNING: {name} = {value!r} is invalid, ignored")
                return False
        lo, hi = self.limits(name)
        if (lo is not None and value < lo) or (hi is not None and value > hi):
            print(f"WARNING: {name} = {value} is out of range [{lo}..{hi}], ignored")
            return False
        setattr(self, name, value)
        return True

    def camera(self) -> CameraSettings:
        return CameraSettings(camera_id=self.main_camera_id, width=self.main_camera_width,
                              height=self.main_camera_height, exposure=self.main_camera_exposure,
                              video_path=self.source_video)

    @staticmethod
    def keyed_fields():
        """Yield field name, section, key and legacy key in declaration order."""
        return [(f.name, f.metadata["section"], f.metadata["key"], f.metadata["legacy"])
                for f in fields(Settings)]
