# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Store a single arena polygon, a draft and undo snapshots independently of ImGui. Keep
floating-point frame pixels in memory and normalized coordinates in config.ini.
"""

from __future__ import annotations

import configparser
import copy
import math
from typing import Callable, Optional

from .zones import MIN_POINTS, Point, parse_points, point_in_polygon, project_on_segment, self_intersecting

SECTION = "Arena"
DEFAULT_LINE_COLOR = 0xFFC94D       # Amber distinguishes the arena from zones.
DEFAULT_LINE_THICKNESS = 2.5
UNDO_LIMIT = 100


class Arena:
    def __init__(self) -> None:
        self.points: list[Point] = []
        # Hide the previous outline while drawing a draft. None means idle.
        self.draft: Optional[list[Point]] = None
        self._undo: list[list[Point]] = []
        self._redo: list[list[Point]] = []
        self._pending: Optional[list[Point]] = None
        # Normalized coordinates start at a virtual frame size of (1, 1).
        self.ref: tuple[float, float] = (1.0, 1.0)
        # Save changes to config.ini.
        self.on_changed: Optional[Callable[[], None]] = None

    # State

    @property
    def drawing(self) -> bool:
        return self.draft is not None

    @property
    def has_shape(self) -> bool:
        return len(self.points) >= MIN_POINTS

    def status(self) -> str:
        if not self.has_shape:
            return "no shape"
        if self_intersecting(self.points):
            return "crossed"
        return ""

    def contains(self, pos: tuple[float, float]) -> bool:
        return self.has_shape and point_in_polygon(pos, self.points)

    def bounds(self) -> Optional[tuple[int, int, int, int]]:
        """Return the bounding box with exclusive upper bounds for NumPy slices, or None."""
        if not self.has_shape:
            return None
        xs = [x for x, _ in self.points]
        ys = [y for _, y in self.points]
        return (math.floor(min(xs)), math.floor(min(ys)),
                math.ceil(max(xs)), math.ceil(max(ys)))

    def vertex_at(self, pos: tuple[float, float], radius: float) -> int:
        best, found = radius * radius, -1
        for k, (x, y) in enumerate(self.points):
            d2 = (x - pos[0]) ** 2 + (y - pos[1]) ** 2
            if d2 <= best:
                best, found = d2, k
        return found

    def edge_at(self, pos: tuple[float, float], radius: float) -> tuple[int, Optional[Point]]:
        """Return the edge index k and the projected point between vertices k and k+1."""
        pts = self.points
        best, found, at = radius * radius, -1, None
        for k in range(len(pts)):
            d2, q = project_on_segment(pos, pts[k], pts[(k + 1) % len(pts)])
            if d2 <= best:
                best, found, at = d2, k, (int(round(q[0])), int(round(q[1])))
        return found, at

    # ------------------------------------------------------------- undo/redo

    def _snapshot(self) -> list[Point]:
        return copy.deepcopy(self.points)

    def begin_change(self) -> None:
        """Snapshot the polygon before a change or gesture."""
        if self._pending is None:
            self._pending = self._snapshot()

    def end_change(self) -> None:
        """Record and save only actual changes."""
        if self._pending is None:
            return
        before, self._pending = self._pending, None
        if before == self.points:
            return
        self._undo.append(before)
        del self._undo[:-UNDO_LIMIT]
        self._redo.clear()
        self._changed()

    def _apply(self, before_stack, after_stack) -> bool:
        if not before_stack:
            return False
        self.cancel_draw()
        after_stack.append(self._snapshot())
        self.points = before_stack.pop()
        self._changed()
        return True

    def undo(self) -> bool:
        return self._apply(self._undo, self._redo)

    def redo(self) -> bool:
        return self._apply(self._redo, self._undo)

    def _changed(self) -> None:
        if self.on_changed:
            self.on_changed()

    # Actions

    def delete(self) -> None:
        if not self.points and not self.drawing:
            return
        self.cancel_draw()
        self.begin_change()
        self.points = []
        self.end_change()
        print("Arena deleted")

    # Wrap the entire drag in begin_change and end_change for a single undo step.

    def move_vertex(self, k: int, pos: Point) -> None:
        if 0 <= k < len(self.points):
            self.points[k] = pos

    def insert_vertex(self, edge: int, pos: Point) -> int:
        """Insert a vertex on the edge and return its index."""
        self.points.insert(edge + 1, pos)
        return edge + 1

    def remove_vertex(self, k: int) -> bool:
        if not 0 <= k < len(self.points) or len(self.points) <= MIN_POINTS:
            return False
        self.begin_change()
        del self.points[k]
        self.end_change()
        return True

    def move(self, dx: int, dy: int) -> None:
        self.points = [(x + dx, y + dy) for x, y in self.points]

    # Draft

    def start_draw(self) -> None:
        """Start a replacement outline. Commit it only on finish_draw."""
        self.draft = []

    def cancel_draw(self) -> None:
        self.draft = None

    def draft_add(self, pos: Point) -> None:
        if self.draft is not None:
            self.draft.append(pos)

    def draft_pop(self) -> None:
        if self.draft:
            self.draft.pop()

    def finish_draw(self) -> bool:
        """Close the draft or keep drawing if fewer than MIN_POINTS exist."""
        if self.draft is None or len(self.draft) < MIN_POINTS:
            return False
        pts = list(self.draft)
        self.cancel_draw()
        self.begin_change()
        self.points = pts
        self.end_change()
        print(f"Arena: {len(pts)} points")
        return True

    # Frame size

    def set_frame_size(self, w: float, h: float) -> None:
        """Rescale vertices proportionally only when the frame dimensions change."""
        rw, rh = self.ref
        if (w, h) == (rw, rh) or w <= 0 or h <= 0:
            return
        sx, sy = w / rw, h / rh

        def scale(pts: list[Point]) -> list[Point]:
            return [(x * sx, y * sy) for x, y in pts]

        self.points = scale(self.points)
        self._undo = [scale(s) for s in self._undo]
        self._redo = [scale(s) for s in self._redo]
        if self._pending is not None:
            self._pending = scale(self._pending)
        if self.draft:
            self.draft = scale(self.draft)
        self.ref = (float(w), float(h))

    # ------------------------------------------------------------ config.ini

    def save(self, p: configparser.ConfigParser) -> None:
        """Store Coords and Points as frame fractions in [Arena]."""
        if not p.has_section(SECTION):   # Settings may already have created [Arena].
            p.add_section(SECTION)
        p.set(SECTION, "Coords", "normalized")
        rw, rh = self.ref
        if self.points:
            p.set(SECTION, "Points",
                  ";".join(f"{x / rw:.5f},{y / rh:.5f}" for x, y in self.points))
        elif p.has_option(SECTION, "Points"):
            p.remove_option(SECTION, "Points")

    def load(self, p: configparser.ConfigParser, legacy_size: tuple[float, float] = (1.0, 1.0)) -> None:
        """Use the configured camera resolution for legacy pixel coordinates."""
        self.points = []
        self.draft = None
        self._pending = None
        self._undo.clear()
        self._redo.clear()
        if not p.has_section(SECTION):
            return
        normalized = p.get(SECTION, "Coords", fallback="") == "normalized"
        self.ref = (1.0, 1.0) if normalized else (float(legacy_size[0]), float(legacy_size[1]))
        raw = p.get(SECTION, "Points", fallback="")
        if raw:
            pts = parse_points(raw)
            if pts is None:
                print(f"Config: Arena Points = '{raw}' is invalid, arena left without shape")
            else:
                self.points = pts
        print(f"Loaded arena: {len(self.points)} points")
