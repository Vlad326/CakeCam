# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Render video, editor overlays, hints and warnings in the preview area."""

from __future__ import annotations

from typing import Optional, Protocol, Sequence

import numpy as np
from imgui_bundle import imgui, immvision

from . import ui
from .arena import DEFAULT_LINE_COLOR, DEFAULT_LINE_THICKNESS
from .arena_editor import ArenaEditor
from .camera import CameraStatus
from .detector import Detection
from .recorder import RecorderStatus, fmt_duration
from .ui import ImVec2, u32
from .sources import Source
from .zone_editor import ZoneEditor


class SourceControl(Protocol):
    """Operations the source selector needs from App."""
    def list_sources(self) -> list[Source]: ...
    def current_index(self) -> int: ...
    def camera_id(self) -> int: ...
    def select_source(self, index: int) -> None: ...
    def add_videos(self) -> None: ...
    def remove_video(self, path: str) -> None: ...
    def refresh_cameras(self) -> None: ...
    def toggle_pause(self) -> None: ...
    def seek(self, seconds: float) -> None: ...
    def toggle_recording(self) -> None: ...
    def recording_status(self) -> RecorderStatus: ...

SWITCHER_TOP = 12         # Selector top margin
SWITCHER_H = 34
SEEK_HIT_H = 14.0         # Clickable seek bar height


def encoder_label(name: str) -> str:
    return {"hevc_nvenc": "HEVC NVENC", "h264_nvenc": "H.264 NVENC",
            "libx264": "x264"}.get(name, name)


def _record_tooltip(st: RecorderStatus, anchor: ImVec2) -> None:
    if not (st.recording or st.received or st.session_dir or st.error):
        return
    # Restore padding for the recording tooltip in the unpadded preview.
    imgui.push_style_var(imgui.StyleVar_.window_padding, ImVec2(16, 12))
    imgui.push_style_var(imgui.StyleVar_.window_rounding, 10.0)
    imgui.push_style_var(imgui.StyleVar_.popup_rounding, 10.0)
    imgui.push_style_color(imgui.Col_.popup_bg, ui.hex4(ui.BG_PANEL))
    imgui.set_next_window_pos(anchor, pivot=ImVec2(1, 1))
    if imgui.begin_tooltip():
        _record_details(st)
        imgui.end_tooltip()
    imgui.pop_style_color()
    imgui.pop_style_var(3)


def _record_details(st: RecorderStatus) -> None:
    if st.recording or st.received or st.session_dir:
        title = "Recording · Live FPS" if st.recording else "Last recording · Average FPS"
        imgui.text_colored(ui.hex4(ui.LABEL), title)
        rows = (
            ("Input FPS", f"{st.camera_fps:.2f}"),
            ("Recording FPS", f"{st.recording_fps:.2f}"),
            ("Encoder", encoder_label(st.encoder) or "…"),
            ("Part", str(st.part)),
            ("Frames", str(st.frames)),
            ("Limited", str(st.limited)),
            ("Queue drops", str(st.dropped)),
        )
        value_x = imgui.get_cursor_pos_x() + imgui.calc_text_size("Recording FPS").x + 24
        for label, value in rows:
            imgui.text_colored(ui.hex4(ui.LABEL), label)
            imgui.same_line(value_x)
            warn = label == "Queue drops" and st.dropped
            imgui.text_colored(ui.hex4(ui.WARNING if warn else ui.TEXT), value)
        if st.session_dir or st.error:
            imgui.separator()
    if st.session_dir:
        imgui.text_unformatted(st.session_dir)
    if st.error:
        imgui.text_colored(ui.hex4(ui.WARNING), st.error)


class VideoView:
    def __init__(self, editor: ZoneEditor, arena_editor: ArenaEditor, sources: "SourceControl") -> None:
        self.editor = editor
        self.arena_editor = arena_editor
        # Route source selection through App.
        self.sources = sources
        self._popup_was_open = False
        # Exclude the selector rectangle from editor hit testing.
        self._switcher_rect: Optional[tuple[ImVec2, ImVec2]] = None
        self._playback_rect: Optional[tuple[ImVec2, ImVec2]] = None
        self._seekbar_rect: Optional[tuple[ImVec2, ImVec2]] = None
        self._record_rect: Optional[tuple[ImVec2, ImVec2]] = None
        self._record_hover_width = 0.0
        self._seek_frac: Optional[float] = None   # Seek fraction while dragging, otherwise None
        self._seek_sent = -1.0

    def draw(self, frame: Optional[np.ndarray], canvas: tuple[int, int], status: CameraStatus,
             detections: Sequence[Detection] = (), zone_counts: Sequence[float] = (),
             active_zone: int = -1, arena_color: int = DEFAULT_LINE_COLOR,
             arena_thickness: float = DEFAULT_LINE_THICKNESS) -> None:
        avail = imgui.get_content_region_avail()
        top_left = imgui.get_cursor_screen_pos()
        dl = imgui.get_window_draw_list()
        dl.add_rect_filled(top_left, ImVec2(top_left.x + avail.x, top_left.y + avail.y), u32(ui.BG_VIDEO))
        if avail.x < 2 or avail.y < 2:
            return

        if frame is not None:
            h, w = frame.shape[:2]
        else:
            w, h = canvas
        margin = 12.0
        k = min((avail.x - 2 * margin) / w, (avail.y - 2 * margin) / h)
        k = max(k, 1e-3)
        size = ImVec2(w * k, h * k)
        origin = ImVec2(top_left.x + (avail.x - size.x) / 2, top_left.y + (avail.y - size.y) / 2)

        imgui.set_cursor_screen_pos(origin)
        if frame is not None:
            immvision.image_display("##video", frame, (int(size.x), int(size.y)), refresh_image=True)
        else:
            imgui.dummy(size)
            self._no_camera(dl, origin, size, status)

        # Rescale arena and zone pixels when frame dimensions change.
        self.editor.z.set_frame_size(w, h)
        self.arena_editor.a.set_frame_size(w, h)

        def to_screen(p: tuple[float, float]) -> ImVec2:
            return ImVec2(origin.x + p[0] * k, origin.y + p[1] * k)

        def clamp(p: tuple[float, float]) -> tuple[int, int]:
            return (min(max(int(round(p[0])), 0), w - 1), min(max(int(round(p[1])), 0), h - 1))

        self._camera_switcher(top_left, avail, status)

        dl.push_clip_rect(top_left, ImVec2(top_left.x + avail.x, top_left.y + avail.y), True)
        mouse_frame = self._mouse_frame(origin, k, w, h)
        self.editor.update(mouse_frame, clamp, k)
        self.arena_editor.update(mouse_frame, clamp, k)
        # Draw the arena behind the zones.
        self.arena_editor.draw(dl, to_screen, mouse_frame, arena_color, arena_thickness)
        self.editor.draw(dl, to_screen, mouse_frame, zone_counts, active_zone)
        self._draw_detections(dl, to_screen, detections)
        # Hide playback and recording controls during editing to keep edge vertices accessible.
        controls = not self.editor.enabled and not self.arena_editor.enabled
        has_player = frame is not None and bool(status.video_path) and controls
        if has_player:
            self._draw_playback(dl, origin, size, status)
        else:
            self._playback_rect = None
            self._seekbar_rect = None
        rec = self.sources.recording_status()
        if controls and (frame is not None or rec.recording):
            bottom = origin.y + size.y - (SEEK_HIT_H + 6 if has_player else 10)
            self._draw_record(dl, origin, size, bottom, rec)
        else:
            self._record_rect = None
            self._record_hover_width = 0.0
        banner = self.editor.banner() or self.arena_editor.banner(arena_color)
        if banner is not None:
            y = top_left.y + SWITCHER_TOP + SWITCHER_H + 20
            ui.pill(dl, ImVec2(top_left.x + avail.x / 2, y), banner[0], dot=banner[1], bg_alpha=0.85)
        dl.pop_clip_rect()

    # ---------------------------------------------------------------- no camera

    @staticmethod
    def _no_camera(dl: imgui.ImDrawList, origin: ImVec2, size: ImVec2, status: CameraStatus) -> None:
        dl.add_rect_filled(origin, ImVec2(origin.x + size.x, origin.y + size.y), u32(0x0E0F11), 4.0)
        dl.add_rect(origin, ImVec2(origin.x + size.x, origin.y + size.y), u32(ui.BORDER), 4.0)
        cx, cy = origin.x + size.x / 2, origin.y + size.y / 2
        sub = ("Camera disabled (ID = -1)" if status.disabled
               else f"Waiting for camera {status.camera_id}…")

        ui.push_font(False, 40)
        isz = imgui.calc_text_size(ui.ICON_NO_VIDEO)
        dl.add_text(ImVec2(cx - isz.x / 2, cy - 64), u32(ui.TEXT_FAINT), ui.ICON_NO_VIDEO)
        imgui.pop_font()
        ui.push_font(True, ui.FONT_SIZE_LARGE)
        tsz = imgui.calc_text_size("No camera")
        dl.add_text(ImVec2(cx - tsz.x / 2, cy - 8), u32(ui.TEXT), "No camera")
        imgui.pop_font()
        ssz = imgui.calc_text_size(sub)
        dl.add_text(ImVec2(cx - ssz.x / 2, cy + 24), u32(ui.LABEL), sub)

    # YOLO detections

    def _draw_playback(self, dl: imgui.ImDrawList, origin: ImVec2, size: ImVec2, st: CameraStatus) -> None:
        """Draw the seek bar, pause control and playback time."""
        y = origin.y + size.y
        dur = st.video_duration

        # Use a full-width invisible button for seeking.
        imgui.set_cursor_screen_pos(ImVec2(origin.x, y - SEEK_HIT_H))
        imgui.invisible_button("##seekbar", ImVec2(max(size.x, 1.0), SEEK_HIT_H))
        hot = imgui.is_item_hovered() or imgui.is_item_active()
        mouse_frac = min(max((imgui.get_mouse_pos().x - origin.x) / max(size.x, 1.0), 0.0), 1.0)
        if imgui.is_item_active() and dur > 0:
            # Follow the pointer during dragging. Capture consumes only the latest seek.
            self._seek_frac = mouse_frac
            if abs(mouse_frac - self._seek_sent) > 0.002:
                self.sources.seek(mouse_frac * dur)
                self._seek_sent = mouse_frac
        else:
            self._seek_frac = None
            self._seek_sent = -1.0
        frac = self._seek_frac if self._seek_frac is not None else (
            min(max(st.video_pos / dur, 0.0), 1.0) if dur > 0 else 0.0)
        if hot:
            imgui.set_mouse_cursor(imgui.MouseCursor_.hand)

        bar_h = 6.0 if hot else 3.0
        dl.add_rect_filled(ImVec2(origin.x, y - bar_h), ImVec2(origin.x + size.x, y), u32(0x000000, 0.55))
        dl.add_rect_filled(ImVec2(origin.x, y - bar_h), ImVec2(origin.x + size.x * frac, y), u32(ui.ACCENT))
        if hot:
            kx = origin.x + size.x * frac
            dl.add_circle_filled(ImVec2(kx, y - bar_h / 2), 7.0, u32(0xFFFFFF))
            dl.add_circle_filled(ImVec2(kx, y - bar_h / 2), 5.0, u32(ui.ACCENT))

        def mmss(t: float) -> str:
            t = int(max(t, 0))
            return f"{t // 60:02d}:{t % 60:02d}"

        if hot and dur > 0 and not imgui.is_item_active():
            imgui.set_tooltip(mmss(mouse_frac * dur))   # Seek target on click

        # Pause and playback time
        pos = frac * dur if self._seek_frac is not None else st.video_pos
        icon = ui.ICON_PLAY if st.paused else ui.ICON_PAUSE
        text = f"{icon}   {mmss(pos)} / {mmss(dur)}"
        ts = imgui.calc_text_size(text)
        bw, bh = ts.x + 20, ts.y + 10
        p0 = ImVec2(origin.x + 10, y - SEEK_HIT_H - 6 - bh)
        dl.add_rect_filled(p0, ImVec2(p0.x + bw, p0.y + bh), u32(0x111214, 0.82), bh / 2)
        imgui.set_cursor_screen_pos(p0)
        imgui.push_style_var(imgui.StyleVar_.frame_rounding, bh / 2)
        if ui.ghost_button(f"{text}##playpause", size=ImVec2(bw, bh),
                           tooltip="Play / pause (Space)"):
            self.sources.toggle_pause()
        imgui.pop_style_var()
        self._playback_rect = (p0, ImVec2(p0.x + bw, p0.y + bh))
        self._seekbar_rect = (ImVec2(origin.x, y - SEEK_HIT_H), ImVec2(origin.x + size.x, y))

    def _draw_record(self, dl: imgui.ImDrawList, origin: ImVec2, size: ImVec2, bottom: float,
                     st: RecorderStatus) -> None:
        """Draw the recording toggle and elapsed time in the lower right."""
        label = f"Stop   {fmt_duration(st.elapsed)}" if st.recording else "Record"
        ts = imgui.calc_text_size(label)
        pad, icon_w = 12.0, 17.0
        # Do not shrink the button under a stationary pointer after Stop.
        content_w = ts.x + icon_w
        bw, bh = max(content_w + pad * 2, self._record_hover_width), ts.y + 10
        pad = (bw - content_w) / 2
        p0 = ImVec2(origin.x + size.x - 10 - bw, bottom - bh)
        p1 = ImVec2(p0.x + bw, p0.y + bh)
        imgui.set_cursor_screen_pos(p0)
        clicked = imgui.invisible_button("##record", ImVec2(bw, bh))
        hovered = imgui.is_item_hovered()
        self._record_hover_width = bw if hovered else 0.0
        if st.recording:
            bg = u32(ui.DANGER, 0.95 if hovered else 0.8)
        else:
            bg = u32(0x2A2C30 if hovered else 0x111214, 0.85)
        dl.add_rect_filled(p0, p1, bg, bh / 2)
        cx, cy = p0.x + pad + 5, p0.y + bh / 2
        if st.recording:
            dl.add_rect_filled(ImVec2(cx - 4.5, cy - 4.5), ImVec2(cx + 4.5, cy + 4.5), u32(0xFFFFFF), 1.5)
        else:
            dl.add_circle_filled(ImVec2(cx, cy), 5.5, u32(ui.DANGER))
        dl.add_text(ImVec2(p0.x + pad + icon_w, p0.y + 5), u32(0xFFFFFF if st.recording else ui.TEXT), label)
        if hovered:
            imgui.set_mouse_cursor(imgui.MouseCursor_.hand)
            _record_tooltip(st, ImVec2(origin.x + size.x, p0.y - 4))
        if clicked:
            self.sources.toggle_recording()
        self._record_rect = (p0, p1)

    @staticmethod
    def _draw_detections(dl: imgui.ImDrawList, to_screen, detections: Sequence[Detection]) -> None:
        """Draw boxes with confidence labels and the center points used for zone counts."""
        col = ui.SUCCESS
        for d in detections:
            a, b = to_screen((d.x1, d.y1)), to_screen((d.x2, d.y2))
            dl.add_rect(a, b, u32(0x000000, 0.6), 0.0, 3.5)
            dl.add_rect(a, b, u32(col), 0.0, 2.0)
            c = to_screen(d.center)
            dl.add_circle_filled(c, 3.5, u32(col))
            text = f"{d.label} {d.conf:.2f}"
            ts = imgui.calc_text_size(text)
            p0 = ImVec2(a.x, a.y - ts.y - 4)
            dl.add_rect_filled(p0, ImVec2(a.x + ts.x + 8, a.y), u32(col, 0.85), 2.0)
            dl.add_text(ImVec2(p0.x + 4, p0.y + 2), u32(0x0B0B0B), text)

    # Source selector

    def _camera_switcher(self, top_left: ImVec2, avail: ImVec2, status: CameraStatus) -> None:
        """Cycle through physical cameras and files with arrows or open the centered source menu."""
        src = self.sources
        items = src.list_sources()
        cur = src.current_index()
        current = items[cur] if 0 <= cur < len(items) else None
        label = current.title if current else (f"Camera {src.camera_id()}" if src.camera_id() >= 0 else "No camera")
        icon = ui.ICON_FILM if current is not None and current.kind == "video" else ""
        if icon:
            label = f"{icon}  {label}"

        # Size the label to the source name between the Camera 00 minimum and 260 px.
        label_w = min(max(imgui.calc_text_size(label).x, imgui.calc_text_size("Camera 00").x) + 4, 260.0)
        label = ui.fit(label, label_w)
        caret_w = 14.0
        btn = SWITCHER_H - 6
        dot_w = 14.0
        pad = 3.0
        w = pad + btn + 8 + dot_w + label_w + caret_w + 8 + btn + pad
        x0 = top_left.x + (avail.x - w) / 2
        y0 = top_left.y + SWITCHER_TOP
        p0, p1 = ImVec2(x0, y0), ImVec2(x0 + w, y0 + SWITCHER_H)
        self._switcher_rect = (p0, p1)

        dl = imgui.get_window_draw_list()
        dl.add_rect_filled(p0, p1, u32(0x111214, 0.82), SWITCHER_H / 2)
        dl.add_rect(p0, p1, u32(0xFFFFFF, 0.08), SWITCHER_H / 2)

        # Click the label to open the source list.
        lx = x0 + pad + btn + 8
        imgui.set_cursor_screen_pos(ImVec2(lx, y0 + 3))
        if imgui.invisible_button("##sources_btn", ImVec2(dot_w + label_w + caret_w, btn)):
            src.refresh_cameras()
            imgui.open_popup("##sources")
        hot = imgui.is_item_hovered()
        if hot:
            dl.add_rect_filled(ImVec2(lx - 4, y0 + 3), ImVec2(lx + dot_w + label_w + caret_w + 2, y0 + 3 + btn),
                               u32(0xFFFFFF, 0.06), btn / 2)

        dl.add_circle_filled(ImVec2(lx + 4, y0 + SWITCHER_H / 2), 4, u32(self._dot_color(current, status)))
        th = imgui.get_text_line_height()
        tw = imgui.calc_text_size(label).x
        ty = y0 + (SWITCHER_H - th) / 2
        dl.add_text(ImVec2(lx + dot_w + (label_w - tw) / 2, ty), u32(ui.TEXT), label)
        ui.push_font(False, ui.FONT_SIZE * 0.75)
        cw = imgui.calc_text_size(ui.ICON_CARET).x
        dl.add_text(ImVec2(lx + dot_w + label_w + (caret_w - cw) / 2, y0 + (SWITCHER_H - imgui.get_text_line_height()) / 2),
                    u32(ui.TEXT if hot else ui.LABEL), ui.ICON_CARET)
        imgui.pop_font()

        imgui.push_style_var(imgui.StyleVar_.frame_rounding, btn / 2)
        imgui.push_style_var(imgui.StyleVar_.frame_padding, ImVec2(0, 0))
        imgui.set_cursor_screen_pos(ImVec2(x0 + pad, y0 + 3))
        if ui.ghost_button(f"{ui.ICON_PREV}##src_prev", enabled=cur != 0 and bool(items), size=ImVec2(btn, btn),
                           tooltip="Previous source"):
            src.select_source(max(cur - 1, 0))
        imgui.set_cursor_screen_pos(ImVec2(x0 + w - pad - btn, y0 + 3))
        if ui.ghost_button(f"{ui.ICON_NEXT}##src_next", enabled=cur < len(items) - 1, size=ImVec2(btn, btn),
                           tooltip="Next source"):
            src.select_source(cur + 1 if cur >= 0 else 0)
        imgui.pop_style_var(2)

        # Center the wider popup below the selector.
        imgui.set_next_window_pos(ImVec2(x0 + w / 2, y0 + SWITCHER_H + 4), 0, ImVec2(0.5, 0.0))
        self._sources_popup(items, cur)

    @staticmethod
    def _dot_color(current, status: CameraStatus) -> int:
        """Indicate active, reconnecting or failed capture."""
        if current is None:
            return ui.TEXT_FAINT
        if current.kind == "video":
            if status.video_path != current.path:
                return ui.TEXT_FAINT
            if status.error:
                return ui.DANGER
            return ui.WARNING if status.paused else ui.SUCCESS
        if status.video_path or status.camera_id != current.camera_id:
            return ui.TEXT_FAINT
        if status.opened:
            return ui.WARNING if status.exposure_mismatch else ui.SUCCESS
        return ui.DANGER

    def _sources_popup(self, items, cur: int) -> None:
        src = self.sources
        imgui.push_style_var(imgui.StyleVar_.window_padding, ImVec2(6, 6))
        imgui.push_style_var(imgui.StyleVar_.item_spacing, ImVec2(0, 2))
        imgui.push_style_color(imgui.Col_.popup_bg, ui.hex4(0x1B1B1B))
        imgui.push_style_color(imgui.Col_.border, ui.hex4(0x333333))
        opened = imgui.begin_popup("##sources")
        imgui.pop_style_color(2)
        if opened:
            row_h = 26.0
            width = 300.0
            dl = imgui.get_window_draw_list()
            th = imgui.get_text_line_height()
            remove = None
            last_kind = None
            for i, s in enumerate(items):
                if last_kind == "camera" and s.kind == "video":
                    imgui.separator()
                last_kind = s.kind
                imgui.push_id(i)
                p = imgui.get_cursor_screen_pos()
                imgui.set_next_item_allow_overlap()
                if imgui.selectable("##src", i == cur, 0, ImVec2(width, row_h))[0]:
                    src.select_source(i)
                ty = p.y + (row_h - th) / 2
                if i == cur:
                    dl.add_circle_filled(ImVec2(p.x + 10, p.y + row_h / 2), 3.5, u32(ui.ACCENT))
                icon = ui.ICON_FILM if s.kind == "video" else ui.ICON_VIDEO
                dl.add_text(ImVec2(p.x + 22, ty), u32(ui.LABEL), icon)
                title_w = width - 44 - (28 if s.kind == "video" else 0)
                title = ui.fit(s.title, title_w * (0.55 if s.kind == "camera" and s.name else 1.0))
                dl.add_text(ImVec2(p.x + 44, ty), u32(ui.TEXT), title)
                if s.kind == "camera" and s.name:
                    tx = p.x + 44 + imgui.calc_text_size(title).x + 8
                    dl.add_text(ImVec2(tx, ty), u32(ui.TEXT_FAINT), ui.fit(s.name, p.x + width - tx - 6))
                if s.kind == "video":
                    imgui.same_line()
                    imgui.set_cursor_screen_pos(ImVec2(p.x + width - 26, p.y + 2))
                    imgui.push_style_var(imgui.StyleVar_.frame_padding, ImVec2(0, 0))
                    if ui.ghost_button(f"{ui.ICON_REMOVE}##rm", size=ImVec2(22, row_h - 4),
                                       tooltip="Remove from the list (the file stays on disk)"):
                        remove = s.path
                    imgui.pop_style_var()
                    # Show full paths when hovering over a row outside the remove button.
                    if imgui.is_mouse_hovering_rect(p, ImVec2(p.x + width - 28, p.y + row_h)):
                        imgui.set_tooltip(s.path)
                imgui.pop_id()
            if not items:
                imgui.text_colored(ui.hex4(ui.TEXT_FAINT), "  No cameras found")
            imgui.separator()
            p = imgui.get_cursor_screen_pos()
            if imgui.selectable("##add_video", False, 0, ImVec2(width, row_h))[0]:
                src.add_videos()
            dl.add_text(ImVec2(p.x + 22, p.y + (row_h - th) / 2), u32(ui.TEXT), f"{ui.ICON_ADD}   Add video…")
            if remove is not None:
                src.remove_video(remove)
            imgui.end_popup()
        imgui.pop_style_var(2)

    # Mouse

    def _mouse_frame(self, origin: ImVec2, k: float, w: int, h: int) -> Optional[tuple[float, float]]:
        """Return full-frame pointer coordinates or None outside the frame or over controls."""
        mp = imgui.get_mouse_pos()
        fx, fy = (mp.x - origin.x) / k, (mp.y - origin.y) / k
        over_switcher = any(r is not None and r[0].x <= mp.x <= r[1].x and r[0].y <= mp.y <= r[1].y
                            for r in (self._switcher_rect, self._playback_rect, self._seekbar_rect,
                                      self._record_rect))
        # Consume clicks that dismiss the source list before the editor handles them.
        popup_open = imgui.is_popup_open("", imgui.PopupFlags_.any_popup_id)
        swallow = self._popup_was_open and imgui.is_mouse_clicked(imgui.MouseButton_.left)
        self._popup_was_open = popup_open
        inside = (0 <= fx < w and 0 <= fy < h and not over_switcher and not popup_open and not swallow and
                  imgui.is_window_hovered(imgui.HoveredFlags_.root_and_child_windows))
        return (fx, fy) if inside else None
