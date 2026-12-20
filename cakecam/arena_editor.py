# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Edit the arena in full-frame coordinates via video_view. Drag the polygon or vertices, drag an
edge to add a vertex, or right-click to remove one. Enter or the first point closes a draft.
Backspace removes a draft point, Esc cancels, Delete clears, and Ctrl+Z/Y undo or redo.
"""

from __future__ import annotations

from typing import Callable, Optional

from imgui_bundle import imgui

from . import ui
from .arena import DEFAULT_LINE_COLOR, DEFAULT_LINE_THICKNESS, Arena
from .ui import ImVec2, u32
from .zones import MIN_POINTS, self_intersecting

VERTEX_PICK_PX = 9     # Vertex hit radius in screen pixels
EDGE_PICK_PX = 6       # Edge insertion tolerance
CLOSE_PICK_PX = 10     # Draft closing radius
DRAG_THRESHOLD_PX = 3  # Minimum movement to start dragging
HANDLE_R = 4.5
HANDLE_R_HOT = 6.5

ToScreen = Callable[[tuple[float, float]], ImVec2]


class ArenaEditor:
    def __init__(self, arena: Arena) -> None:
        self.a = arena
        self.enabled = False   # Transient edit mode
        # Gesture state tracks a vertex or the last drag position and movement flag.
        self._gesture: Optional[tuple] = None
        # Hit target under the pointer, including draft closure and projected edge points.
        self._hover: tuple = ("none",)
        self._last_m: tuple[float, float] = (0.0, 0.0)

    # Keyboard

    def handle_keys(self) -> None:
        io = imgui.get_io()
        if not self.enabled or io.want_text_input:
            return
        K = imgui.Key
        a = self.a
        if io.key_ctrl and imgui.is_key_pressed(K.z):
            a.redo() if io.key_shift else a.undo()
        elif io.key_ctrl and imgui.is_key_pressed(K.y):
            a.redo()
        elif a.drawing:
            if imgui.is_key_pressed(K.enter, False) or imgui.is_key_pressed(K.keypad_enter, False):
                a.finish_draw()
            elif imgui.is_key_pressed(K.backspace):
                a.draft_pop()
            elif imgui.is_key_pressed(K.escape, False):
                a.cancel_draw()
        elif imgui.is_key_pressed(K.delete, False):
            a.delete()

    # Mouse

    def _find_hover(self, m: tuple[float, float], k: float) -> tuple:
        a = self.a
        if a.drawing:
            d = a.draft
            if len(d) >= MIN_POINTS:
                dx, dy = d[0][0] - m[0], d[0][1] - m[1]
                if dx * dx + dy * dy <= (CLOSE_PICK_PX / k) ** 2:
                    return ("close",)
            return ("draw",)
        v = a.vertex_at(m, VERTEX_PICK_PX / k)
        if v >= 0:
            return ("vertex", v)
        e, q = a.edge_at(m, EDGE_PICK_PX / k)
        if e >= 0:
            return ("edge", e, q)
        return ("arena",) if a.contains(m) else ("empty",)

    def update(self, m: Optional[tuple[float, float]], clamp: Callable[[tuple[float, float]], tuple[int, int]],
               k: float) -> None:
        """Use frame coordinates, None outside the frame, and clamp for bounded gestures."""
        a = self.a
        if not self.enabled:
            if a.drawing:
                a.cancel_draw()
            self._gesture = None
            self._hover = ("none",)
            return

        g = self._gesture
        if g is not None:
            if imgui.is_mouse_down(imgui.MouseButton_.left):
                # Keep tracking drags outside the frame.
                self._drag(g, clamp(m if m is not None else self._last_m), clamp, k)
            else:
                self._gesture = None
                a.end_change()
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
                a.finish_draw()
            elif h[0] == "draw":
                a.draft_add(mi)
            elif h[0] == "vertex":
                a.begin_change()
                self._gesture = ("vertex", h[1])
            elif h[0] == "edge":
                a.begin_change()
                self._gesture = ("vertex", a.insert_vertex(h[1], h[2]))
            elif h[0] == "arena":
                a.begin_change()
                self._gesture = ("move", mi, False)

        if imgui.is_mouse_clicked(imgui.MouseButton_.right) and self._gesture is None:
            if a.drawing:
                a.cancel_draw()
            elif h[0] == "vertex":
                a.remove_vertex(h[1])

        # Preview the click action with the cursor.
        kind = (self._gesture or h)[0]
        if kind in ("vertex", "edge"):
            imgui.set_mouse_cursor(imgui.MouseCursor_.hand)
        elif kind == "move" or kind == "arena":
            imgui.set_mouse_cursor(imgui.MouseCursor_.resize_all)
        elif kind in ("draw", "close"):
            imgui.set_mouse_cursor(imgui.MouseCursor_.none)

    def _drag(self, g: tuple, cur: tuple[int, int], clamp, k: float) -> None:
        a = self.a
        if g[0] == "vertex":
            a.move_vertex(g[1], cur)
            return
        last, started = g[1], g[2]
        if not started:
            dx, dy = cur[0] - last[0], cur[1] - last[1]
            started = dx * dx + dy * dy >= (DRAG_THRESHOLD_PX / k) ** 2
        if started:
            # Keep all vertices reachable after moving the arena.
            pts = a.points
            w_max, h_max = clamp((1e9, 1e9))
            dx = min(max(cur[0] - last[0], -min(x for x, _ in pts)), w_max - max(x for x, _ in pts))
            dy = min(max(cur[1] - last[1], -min(y for _, y in pts)), h_max - max(y for _, y in pts))
            a.move(dx, dy)
            last = cur
        self._gesture = ("move", last, started)

    # Rendering

    def draw(self, dl: imgui.ImDrawList, to_screen: ToScreen, m: Optional[tuple[float, float]],
             color: int = DEFAULT_LINE_COLOR, thickness: float = DEFAULT_LINE_THICKNESS) -> None:
        a = self.a
        # Draw only the draft while replacing an outline.
        if a.has_shape and not a.drawing:
            pts = [to_screen(p) for p in a.points]
            outline = ui.DANGER if self_intersecting(a.points) else color
            dl.add_polyline(pts, u32(outline, 1.0 if self.enabled else 0.8), thickness,
                            imgui.ImDrawFlags_.closed)

        if not self.enabled:
            return
        if a.drawing:
            self._draw_draft(dl, to_screen, m, color, thickness)
        elif a.has_shape:
            self._draw_handles(dl, to_screen, color)

    def _draw_handles(self, dl: imgui.ImDrawList, to_screen: ToScreen, color: int) -> None:
        h, g = self._hover, self._gesture
        hot = g[1] if g is not None and g[0] == "vertex" else (h[1] if h[0] == "vertex" else -1)
        for c, p in enumerate(self.a.points):
            s = to_screen(p)
            r = HANDLE_R_HOT if c == hot else HANDLE_R
            dl.add_circle_filled(s, r + 1.5, u32(0xFFFFFF))
            dl.add_circle_filled(s, r, u32(color))
        # Preview a new vertex on the hovered edge.
        if g is None and h[0] == "edge":
            s = to_screen(h[2])
            dl.add_circle_filled(s, HANDLE_R, u32(0xFFFFFF, 0.55))
            dl.add_circle(s, HANDLE_R + 1.5, u32(color), 0, 1.5)

    def _draw_draft(self, dl: imgui.ImDrawList, to_screen: ToScreen, m: Optional[tuple[float, float]],
                    color: int, thickness: float) -> None:
        a = self.a
        pts = [to_screen(p) for p in a.draft]
        closing = self._hover[0] == "close"
        if len(pts) >= 2:
            dl.add_polyline(pts, u32(color), thickness, 0)
        if m is not None:
            ms = to_screen(m)
            if pts:
                dl.add_line(pts[-1], pts[0] if closing else ms, u32(color, 0.7),
                            max(1.0, thickness * 0.6))
                if len(pts) >= 2 and not closing:
                    dl.add_line(ms, pts[0], u32(color, 0.25), 1.0)
            if not closing:  # Crosshair cursor
                dl.add_line(ImVec2(ms.x - 8, ms.y), ImVec2(ms.x + 8, ms.y), u32(0xFFFFFF, 0.9), 1.0)
                dl.add_line(ImVec2(ms.x, ms.y - 8), ImVec2(ms.x, ms.y + 8), u32(0xFFFFFF, 0.9), 1.0)
        for c, p in enumerate(pts):
            r = HANDLE_R_HOT if (c == 0 and closing) else HANDLE_R
            dl.add_circle_filled(p, r + 1.5, u32(0xFFFFFF))
            dl.add_circle_filled(p, r, u32(color))

    def banner(self, color: int = DEFAULT_LINE_COLOR) -> Optional[tuple[str, int]]:
        """Return the editing hint and dot color, or None."""
        a = self.a
        if not self.enabled:
            return None
        if not a.drawing:
            if not a.has_shape:
                return "Press Draw to start the arena   ·   Ctrl+Z - undo", color
            return ("Drag points or edges   ·   right-click a point - remove   ·   "
                    "Draw/Redraw - new shape   ·   Ctrl+Z - undo", color)
        what = "Redraw arena" if a.points else "New arena"
        n = len(a.draft)
        tail = "Enter - finish" if n >= MIN_POINTS else f"{n}/{MIN_POINTS} points"
        return f"{what}: {tail}, Esc - cancel", color
