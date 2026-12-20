# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Edit trigger polygons on the video with mouse gestures and keyboard shortcuts."""

from __future__ import annotations

from typing import Callable, Optional, Sequence

from imgui_bundle import imgui

from . import ui
from .ui import ImVec2, u32
from .zones import (MIN_POINTS, TriggerZoneManager, point_in_polygon, polygon_centroid, self_intersecting,
                    triangulate, zone_rgb)

VERTEX_PICK_PX = 9     # Vertex hit radius in screen pixels
EDGE_PICK_PX = 6       # Edge insertion tolerance
CLOSE_PICK_PX = 10     # Draft closing radius
DRAG_THRESHOLD_PX = 3  # Minimum movement for dragging
HANDLE_R = 4.5
HANDLE_R_HOT = 6.5
_AA_FILL = 1 << 2      # ImDrawListFlags_AntiAliasedFill

ToScreen = Callable[[tuple[float, float]], ImVec2]


class ZoneEditor:
    def __init__(self, zones: TriggerZoneManager) -> None:
        self.z = zones
        self.enabled = False   # Transient editing mode
        # Track a zone and vertex or the last drag position and movement flag.
        self._gesture: Optional[tuple] = None
        # Track the hovered zone, vertex, edge or drawing action.
        self._hover: tuple = ("none",)
        self._last_m: tuple[float, float] = (0.0, 0.0)

    # Keyboard

    def handle_keys(self) -> None:
        io = imgui.get_io()
        if not self.enabled or io.want_text_input:
            return
        K = imgui.Key
        z = self.z
        if io.key_ctrl and imgui.is_key_pressed(K.z):
            z.redo() if io.key_shift else z.undo()
        elif io.key_ctrl and imgui.is_key_pressed(K.y):
            z.redo()
        elif imgui.is_key_pressed(K.n, False) and not io.key_ctrl:
            z.start_draw()
        elif z.drawing:
            if imgui.is_key_pressed(K.enter, False) or imgui.is_key_pressed(K.keypad_enter, False):
                z.finish_draw()
            elif imgui.is_key_pressed(K.backspace):
                z.draft_pop()
            elif imgui.is_key_pressed(K.escape, False):
                z.cancel_draw()
        elif imgui.is_key_pressed(K.escape, False):
            z.select(-1)
        elif imgui.is_key_pressed(K.delete, False):
            z.delete(z.selected)

    # Mouse

    def _find_hover(self, m: tuple[float, float], k: float) -> tuple:
        z = self.z
        if z.drawing:
            d = z.draft
            if len(d) >= MIN_POINTS:
                dx, dy = d[0][0] - m[0], d[0][1] - m[1]
                if dx * dx + dy * dy <= (CLOSE_PICK_PX / k) ** 2:
                    return ("close",)
            return ("draw",)
        sel = z.selected
        v = z.vertex_at(sel, m, VERTEX_PICK_PX / k)
        if v >= 0:
            return ("vertex", sel, v)
        e, q = z.edge_at(sel, m, EDGE_PICK_PX / k)
        if e >= 0:
            return ("edge", sel, e, q)
        zi = z.zone_at(m)
        return ("zone", zi) if zi >= 0 else ("empty",)

    def update(self, m: Optional[tuple[float, float]], clamp: Callable[[tuple[float, float]], tuple[int, int]],
               k: float) -> None:
        """Accept frame coordinates or None outside the preview. Clamp drag positions to the
        frame.
        """
        z = self.z
        if not self.enabled:
            if z.drawing:
                z.cancel_draw()
            self._gesture = None
            self._hover = ("none",)
            return

        g = self._gesture
        if g is not None:
            if imgui.is_mouse_down(imgui.MouseButton_.left):
                # Continue dragging at the boundary outside the frame.
                self._drag(g, clamp(m if m is not None else self._last_m), clamp, k)
            else:
                self._gesture = None
                z.end_change()
        if m is not None:
            self._last_m = m
        if m is None:
            if self._gesture is None:
                self._hover = ("none",)
            return

        if self._gesture is None:
            self._hover = self._find_hover(m, k)
        h = self._hover

        if imgui.is_mouse_clicked(imgui.MouseButton_.left) and self._gesture is None:
            mi = clamp(m)
            if h[0] == "close":
                z.finish_draw()
            elif h[0] == "draw":
                z.draft_add(mi)
            elif h[0] == "vertex":
                z.begin_change()
                self._gesture = ("vertex", h[1], h[2])
            elif h[0] == "edge":
                z.begin_change()
                self._gesture = ("vertex", h[1], z.insert_vertex(h[1], h[2], h[3]))
            elif h[0] == "zone":
                z.select(h[1])
                z.begin_change()
                self._gesture = ("move", h[1], mi, False)
            else:
                z.select(-1)

        if imgui.is_mouse_clicked(imgui.MouseButton_.right) and self._gesture is None:
            if z.drawing:
                z.cancel_draw()
            elif h[0] == "vertex":
                z.remove_vertex(h[1], h[2])

        # Preview the click action with the cursor.
        kind = (self._gesture or h)[0]
        if kind in ("vertex", "edge"):
            imgui.set_mouse_cursor(imgui.MouseCursor_.hand)
        elif kind == "move" or (kind == "zone" and h[1] == z.selected):
            imgui.set_mouse_cursor(imgui.MouseCursor_.resize_all)
        elif kind in ("draw", "close"):
            imgui.set_mouse_cursor(imgui.MouseCursor_.none)

    def _drag(self, g: tuple, cur: tuple[int, int], clamp, k: float) -> None:
        z = self.z
        if g[0] == "vertex":
            z.move_vertex(g[1], g[2], cur)
            return
        last, started = g[2], g[3]
        if not started:
            dx, dy = cur[0] - last[0], cur[1] - last[1]
            started = dx * dx + dy * dy >= (DRAG_THRESHOLD_PX / k) ** 2
        if started:
            # Keep all vertices reachable after moving a zone.
            pts = z.zones[g[1]].points
            w_max, h_max = clamp((1e9, 1e9))
            dx = min(max(cur[0] - last[0], -min(x for x, _ in pts)), w_max - max(x for x, _ in pts))
            dy = min(max(cur[1] - last[1], -min(y for _, y in pts)), h_max - max(y for _, y in pts))
            z.move_zone(g[1], dx, dy)
            last = cur
        self._gesture = ("move", g[1], last, started)

    # Rendering

    def draw(self, dl: imgui.ImDrawList, to_screen: ToScreen, m: Optional[tuple[float, float]],
             counts: Sequence[float] = (), active: int = -1) -> None:
        """Draw the mean robot counts over each entry window and highlight the on-air zone."""
        z = self.z
        for i, zone in enumerate(z.zones):
            if len(zone.points) < MIN_POINTS or (z.drawing and z.redraw_target == i):
                continue
            rgb = zone_rgb(i)
            pts = [to_screen(p) for p in zone.points]
            sel = i == z.selected
            on = i == active
            tris = _fill(dl, pts, zone.points, u32(rgb, 0.42 if on else 0.24 if sel else 0.14))
            outline = ui.DANGER if self_intersecting(zone.points) else rgb
            dl.add_polyline(pts, u32(outline, 1.0 if sel or on else 0.8), 3.0 if on else 2.0 if sel else 1.5,
                            imgui.ImDrawFlags_.closed)
            n = counts[i] if i < len(counts) else 0.0
            label = f"Zone {i + 1} · Cam {zone.camera_id}" + (f" · {n:.1f}" if n >= 0.05 else "")
            ui.pill(dl, _label_pos(pts, tris), label, dot=rgb)

        if not self.enabled:
            return
        if z.drawing:
            self._draw_draft(dl, to_screen, m)
        elif z.valid(z.selected) and z.zones[z.selected].points:
            self._draw_handles(dl, to_screen)

    def _draw_handles(self, dl: imgui.ImDrawList, to_screen: ToScreen) -> None:
        z = self.z
        rgb = zone_rgb(z.selected)
        h, g = self._hover, self._gesture
        hot = g[2] if g is not None and g[0] == "vertex" else (h[2] if h[0] == "vertex" else -1)
        for c, p in enumerate(z.zones[z.selected].points):
            s = to_screen(p)
            r = HANDLE_R_HOT if c == hot else HANDLE_R
            dl.add_circle_filled(s, r + 1.5, u32(0xFFFFFF))
            dl.add_circle_filled(s, r, u32(rgb))
        # Preview a new vertex on a hovered edge.
        if g is None and h[0] == "edge":
            s = to_screen(h[3])
            dl.add_circle_filled(s, HANDLE_R, u32(0xFFFFFF, 0.55))
            dl.add_circle(s, HANDLE_R + 1.5, u32(rgb), 0, 1.5)

    def _draw_draft(self, dl: imgui.ImDrawList, to_screen: ToScreen, m: Optional[tuple[float, float]]) -> None:
        z = self.z
        rgb = zone_rgb(z.redraw_target if z.valid(z.redraw_target) else len(z.zones))
        pts = [to_screen(p) for p in z.draft]
        closing = self._hover[0] == "close"
        if len(pts) >= 3:
            _fill(dl, pts, z.draft, u32(rgb, 0.10))
        if len(pts) >= 2:
            dl.add_polyline(pts, u32(rgb), 2.0, 0)
        if m is not None:
            ms = to_screen(m)
            if pts:
                dl.add_line(pts[-1], pts[0] if closing else ms, u32(rgb, 0.7), 1.5)
                if len(pts) >= 2 and not closing:
                    dl.add_line(ms, pts[0], u32(rgb, 0.25), 1.0)
            if not closing:  # Crosshair cursor
                dl.add_line(ImVec2(ms.x - 8, ms.y), ImVec2(ms.x + 8, ms.y), u32(0xFFFFFF, 0.9), 1.0)
                dl.add_line(ImVec2(ms.x, ms.y - 8), ImVec2(ms.x, ms.y + 8), u32(0xFFFFFF, 0.9), 1.0)
        for c, p in enumerate(pts):
            r = HANDLE_R_HOT if (c == 0 and closing) else HANDLE_R
            dl.add_circle_filled(p, r + 1.5, u32(0xFFFFFF))
            dl.add_circle_filled(p, r, u32(rgb))

    def banner(self) -> Optional[tuple[str, int]]:
        """Return the editing hint and dot color, or None."""
        z = self.z
        if not self.enabled:
            return None
        if not z.drawing:
            # Display keyboard shortcuts while editing.
            return ("N - new zone   ·   drag points or edges   ·   "
                    "right-click a point - remove   ·   Ctrl+Z - undo", ui.ACCENT)
        rgb = zone_rgb(z.redraw_target if z.valid(z.redraw_target) else len(z.zones))
        what = f"Redraw zone {z.redraw_target + 1}" if z.valid(z.redraw_target) else "New zone"
        n = len(z.draft)
        tail = "Enter - finish" if n >= MIN_POINTS else f"{n}/{MIN_POINTS} points"
        return f"{what}: {tail}, Esc - cancel", rgb


def _fill(dl: imgui.ImDrawList, screen_pts: list[ImVec2], frame_pts, col: int) -> list:
    """Fill concave polygons using triangles from zones.triangulate."""
    tris = triangulate(frame_pts)
    if not tris:
        return tris
    old = dl.flags
    dl.flags = old & ~_AA_FILL
    for a, b, c in tris:
        dl.add_triangle_filled(screen_pts[a], screen_pts[b], screen_pts[c], col)
    dl.flags = old
    return tris


def _label_pos(pts: list[ImVec2], tris: list) -> ImVec2:
    """Place labels at the area centroid with a fallback for concave shapes whose centroid lies
    outside.
    """
    xy = [(p.x, p.y) for p in pts]
    cx, cy = polygon_centroid(xy)
    if not tris or point_in_polygon((cx, cy), xy):
        return ImVec2(cx, cy)

    def area(t):
        a, b, c = pts[t[0]], pts[t[1]], pts[t[2]]
        return abs((b.x - a.x) * (c.y - a.y) - (c.x - a.x) * (b.y - a.y))

    a, b, c = (pts[k] for k in max(tris, key=area))
    return ImVec2((a.x + b.x + c.x) / 3, (a.y + b.y + c.y) / 3)
