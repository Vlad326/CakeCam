# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Test detector modes without opening a window or camera."""

from unittest.mock import Mock

from cakecam import app, detector
from cakecam.settings import Settings


def test_cpu_only_uses_onnx_without_overwriting_full_settings(monkeypatch):
    monkeypatch.setattr(app, "CPU_ONLY", True)
    window = app.App.__new__(app.App)
    window.settings = Settings(yolo_backend="ultralytics", yolo_model="old.pt")
    assert window._detector_backend == "openvino"
    assert window.settings.yolo_backend == "ultralytics"

    # Even a legacy config path must not load PyTorch.
    for name in ("old.pt", "old.engine"):
        model, error = detector._load_model(name, (640, 640), window._detector_backend)
        assert model is None and "use .onnx" in error

    ui, imgui = Mock(), Mock()
    monkeypatch.setattr(app, "ui", ui)
    monkeypatch.setattr(app, "imgui", imgui)
    window.model_dialog = Mock(is_open=False)
    window.model_dialog.result.return_value = None
    window._float_row = window._int_row = Mock()
    window.gui_yolo()
    assert window.model_dialog.open.call_args.args[1] == [("ONNX model", "*.onnx")]
    imgui.text_unformatted.assert_called_once_with("OpenVINO (CPU)")
    imgui.begin_combo.assert_not_called()


def test_full_build_respects_backend_selection():
    window = app.App.__new__(app.App)
    window.settings = Settings()
    for backend, _ in app.DETECTOR_BACKENDS:
        window.settings.yolo_backend = backend
        assert window._detector_backend == backend
