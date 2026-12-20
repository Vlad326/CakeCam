# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Test setting validation and config.ini persistence."""

import pytest

from cakecam.config import load_config, save_config
from cakecam.settings import Settings
from cakecam.zones import TriggerZoneManager


def test_parse_uses_field_type():
    assert Settings.parse("main_camera_id", " 2 ") == 2
    assert Settings.parse("yolo_conf", "0.35") == pytest.approx(0.35)
    assert Settings.parse("yolo_model", "  C:/models/best.pt ") == "C:/models/best.pt"
    with pytest.raises(ValueError):
        Settings.parse("yolo_imgsz_width", "abc")


def test_set_checks_range():
    s = Settings()
    assert not s.set("yolo_conf", 1.5)
    assert not s.set("yolo_conf", 0.0)
    assert s.set("yolo_conf", 0.25) and s.yolo_conf == 0.25
    assert not s.set("yolo_imgsz_width", 16)
    assert s.set("yolo_imgsz_height", 480) and s.yolo_imgsz_height == 480
    assert s.set("yolo_model", "any/path.onnx")          # Strings have no numeric bounds.


def test_set_accepts_ultralytics_cpu_backend():
    s = Settings()
    assert s.set("yolo_backend", "Ultralytics-CPU")
    assert s.yolo_backend == "ultralytics-cpu"
    assert not s.set("yolo_backend", "cpu")              # Reject misspelled values.


def test_config_round_trip_with_yolo(tmp_path):
    path = tmp_path / "config.ini"
    s = Settings()
    s.main_camera_id = 2
    s.yolo_model = "C:\\\u041c\u043e\u0434\u0435\u043b\u0438 CakeCam\\best v2.pt"         # Spaces and Cyrillic characters
    s.yolo_conf = 0.42
    s.yolo_imgsz_width, s.yolo_imgsz_height = 960, 544
    save_config(s, TriggerZoneManager(), path, quiet=True)

    s2 = Settings()
    load_config(s2, TriggerZoneManager(), path)
    assert s2 == s


@pytest.mark.parametrize("section, key", [("OBS", "Password"), ("PanelValues", "ObsPassword")])
def test_obs_password_masked_only_in_log(tmp_path, capsys, section, key):
    path = tmp_path / "config.ini"
    path.write_text(f"[{section}]\n{key}=test%secret\n[MainCamera]\nId=2\n", encoding="utf-8")
    settings = Settings()
    load_config(settings, TriggerZoneManager(), path)
    log = capsys.readouterr().out
    assert f"[{section}] {key} = ********" in log
    assert "test%secret" not in log
    assert "[MainCamera] Id = 2" in log
    assert settings.obs_password == "test%secret"


def test_malformed_config_keeps_password_out_of_log(tmp_path, capsys):
    path = tmp_path / "config.ini"
    path.write_text("Password=test%secret\n", encoding="utf-8")
    load_config(Settings(), TriggerZoneManager(), path)
    log = capsys.readouterr().out
    assert "cannot parse" in log and "test%secret" not in log


def test_old_config_without_yolo_keeps_defaults(tmp_path):
    path = tmp_path / "config.ini"
    path.write_text("[PanelValues]\nCameraExposure=-7\nCameraId=1\nCameraWidth=1280\n"
                    "CameraHeight=1024\nSidebarWidth=352\n", encoding="utf-8")
    s = Settings()
    load_config(s, TriggerZoneManager(), path)
    assert (s.main_camera_exposure, s.main_camera_id, s.sidebar_width) == (-7, 1, 352)
    d = Settings()
    assert (s.yolo_model, s.yolo_conf, s.yolo_imgsz_width, s.yolo_imgsz_height) == \
           (d.yolo_model, d.yolo_conf, d.yolo_imgsz_width, d.yolo_imgsz_height)


def test_bad_values_in_config_are_ignored(tmp_path):
    path = tmp_path / "config.ini"
    path.write_text("[PanelValues]\nYoloConf=abc\nYoloImgszWidth=10\nYoloModel=m.pt\n", encoding="utf-8")
    s = Settings()
    load_config(s, TriggerZoneManager(), path)
    assert s.yolo_conf == Settings().yolo_conf             # Parse failure
    assert s.yolo_imgsz_width == Settings().yolo_imgsz_width  # Out of range
    assert s.yolo_model == "m.pt"


def test_config_is_split_into_sections(tmp_path):
    import configparser
    from cakecam.arena import Arena
    from cakecam.sources import VideoList
    path = tmp_path / "config.ini"
    s = Settings()
    s.source_video = r"D:\fights\final.mp4"
    videos = VideoList()
    videos.add([r"D:\fights\a.mp4", r"D:\fights\final.mp4"])
    save_config(s, TriggerZoneManager(), path, quiet=True, videos=videos, arena=Arena())

    p = configparser.ConfigParser(interpolation=None)
    p.optionxform = str
    p.read(path, encoding="utf-8")
    assert p.sections() == ["MainCamera", "YOLO", "OBS", "Recording", "Window", "Videos",
                            "TriggerZones", "Arena"]
    assert list(p["MainCamera"]) == ["Id", "Exposure", "Width", "Height", "MinHold", "ReturnToMain"]
    assert list(p["YOLO"]) == ["Model", "Backend", "Confidence", "ImageWidth", "ImageHeight"]
    assert list(p["Videos"]) == ["Current", "Count", "Video1", "Video2"]
    assert p["Videos"]["Current"] == r"D:\fights\final.mp4"
    assert list(p["Arena"]) == ["Coords"]

    s2, v2, a2 = Settings(), VideoList(), Arena()
    load_config(s2, TriggerZoneManager(), path, v2, a2)
    assert s2 == s and v2.paths == videos.paths and a2.points == []


def test_legacy_panel_values_migrate_on_save(tmp_path):
    path = tmp_path / "config.ini"
    path.write_text("[PanelValues]\nCameraId=3\nYoloConf=0.3\nSourceVideo=C:\v.mp4\n"
                    "[Camera]\nExposure=-8\n", encoding="utf-8")
    s = Settings()
    load_config(s, TriggerZoneManager(), path)
    assert (s.main_camera_id, s.yolo_conf, s.source_video, s.main_camera_exposure) == (3, 0.3, "C:\v.mp4", -8)
    save_config(s, TriggerZoneManager(), path, quiet=True)
    text = path.read_text(encoding="utf-8")
    assert "PanelValues" not in text and "Id=3" in text and "Confidence=0.3" in text


def test_new_section_wins_over_legacy(tmp_path):
    path = tmp_path / "config.ini"
    path.write_text("[PanelValues]\nCameraId=1\n[Camera]\nId=4\n[MainCamera]\nId=5\n", encoding="utf-8")
    s = Settings()
    load_config(s, TriggerZoneManager(), path)
    assert s.main_camera_id == 5


def test_old_camera_section_is_read(tmp_path):
    path = tmp_path / "config.ini"
    path.write_text("[Camera]\nId=2\nExposure=-9\n", encoding="utf-8")
    s = Settings()
    load_config(s, TriggerZoneManager(), path)
    assert (s.main_camera_id, s.main_camera_exposure) == (2, -9)
    save_config(s, TriggerZoneManager(), path, quiet=True)
    assert path.read_text(encoding="utf-8").startswith("[MainCamera]\nId=2\nExposure=-9\n")


def test_bool_setting_parses_text():
    assert Settings.parse("obs_auto_switch", "False") is False
    assert Settings.parse("obs_auto_switch", " true ") is True
    assert Settings.parse("obs_auto_switch", "1") is True
    with pytest.raises(ValueError):
        Settings.parse("obs_auto_switch", "maybe")


def test_main_return_defaults_to_on_and_parses():
    assert Settings().main_camera_return is True
    assert Settings.parse("main_camera_return", "off") is False
    assert Settings.parse("main_camera_return", "yes") is True
