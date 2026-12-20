# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""CakeCam main window. A draggable divider separates the preview from camera, YOLO, zone and
arena controls. Camera status appears below.
"""

from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path
from typing import Optional

import imgui_bundle
from imgui_bundle import hello_imgui, imgui, immvision

from . import ui
from .arena import Arena
from .arena_editor import ArenaEditor
from .camera import CameraSettings, CameraWorker
from .config import load_config, save_config
from .detector import Detector, DetectorConfig
from .director import MAIN, Director, scene_name, zone_counts
from .devices import CameraList
from .file_dialog import FileDialog, FolderDialog
from .obs import ObsClient
from .paths import app_dir
from .recorder import Recorder, RecorderStatus, fmt_duration
from .settings import Settings
from .sources import Source, VideoList, build_sources, current_index
from .ui import ImVec2, hex4, u32
from .video_view import VideoView, encoder_label
from .zone_editor import ZoneEditor
from .zones import TriggerZoneManager, zone_rgb

CPU_ONLY = getattr(sys, "_cakecam_cpu_only", False)
APP_TITLE = "CakeCam (CPU Only)" if CPU_ONLY else "CakeCam"
APP_DIR = app_dir()
CONFIG_PATH = APP_DIR / "config.ini"
DEFAULT_RECORDINGS_DIR = APP_DIR / "Recordings"

STATUS_BAR_H = 28.0
SPLITTER_W = 5.0
ZONE_ROW_H = 26.0
ZONE_LIST_ROWS = 3          # Visible rows before scrolling
CAMERA_ID_RANGE = (0, 63)
VIDEO_FILTERS = [("Video", "*.mp4;*.avi;*.mkv;*.mov;*.wmv;*.webm"), ("All files", "*.*")]
# Backend keys from settings.py and their display names.
DETECTOR_BACKENDS = (("auto", "Auto"), ("ultralytics", "Ultralytics"), ("openvino", "OpenVINO"),
                     ("ultralytics-cpu", "Ultralytics (CPU)"))
MODEL_FILTERS = {
    "auto": ("YOLO model", "*.pt;*.onnx"),
    "ultralytics": ("Ultralytics model", "*.pt"),
    "openvino": ("ONNX model", "*.onnx"),
    "ultralytics-cpu": ("PyTorch model", "*.pt"),
}


class App:
    def __init__(self) -> None:
        self._exited = False
        self.settings = Settings()
        self.zones = TriggerZoneManager()
        self.arena = Arena()
        self.videos = VideoList()
        load_config(self.settings, self.zones, CONFIG_PATH, self.videos, self.arena)
        # Save geometry immediately so a crash cannot erase edits.
        self.zones.on_changed = lambda: self.save(quiet=True)
        self.arena.on_changed = lambda: self.save(quiet=True)

        # Capture sends frames directly to the recorder. The default folder is APP_DIR/Recordings.
        self.recorder = Recorder(self._recordings_dir())
        self.camera = CameraWorker()
        self.camera.set_frame_sink(self.recorder.push_frame)
        self.camera.start()
        self.detector = Detector()
        self.detector.start()
        self.obs = ObsClient()           # Dedicated OBS WebSocket thread
        self.obs.start()
        self.director = Director()       # On-air camera selection
        self.applied: Optional[CameraSettings] = None
        self.apply_camera(save=False)  # Load camera settings from config.ini

        self.editor = ZoneEditor(self.zones)
        self.arena_editor = ArenaEditor(self.arena)
        self.cameras = CameraList()      # Refresh Windows devices in the background
        self.cameras.refresh()
        self.video_dialog = FileDialog()
        self.folder_dialog = FolderDialog()
        self.video = VideoView(self.editor, self.arena_editor, self)
        self.invalid: set[str] = set()   # Invalid fields outlined in red

        self._last_seq = -1
        self._shown_selected = -2   # Previous selection
        self._drop_slot: Optional[int] = None   # Drop indicator
        self.model_dialog = FileDialog()
        self._fps = 0.0
        self._fps_count = 0
        self._fps_t0 = time.monotonic()

    # Data

    def apply_camera(self, save: bool = True) -> None:
        settings = self.settings.camera()
        print(f"Apply camera: {settings}")
        self.camera.apply(settings)
        self.applied = settings
        if save:
            self.save()

    # Recording folder

    def _recordings_dir(self) -> Path:
        """Use APP_DIR/Recordings when Default is enabled or no folder is set."""
        s = self.settings
        if not s.record_dir.strip() or s.record_dir_default:
            return DEFAULT_RECORDINGS_DIR
        p = Path(s.record_dir.strip()).expanduser()
        return p if p.is_absolute() else (APP_DIR / p).resolve()

    def _apply_record_dir(self) -> None:
        """Apply the new recording folder to the next session."""
        self.recorder.set_root(self._recordings_dir())

    def _take_folder_choice(self) -> None:
        folder = self.folder_dialog.result()
        if not folder:
            return
        self.settings.record_dir = folder
        self.settings.record_dir_default = False   # A custom folder disables Default.
        self._apply_record_dir()
        self.save(quiet=True)

    # Source selector above the video

    def list_sources(self) -> list[Source]:
        return build_sources(self.cameras.devices, self.videos, self.settings.main_camera_id)

    def current_index(self) -> int:
        return current_index(self.list_sources(), self.settings.main_camera_id, self.settings.source_video)

    def camera_id(self) -> int:
        return self.settings.main_camera_id

    def refresh_cameras(self) -> None:
        self.cameras.refresh()

    def seek(self, seconds: float) -> None:
        """Seek using the progress bar above the frame."""
        if self.settings.source_video:
            self.camera.seek(seconds)

    def toggle_recording(self) -> None:
        self.recorder.toggle()

    def recording_status(self) -> RecorderStatus:
        return self.recorder.status()

    def toggle_pause(self) -> None:
        """Pause file playback only."""
        if self.settings.source_video:
            self.camera.set_paused(not self.camera.status().paused)

    def select_source(self, index: int) -> None:
        """Switch sources immediately. Pending exposure and resolution edits still require Apply."""
        items = self.list_sources()
        if not 0 <= index < len(items):
            return
        src = items[index]
        s = self.settings
        if src.kind == "camera":
            s.main_camera_id, s.source_video = src.camera_id, ""
            self.invalid.discard("main_camera_id")
        else:
            s.source_video = src.path
        base = self.applied or s.camera()
        new = CameraSettings(camera_id=s.main_camera_id, width=base.width, height=base.height,
                             exposure=base.exposure, video_path=s.source_video)
        if new == self.applied:
            return
        print(f"Switch source: {src.title}")
        self.camera.set_paused(False)
        self.camera.apply(new)
        self.applied = new
        self.save(quiet=True)

    def add_videos(self) -> None:
        """Open the multi-file picker. The GUI consumes its result asynchronously."""
        last = self.videos.paths[-1] if self.videos.paths else ""
        self.video_dialog.open("Add videos", VIDEO_FILTERS, initial=os.path.dirname(last),
                               owner_title=APP_TITLE, multi=True)

    def _take_added_videos(self) -> None:
        paths = self.video_dialog.result()
        if not paths:
            return
        added = self.videos.add(paths)
        print(f"Videos added: {added}")
        self.save(quiet=True)
        if added:   # Show the first new file.
            items = self.list_sources()
            idx = current_index(items, -1, added[0])
            self.select_source(idx)

    def remove_video(self, path: str) -> None:
        """Remove the entry without deleting the file. Return to the camera if it was active."""
        showing = self.settings.source_video == path
        self.videos.remove(path)
        if showing:
            self.settings.source_video = ""
            base = self.applied or self.settings.camera()
            self.applied = CameraSettings(camera_id=self.settings.main_camera_id, width=base.width,
                                          height=base.height, exposure=base.exposure)
            self.camera.apply(self.applied)
        self.save(quiet=True)

    def save(self, quiet: bool = False) -> None:
        save_config(self.settings, self.zones, CONFIG_PATH, quiet=quiet, videos=self.videos,
                    arena=self.arena)

    def _update_fps(self, seq: int, has_frame: bool) -> None:
        if has_frame and seq != self._last_seq:
            self._last_seq = seq
            self._fps_count += 1
        now = time.monotonic()
        if now - self._fps_t0 >= 1.0:
            self._fps = self._fps_count / (now - self._fps_t0)
            self._fps_count, self._fps_t0 = 0, now

    # Root layout

    def gui(self) -> None:
        self._take_added_videos()
        self._take_folder_choice()
        io = imgui.get_io()
        if imgui.is_key_pressed(imgui.Key.space, False) and not io.want_text_input:
            self.toggle_pause()
        self.editor.handle_keys()
        self.arena_editor.handle_keys()

        vp = imgui.get_main_viewport()
        imgui.set_next_window_pos(vp.work_pos)
        imgui.set_next_window_size(vp.work_size)
        flags = (imgui.WindowFlags_.no_decoration | imgui.WindowFlags_.no_move |
                 imgui.WindowFlags_.no_saved_settings | imgui.WindowFlags_.no_bring_to_front_on_focus |
                 imgui.WindowFlags_.no_scroll_with_mouse)
        imgui.push_style_var(imgui.StyleVar_.window_padding, ImVec2(0, 0))
        imgui.push_style_var(imgui.StyleVar_.item_spacing, ImVec2(0, 0))
        imgui.begin("##root", None, flags)

        full = imgui.get_content_region_avail()
        root = imgui.get_cursor_screen_pos()
        content_h = full.y - STATUS_BAR_H
        s = self.settings
        sw_min, _ = Settings.limits("sidebar_width")
        sidebar_w = float(min(max(s.sidebar_width, sw_min), max(sw_min, int(full.x * 0.6))))
        video_w = full.x - sidebar_w - SPLITTER_W

        imgui.begin_child("##video", ImVec2(video_w, content_h), 0,
                          imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse)
        imgui.pop_style_var()  # Spacing applies only to the root layout.
        frame, seq = self.camera.latest_frame()
        # Rescale pixel coordinates before computing the arena ROI.
        if frame is not None:
            fh, fw = frame.shape[:2]
            self.zones.set_frame_size(fw, fh)
            self.arena.set_frame_size(fw, fh)
        # Submit the latest frame and settings asynchronously. Only the detector uses the arena ROI.
        self.detector.configure(DetectorConfig(s.yolo_model, s.yolo_conf,
                                               (s.yolo_imgsz_width, s.yolo_imgsz_height),
                                               self.arena.bounds(), self._detector_backend))
        self.detector.submit(frame, seq)
        det = self.detector.state()
        now = time.monotonic()
        for res_seq, res_dets in self.detector.take_results():
            self.recorder.push_detections(res_seq, res_dets)          # All boxes
            robots_f = [d for d in res_dets if d.conf >= s.yolo_conf]  # Above the UI threshold
            self.director.add_frame(now, self.zones.zones, zone_counts(self.zones.zones, robots_f))
        self.recorder.part_seconds = s.record_part_minutes * 60.0
        self.recorder.max_fps = s.record_max_fps
        self.recorder.yolo_conf = s.yolo_conf
        self._update_fps(seq, frame is not None)
        robots = det.detections if frame is not None and det.status == "ready" else []
        ds = self._direct(now)
        canvas = (max(320, min(s.main_camera_width, 4096)), max(240, min(s.main_camera_height, 4096)))
        self.video.draw(frame, canvas, self.camera.status(), robots, ds.averages,
                        ds.live if ds.live != MAIN else -1)
        imgui.end_child()

        imgui.push_style_var(imgui.StyleVar_.item_spacing, ImVec2(0, 0))
        imgui.same_line()
        self._splitter(content_h)
        imgui.same_line()

        imgui.push_style_color(imgui.Col_.child_bg, hex4(ui.BG_PANEL))
        imgui.push_style_var(imgui.StyleVar_.window_padding, ImVec2(12, 10))
        imgui.begin_child("##panel", ImVec2(sidebar_w, content_h), imgui.ChildFlags_.always_use_window_padding)
        imgui.pop_style_var(2)  # Restore standard panel spacing and padding.
        ui.push_font(False, ui.PANEL_FONT_SIZE)
        self.gui_main_camera()
        self.gui_yolo()
        self.gui_recording()
        self.gui_zones()
        self.gui_arena()
        self.gui_obs()
        imgui.pop_font()
        imgui.end_child()
        imgui.pop_style_color()

        imgui.set_cursor_screen_pos(ImVec2(root.x, root.y + content_h))
        self.gui_status_bar(full.x)
        imgui.end()
        imgui.pop_style_var()

    def _direct(self, now: float):
        """Select the on-air camera and notify OBS when switching is enabled."""
        s = self.settings
        ds = self.director.update(now, self.zones.zones, s.main_camera_id,
                                  s.main_camera_min_hold, s.main_camera_return)
        self.obs.configure(s.obs_host, s.obs_port, s.obs_password)
        self.obs.set_scene(scene_name(ds.camera) if s.obs_auto_switch else None)
        return ds

    def _splitter(self, height: float) -> None:
        p = imgui.get_cursor_screen_pos()
        imgui.invisible_button("##splitter", ImVec2(SPLITTER_W, height))
        hot = imgui.is_item_hovered() or imgui.is_item_active()
        if hot:
            imgui.set_mouse_cursor(imgui.MouseCursor_.resize_ew)
        if imgui.is_item_active():
            dx = imgui.get_io().mouse_delta.x
            if dx:
                lo, hi = Settings.limits("sidebar_width")
                self.settings.sidebar_width = int(min(max(self.settings.sidebar_width - dx, lo), hi))
        if imgui.is_item_deactivated():
            self.save(quiet=True)
        dl = imgui.get_window_draw_list()
        dl.add_rect_filled(p, ImVec2(p.x + SPLITTER_W, p.y + height), u32(ui.BG_APP))
        x = p.x + SPLITTER_W - 1
        dl.add_line(ImVec2(x, p.y), ImVec2(x, p.y + height), u32(ui.ACCENT if hot else ui.BORDER), 1.0)

    # ------------------------------------------------------------------ Camera

    def _int_row(self, label: str, name: str, hint: str = "", indent: float = ui.LEVEL1) -> None:
        """Draw a range-checked integer setting with its label."""
        ui.form_row(label, indent)
        lo, hi = Settings.limits(name)
        rng = f"{lo} .. {hi}" if lo is not None else ""
        tip = ", ".join(x for x in (hint, rng) if x)
        changed, v = ui.int_field(name, getattr(self.settings, name), name in self.invalid, tip)
        if changed:
            if self.settings.set(name, v):
                self.invalid.discard(name)
            else:
                self.invalid.add(name)

    def gui_main_camera(self) -> None:
        s = self.settings
        ui.section("Main Camera")
        if not ui.form_begin("##camera"):
            return
        # Select the device before setting exposure.
        self._int_row("ID", "main_camera_id", "Device index, -1 = no camera")
        self._int_row("Exposure", "main_camera_exposure", "DirectShow units, usually -13..0")
        ui.form_subheader("Resolution")
        self._int_row("Width", "main_camera_width", indent=ui.LEVEL2)
        self._int_row("Height", "main_camera_height", indent=ui.LEVEL2)

        # Apply all device settings together. Blue indicates pending changes.
        dirty = self.applied != self.settings.camera()
        ui.form_row("", note="not applied" if dirty else "")
        if ui.button("Apply", primary=dirty, width=ui.FIELD_W):
            self.apply_camera()

        # Switching changes immediately. Exit time and Return to main control the fallback.
        ui.form_subheader("Switching")
        self._float_row("Min hold", "main_camera_min_hold", "%.1f s",
                        "Keep the main camera on air at least this long", indent=ui.LEVEL2)
        ui.form_row("Return to main", ui.LEVEL2)
        changed, s.main_camera_return = imgui.checkbox("##main_camera_return",
                                                       s.main_camera_return)
        if imgui.is_item_hovered(imgui.HoveredFlags_.delay_normal):
            imgui.set_tooltip("When no zone is needed, switch back to the Main Camera. "
                              "Off: stay on the current zone.")
        if changed:
            self.save(quiet=True)
        imgui.end_table()

    # -------------------------------------------------------------------- YOLO

    def _float_row(self, label: str, name: str, fmt: str, hint: str = "", indent: float = ui.LEVEL1) -> None:
        """Draw a range-checked floating-point setting with its label."""
        ui.form_row(label, indent)
        lo, hi = Settings.limits(name)
        rng = f"{lo:g} .. {hi:g}" if lo is not None else ""
        tip = ", ".join(x for x in (hint, rng) if x)
        changed, v = ui.float_field(name, getattr(self.settings, name), fmt, name in self.invalid, tip)
        if changed:
            if self.settings.set(name, v):
                self.invalid.discard(name)
            else:
                self.invalid.add(name)

    @property
    def _detector_backend(self) -> str:
        # Preserve the original backend preference for the full build.
        return "openvino" if CPU_ONLY else self.settings.yolo_backend

    def gui_yolo(self) -> None:
        s = self.settings
        # Read the result from the file dialog thread.
        path = self.model_dialog.result()
        if path:
            s.yolo_model = path
            print(f"YOLO model: {path}")
            self.save(quiet=True)

        ui.section("YOLO")
        if not ui.form_begin("##yolo"):
            return
        name = os.path.basename(s.yolo_model) if s.yolo_model else "not set"
        missing = bool(s.yolo_model) and not os.path.exists(s.yolo_model)
        ui.form_row("Model", ui.LEVEL1, note=name,
                    note_color=ui.DANGER if missing else (ui.TEXT if s.yolo_model else ui.TEXT_FAINT))
        if not s.yolo_model:
            tip = "Choose an ONNX model (.onnx)" if CPU_ONLY else "Choose a model file"
        else:
            tip = s.yolo_model + (" (file not found)" if missing else "")
        if ui.button("Browse…", width=ui.FIELD_W, enabled=not self.model_dialog.is_open, tooltip=tip):
            filters = [MODEL_FILTERS[self._detector_backend]]
            if not CPU_ONLY:
                filters.append(("All files", "*.*"))
            self.model_dialog.open("Choose YOLO model", filters,
                                   initial=s.yolo_model, owner_title=APP_TITLE)
        self._backend_row()
        self._float_row("Confidence", "yolo_conf", "%.2f", "Minimum detection confidence")
        ui.form_subheader("Image size")
        self._int_row("Width", "yolo_imgsz_width", "Usually a multiple of 32", indent=ui.LEVEL2)
        self._int_row("Height", "yolo_imgsz_height", "Usually a multiple of 32", indent=ui.LEVEL2)
        imgui.end_table()

    def _backend_row(self) -> None:
        """Choose the preferred detection backend."""
        ui.form_row("Backend", ui.LEVEL1)
        if CPU_ONLY:
            imgui.align_text_to_frame_padding()
            imgui.text_unformatted("OpenVINO (CPU)")
            return
        s = self.settings
        labels = dict(DETECTOR_BACKENDS)
        current = labels.get(s.yolo_backend, labels["auto"])
        if imgui.begin_combo("##yolo_backend", current):
            for value, label in DETECTOR_BACKENDS:
                selected = value == s.yolo_backend
                if imgui.selectable(label, selected)[0] and not selected:
                    s.yolo_backend = value
                    self.save(quiet=True)
                if selected:
                    imgui.set_item_default_focus()
            imgui.end_combo()
        if imgui.is_item_hovered(imgui.HoveredFlags_.delay_normal):
            imgui.set_tooltip("Auto: .pt -> YOLO GPU, then YOLO CPU\n"
                              "      .onnx -> OpenVINO (CPU)\n"
                              "Ultralytics: .pt, GPU with CPU fallback\n"
                              "OpenVINO: .onnx only, always CPU\n"
                              "Ultralytics (CPU): only .pt, always CPU")

    # --------------------------------------------------------------- Recording

    def gui_recording(self) -> None:
        s = self.settings
        rec = self.recorder.status()
        ui.section("Recording")
        if not ui.form_begin("##recording"):
            return
        self._int_row("Max FPS", "record_max_fps",
                      "0 = no limit. Frames are selected by capture time before queuing.")

        # Match the YOLO image size subsection.
        ui.form_subheader("Output folder", indent=ui.LEVEL1)

        path = self._recordings_dir()
        folder_name = os.path.basename(path) or str(path)

        ui.form_row("Folder", ui.LEVEL2, note=folder_name,
                    note_color=ui.TEXT if not s.record_dir_default else ui.TEXT_FAINT)

        if ui.button("Browse…", width=ui.FIELD_W,
                     enabled=not self.folder_dialog.is_open and not rec.recording,
                     tooltip=f"Choose a folder for future recordings\nCurrent path:\n{path}"):
            self.folder_dialog.open("Choose recordings folder", initial=str(path),
                                    owner_title=APP_TITLE)

        ui.form_row("Default", ui.LEVEL2)
        changed, s.record_dir_default = imgui.checkbox("##record_dir_default", s.record_dir_default)
        if imgui.is_item_hovered(imgui.HoveredFlags_.delay_normal):
            imgui.set_tooltip(f"Write to {DEFAULT_RECORDINGS_DIR.name}/ next to the program.\n"
                              "Uncheck to write to the folder chosen above")
        if changed:
            self._apply_record_dir()
            self.save(quiet=True)

        imgui.end_table()

    # --------------------------------------------------------------------- OBS

    def _text_row(self, label: str, name: str, hint: str = "", password: bool = False) -> None:
        ui.form_row(label, ui.LEVEL1)
        changed, v = ui.text_field(name, getattr(self.settings, name), password, hint)
        if changed:
            setattr(self.settings, name, v)
        if imgui.is_item_deactivated_after_edit():
            self.save(quiet=True)

    def gui_obs(self) -> None:
        s = self.settings
        ui.section("OBS")
        if not ui.form_begin("##obs"):
            return
        self._text_row("Host", "obs_host", "obs-websocket address, usually localhost")
        self._int_row("Port", "obs_port", "OBS: Tools > WebSocket Server Settings")
        self._text_row("Password", "obs_password", "OBS: Tools > WebSocket Server Settings", password=True)
        ui.form_row("Auto switch", ui.LEVEL1)
        changed, s.obs_auto_switch = imgui.checkbox("##obs_auto", s.obs_auto_switch)
        if imgui.is_item_hovered(imgui.HoveredFlags_.delay_normal):
            imgui.set_tooltip("2 robots in a zone -> scene AICam_<zone camera>, otherwise AICam_<Main Camera ID>")
        if changed:
            self.save(quiet=True)
        imgui.end_table()

    # ----------------------------------------------------------- Trigger zones

    def gui_zones(self) -> None:
        """Align zone controls with Main Camera. Show shortcuts above the video while editing."""
        z = self.zones
        ed = self.editor
        ui.section("Trigger zones")
        # Use a single table for the mode and list heading.
        if ui.form_begin("##zones_head"):
            ui.form_row("Edit on video", ui.LEVEL1)
            changed, ed.enabled = imgui.checkbox("##edit_on_video", ed.enabled)
            if imgui.is_item_hovered(imgui.HoveredFlags_.delay_normal):
                imgui.set_tooltip("While off, clicks on the video don't touch the zones")
            if changed and ed.enabled:
                self._enable_zone_edit()
            # Separate the editing mode from the list.
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.dummy(ImVec2(0, 6))
            ui.form_row("Zones:", ui.LEVEL1)
            imgui.end_table()

        # Place Add below the list on the left.
        imgui.indent(ui.LEVEL1)
        self._zone_list()
        # The 12 px gap includes 2 px of list spacing, 4 px of padding and 6 px of item spacing.
        imgui.dummy(ImVec2(0, 4))
        if ui.button("New zone", width=ui.FIELD_W, tooltip="N, then click points on the video"):
            self._enable_zone_edit()
            z.start_draw()
        imgui.unindent(ui.LEVEL1)

        if z.valid(z.selected):
            self._zone_props(z.selected)

    def _zone_props(self, i: int) -> None:
        z = self.zones
        zone = z.zones[i]
        if not ui.form_begin("##zone"):
            return
        ui.form_subheader(f"Zone {i + 1}")
        ui.form_row("Camera", ui.LEVEL2)
        lo, hi = CAMERA_ID_RANGE
        changed, v = ui.int_field("ZoneCameraId", zone.camera_id, "ZoneCameraId" in self.invalid,
                                  f"Camera to switch to, {lo} .. {hi}")
        if changed:
            if lo <= v <= hi:
                z.set_fields(i, camera_id=v)
                self.invalid.discard("ZoneCameraId")
            else:
                self.invalid.add("ZoneCameraId")
        ui.form_row("Robots", ui.LEVEL2)
        changed, f = imgui.input_float("##ZoneRobots", zone.robots, 0, 0, "%.1f")
        if imgui.is_item_hovered(imgui.HoveredFlags_.delay_normal):
            imgui.set_tooltip("Switch when the average number of robots in the zone\n"
                              "over the last Enter time is above this (1.5 - two robots, 0.5 - one)")
        if changed:
            z.set_fields(i, robots=max(0.0, f))
        ui.form_row("Enter time", ui.LEVEL2)
        changed, f = imgui.input_float("##ZoneEnter", zone.enter_time, 0, 0, "%.1f s")
        if imgui.is_item_hovered(imgui.HoveredFlags_.delay_normal):
            imgui.set_tooltip("Robots are averaged over this time (at least 0.2 s)")
        if changed:
            z.set_fields(i, enter_time=max(0.0, f))
        ui.form_row("Exit time", ui.LEVEL2)
        changed, f = imgui.input_float("##ZoneExit", zone.exit_time, 0, 0, "%.1f s")
        if imgui.is_item_hovered(imgui.HoveredFlags_.delay_normal):
            imgui.set_tooltip("Back to the main camera after this zone (and every other) is inactive this long")
        if changed:
            z.set_fields(i, exit_time=max(0.0, f))
        ui.form_row("Min hold", ui.LEVEL2)
        changed, f = imgui.input_float("##ZoneHold", zone.min_hold, 0, 0, "%.1f s")
        if changed:
            z.set_fields(i, min_hold=max(0.0, f))

        status = z.status(i)
        ui.form_row("Shape", ui.LEVEL2, note=status or f"{len(zone.points)} points",
                    note_color=ui.DANGER if status == "crossed" else ui.TEXT_FAINT)
        if ui.button("Redraw", width=ui.FIELD_W):
            self._enable_zone_edit()
            z.start_draw(redraw=i)
        # Delete the selected zone. Ctrl+Z restores it.
        ui.form_row("")
        imgui.push_style_color(imgui.Col_.text, hex4(ui.DANGER))
        if ui.button("Delete", width=ui.FIELD_W, tooltip="Del, Ctrl+Z to undo"):
            z.delete(i)
        imgui.pop_style_color()
        imgui.end_table()

    def _zone_list(self) -> None:
        """Keep the panel height fixed by scrolling after ZONE_LIST_ROWS rows."""
        z = self.zones
        pad, spacing = 3.0, 2.0
        h = ZONE_LIST_ROWS * ZONE_ROW_H + (ZONE_LIST_ROWS - 1) * spacing + pad * 2
        imgui.push_style_color(imgui.Col_.child_bg, hex4(ui.INPUT))
        imgui.push_style_var(imgui.StyleVar_.window_padding, ImVec2(pad, pad))
        imgui.push_style_var(imgui.StyleVar_.item_spacing, ImVec2(0, spacing))
        imgui.push_style_var(imgui.StyleVar_.child_rounding, 2.0)
        imgui.begin_child("##zone_list", ImVec2(0, h), imgui.ChildFlags_.borders)
        if not z.zones:
            imgui.set_cursor_pos(ImVec2(8, (h - imgui.get_text_line_height()) / 2))
            imgui.text_colored(hex4(ui.TEXT_FAINT), "No zones yet.")

        dl = imgui.get_window_draw_list()
        th = imgui.get_text_line_height()
        # Show the insertion line while dragging. Commit the new order on release.
        rows: list[float] = []   # Screen position of each row
        row_x = row_w = 0.0
        dragging = released = -1
        for i, zone in enumerate(z.zones):
            imgui.push_id(str(id(zone)))
            p = imgui.get_cursor_screen_pos()
            row_x, row_w = p.x, imgui.get_content_region_avail().x
            rows.append(p.y)
            if imgui.selectable("##row", i == z.selected, 0, ImVec2(0, ZONE_ROW_H))[0]:
                z.select(i)
            if imgui.is_item_active() and imgui.is_mouse_dragging(imgui.MouseButton_.left):
                dragging = i
            if imgui.is_item_deactivated():
                released = i
            if imgui.is_item_hovered(imgui.HoveredFlags_.delay_normal) and not imgui.is_item_active():
                imgui.set_tooltip("Drag to reorder: the zone higher in the list wins")
            # Scroll to the zone selected in the preview.
            if i == z.selected and z.selected != self._shown_selected:
                imgui.set_scroll_here_y()
            faded = 0.45 if dragging == i else 1.0   # Dim the dragged row
            ty = p.y + (ZONE_ROW_H - th) / 2
            dl.add_rect_filled(ImVec2(p.x + 6, p.y + ZONE_ROW_H / 2 - 4),
                               ImVec2(p.x + 14, p.y + ZONE_ROW_H / 2 + 4), u32(zone_rgb(i), faded), 1.0)
            dl.add_text(ImVec2(p.x + 22, ty), u32(ui.TEXT, faded), f"Zone {i + 1}")
            right = f"Cam {zone.camera_id}"
            status = z.status(i)
            if status:
                right = f"{status}   {right}"
            rw = imgui.calc_text_size(right).x
            dl.add_text(ImVec2(p.x + row_w - rw - 6, ty),
                        u32(ui.DANGER if status == "crossed" else ui.LABEL, faded), right)
            imgui.pop_id()

        if dragging >= 0:
            # Use the nearest row boundary, including both ends of the list.
            my = imgui.get_mouse_pos().y
            slot = sum(1 for top in rows if my > top + ZONE_ROW_H / 2)
            self._drop_slot = slot
            y = rows[slot] - spacing / 2 if slot < len(rows) else rows[-1] + ZONE_ROW_H + spacing / 2
            dl.add_line(ImVec2(row_x, y), ImVec2(row_x + row_w, y), u32(ui.ACCENT), 2.0)
            # Scroll when dragging near the edge.
            top = imgui.get_window_pos().y
            if my < top + 8:
                imgui.set_scroll_y(max(0.0, imgui.get_scroll_y() - 4))
            elif my > top + h - 8:
                imgui.set_scroll_y(min(imgui.get_scroll_max_y(), imgui.get_scroll_y() + 4))
        elif released >= 0 and self._drop_slot is not None:
            slot, self._drop_slot = self._drop_slot, None
            dst = slot - 1 if slot > released else slot
            if dst != released:
                z.begin_change()
                z.reorder(released, dst)   # One undo step
                z.end_change()
        else:
            self._drop_slot = None
        self._shown_selected = z.selected
        imgui.end_child()
        imgui.pop_style_var(3)
        imgui.pop_style_color()

    # -------------------------------------------------------------------- Arena

    def _enable_zone_edit(self) -> None:
        """Only one editor can own mouse and keyboard input at a time."""
        self.editor.enabled = True
        self.arena_editor.enabled = False
        self.arena.cancel_draw()

    def _enable_arena_edit(self) -> None:
        self.arena_editor.enabled = True
        self.editor.enabled = False
        self.zones.cancel_draw()

    def gui_arena(self) -> None:
        """Draw the arena outline controls."""
        a = self.arena
        ae = self.arena_editor
        ui.section("Arena")
        if not ui.form_begin("##arena"):
            return
        ui.form_row("Edit on video", ui.LEVEL1)
        changed, ae.enabled = imgui.checkbox("##arena_edit_on_video", ae.enabled)
        if imgui.is_item_hovered(imgui.HoveredFlags_.delay_normal):
            imgui.set_tooltip("While off, clicks on the video don't touch the arena")
        if changed and ae.enabled:
            self._enable_arena_edit()

        status = a.status()
        ui.form_row("Shape", ui.LEVEL1, note=status or f"{len(a.points)} points",
                    note_color=ui.DANGER if status == "crossed" else ui.TEXT_FAINT)
        label = "Redraw" if a.points else "Draw"
        if ui.button(label, width=ui.FIELD_W,
                     tooltip="Click points on the video; Enter or click the first point to finish"):
            self._enable_arena_edit()
            a.start_draw()

        ui.form_row("")
        imgui.push_style_color(imgui.Col_.text, hex4(ui.DANGER))
        if ui.button("Delete", width=ui.FIELD_W, enabled=bool(a.points) or a.drawing,
                     tooltip="Delete the arena (Ctrl+Z to undo)"):
            a.delete()
        imgui.pop_style_color()
        imgui.end_table()
        ui.hint_text("YOLO sees only the box around the arena; the video stays full.")

    # Status bar

    def gui_status_bar(self, width: float) -> None:
        """Show camera status here and a status dot in the source selector."""
        p = imgui.get_cursor_screen_pos()
        dl = imgui.get_window_draw_list()
        dl.add_rect_filled(p, ImVec2(p.x + width, p.y + STATUS_BAR_H), u32(ui.BG_STATUS))
        dl.add_line(p, ImVec2(p.x + width, p.y), u32(ui.BORDER), 1.0)

        st = self.camera.status()
        th = imgui.get_text_line_height()
        y = p.y + (STATUS_BAR_H - th) / 2
        x = p.x + 14

        def put(text: str, color: int, gap: float = 18.0) -> None:
            nonlocal x
            dl.add_text(ImVec2(x, y), u32(color), text)
            x += imgui.calc_text_size(text).x + gap

        def dot(color: int) -> None:
            nonlocal x
            dl.add_circle_filled(ImVec2(x + 4, y + th / 2 + 1), 4, u32(color))
            x += 14

        rec = self.recorder.status()
        if st.video_path:
            name = os.path.basename(st.video_path)
            if st.error:
                dot(ui.DANGER)
                put(f"{name}: {st.error}", ui.TEXT)
            elif st.opened:
                dot(ui.WARNING if st.paused else ui.SUCCESS)
                put(name, ui.TEXT, 10)
                put(f"{st.actual_width} × {st.actual_height}, {st.actual_fps:.0f} fps"
                    + (", paused" if st.paused else ""), ui.LABEL)
            else:
                dot(ui.TEXT_FAINT)
                put(f"Opening {name}…", ui.TEXT)
        elif st.opened:
            dot(ui.WARNING if st.exposure_mismatch else ui.SUCCESS)
            put(f"Camera {st.camera_id}", ui.TEXT, 10)
            fps = rec.camera_fps if rec.recording else self._fps
            put(f"{st.actual_width} × {st.actual_height}, {fps:.1f} fps", ui.LABEL)
            a = self.applied
            if (st.actual_width, st.actual_height) != (a.width, a.height):
                put(f"{ui.ICON_WARN} requested {a.width} × {a.height}", ui.WARNING)
            if st.exposure_mismatch:
                put(f"{ui.ICON_WARN} exposure {st.exposure_requested} not accepted "
                    f"(camera: {st.exposure_actual:g})", ui.WARNING)
        elif st.disabled:
            dot(ui.TEXT_FAINT)
            put("No camera (ID = -1)", ui.TEXT)
        else:
            dot(ui.DANGER)
            put(f"No camera {st.camera_id}, retrying", ui.TEXT)

        n = len(self.zones.zones)
        put(f"{n} zone{'s' if n != 1 else ''}", ui.LABEL)

        o = self.obs.status()
        if o.state == "connected":
            dot(ui.SUCCESS)
            put("OBS", ui.TEXT, 10)
            put(o.scene + ("" if self.settings.obs_auto_switch else " (auto switch off)"),
                ui.LABEL if not o.message else ui.WARNING, 10 if o.message else 18)
            if o.message:
                put(f"{ui.ICON_WARN} {o.message}", ui.WARNING)
        elif o.state == "connecting":
            dot(ui.WARNING)
            put("OBS connecting…", ui.TEXT)
        elif o.state == "error":
            dot(ui.DANGER)
            put(f"OBS: {o.message}", ui.TEXT)

        if rec.recording:
            dot(ui.DANGER)
            put(f"REC {fmt_duration(rec.elapsed)}", ui.TEXT, 10)
            put(f"{rec.recording_fps:.1f} fps  {encoder_label(rec.encoder)}", ui.LABEL)
            if rec.dropped:
                put(f"{ui.ICON_WARN} {rec.dropped} dropped", ui.WARNING)
        if rec.error:
            put(f"{ui.ICON_WARN} {rec.error}", ui.WARNING)

        # Detector state, FPS and robot count.
        d = self.detector.state()
        x += 6
        if d.status == "ready":
            label, color = self._detector_label(d.backend, d.device)
            dot(color)
            n = len(d.detections)
            put(label, color, 10)
            put(f"{d.fps:.0f} fps, {n} robot{'s' if n != 1 else ''}", ui.LABEL)
        elif d.status == "loading":
            dot(ui.WARNING)
            # Identify the backend and device while loading.
            label = self._detector_label(d.backend, d.device)[0] if d.backend else "Detector"
            put(f"{label} loading {d.message}…", ui.TEXT)
        elif d.status == "error":
            dot(ui.DANGER)
            # Prefix older messages that lack a backend label.
            msg = d.message
            if not msg.startswith(("YOLO", "OpenVINO")):
                msg = f"YOLO: {msg}"
            put(ui.fit(msg, max(0.0, width - (x - p.x) - 12)), ui.DANGER)
        else:
            dot(ui.TEXT_FAINT)
            put("YOLO: no model", ui.LABEL)
        imgui.dummy(ImVec2(width, STATUS_BAR_H))

    @staticmethod
    def _detector_label(backend: str, device: str) -> tuple[str, int]:
        """Return the active backend label and color."""
        if backend == "ultralytics-gpu":
            return "YOLO (GPU)", ui.SUCCESS
        if backend == "ultralytics-cpu":
            return "YOLO (CPU)", ui.WARNING
        if backend == "openvino":
            return "OpenVINO (CPU)", ui.WARNING
        return "YOLO", ui.TEXT

    # --------------------------------------------------------------- lifecycle

    def on_exit(self) -> None:
        """Stop workers and save settings once, on normal exit or in the cleanup path."""
        if self._exited:
            return
        self._exited = True
        try:
            self.save()
        finally:
            self.recorder.stop()            # Stop accepting frames
            self.obs.stop()
            self.detector.stop()
            self.camera.stop()
            self.recorder.stop(wait=True)   # Drain the queue and close the file

    def run(self) -> None:
        ui.set_app_id("CakeCam.Desktop.CPU" if CPU_ONLY else "CakeCam.Desktop.Full")
        immvision.use_bgr_color_order()
        # Use the custom window icon and the bundled fonts.
        assets = Path(__file__).resolve().parents[1] / "assets"
        hello_imgui.set_assets_folder(str(assets))
        hello_imgui.add_assets_search_path(str(Path(imgui_bundle.__file__).parent / "assets"))

        rp = hello_imgui.RunnerParams()
        rp.app_window_params.window_title = APP_TITLE
        rp.app_window_params.window_geometry.size = (1600, 900)
        rp.app_window_params.restore_previous_geometry = True
        rp.ini_filename = str(APP_DIR / "imgui_layout.ini")
        rp.fps_idling.enable_idling = False  # Refresh video even when idle

        rp.imgui_window_params.default_imgui_window_type = hello_imgui.DefaultImGuiWindowType.no_default_window
        rp.imgui_window_params.show_menu_bar = False
        rp.imgui_window_params.show_status_bar = False
        # Dragging a vertex must not move the window.
        rp.imgui_window_params.config_windows_move_from_title_bar_only = True

        rp.callbacks.load_additional_fonts = ui.load_fonts
        rp.callbacks.setup_imgui_style = ui.apply_style
        icons = []
        rp.callbacks.post_init = lambda: icons.extend(ui.setup_window(str(assets / "CakeCam.ico")))
        rp.callbacks.show_gui = self.gui
        rp.callbacks.before_exit = self.on_exit

        # Close normally on Ctrl+C or Ctrl+Break so settings are saved.
        def request_exit(*_args) -> None:
            rp.app_shall_exit = True

        signal.signal(signal.SIGINT, request_exit)
        if hasattr(signal, "SIGBREAK"):
            signal.signal(signal.SIGBREAK, request_exit)
        try:
            hello_imgui.run(rp)
        finally:
            ui.release_window_icons(icons)
            self.on_exit()   # An exception may bypass before_exit.
