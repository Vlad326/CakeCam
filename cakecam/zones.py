# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Manage trigger polygons, per-zone switching settings, editing history and persistence.
Geometry uses frame pixels at runtime and normalized coordinates on disk.
"""

from __future__ import annotations

import configparser
import copy
from dataclasses import dataclass, field
from typing import Callable, Optional

MIN_POINTS = 3
DEFAULT_CAMERA_ID = 1
DEFAULT_ENTER_TIME = 0.7   # Entry averaging window in seconds
DEFAULT_MIN_HOLD = 1.5     # Minimum shot duration in seconds
DEFAULT_EXIT_TIME = 1.0    # Delay before returning to main in seconds
DEFAULT_ROBOTS = 0.5       # The average count must exceed this threshold.
UNDO_LIMIT = 100

# Share indexed colors and names between the list and preview.
PALETTE: list[tuple[int, str]] = [
    (0xE5534B, "red"),
    (0x4C8DF6, "blue"),
    (0xE3B341, "yellow"),
    (0xC678DD, "purple"),
    (0x3FB6C8, "cyan"),
    (0xF0883E, "orange"),
    (0x57AB5A, "green"),
    (0xDB61A2, "pink"),
    (0x9DA5B4, "grey"),
    (0x8E7CF0, "violet"),
]

SECTION = "TriggerZones"

Point = tuple[float, float]   # Floating-point frame pixels


def zone_rgb(index: int) -> int:
    return PALETTE[index % len(PALETTE)][0]


def zone_color_name(index: int) -> str:
    return PALETTE[index % len(PALETTE)][1]


# Geometry

def format_points(pts: list[Point]) -> str:
    """Round to integer pixels for logging."""
    return ";".join(f"{round(x)},{round(y)}" for x, y in pts)


def parse_points(text: str) -> Optional[list[Point]]:
    try:
        pts = [tuple(float(v) for v in p.split(",")) for p in text.strip().split(";") if p]
    except ValueError:
        return None
    if len(pts) < MIN_POINTS or any(len(p) != 2 for p in pts):
        return None
    return [(p[0], p[1]) for p in pts]


def point_in_polygon(pos: tuple[float, float], pts: list[Point]) -> bool:
    """Count rightward ray crossings, including for concave polygons."""
    x, y = pos
    inside = False
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xc = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < xc:
                inside = not inside
    return inside


def project_on_segment(p: tuple[float, float], a: Point, b: Point) -> tuple[float, tuple[float, float]]:
    """Return squared distance and the closest point on segment ab."""
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    qx, qy = ax + t * dx, ay + t * dy
    return (p[0] - qx) ** 2 + (p[1] - qy) ** 2, (qx, qy)


def _segments_cross(a: Point, b: Point, c: Point, d: Point) -> bool:
    def orient(p, q, r):
        v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return (v > 0) - (v < 0)
    o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    return o1 * o2 < 0 and o3 * o4 < 0


def self_intersecting(pts: list[Point]) -> bool:
    """Detect invalid self-intersecting polygons."""
    n = len(pts)
    if n < 4:
        return False
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:   # Adjacent edges across the closing vertex
                continue
            if _segments_cross(a, b, pts[j], pts[(j + 1) % n]):
                return True
    return False


def polygon_area(pts) -> float:
    """Return signed polygon area in screen coordinates."""
    s = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        s += x1 * y2 - x2 * y1
    return s / 2


def polygon_centroid(pts) -> tuple[float, float]:
    """Compute the area-weighted centroid."""
    a = polygon_area(pts)
    if abs(a) < 1e-9:   # Use the vertex mean for degenerate polygons.
        return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
    cx = cy = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        cross = x1 * y2 - x2 * y1
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    return cx / (6 * a), cy / (6 * a)


def triangulate(pts) -> list[tuple[int, int, int]]:
    """Triangulate concave polygons by ear clipping and return vertex indices."""
    n = len(pts)
    if n < 3 or self_intersecting(list(pts)):
        return []
    idx = list(range(n))
    if polygon_area(pts) < 0:   # Normalize winding.
        idx.reverse()

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    def inside_tri(p, a, b, c):
        return cross(a, b, p) >= 0 and cross(b, c, p) >= 0 and cross(c, a, p) >= 0

    tris: list[tuple[int, int, int]] = []
    guard = 0
    while len(idx) > 3 and guard < n * n:
        guard += 1
        m = len(idx)
        for j in range(m):
            ia, ib, ic = idx[j - 1], idx[j], idx[(j + 1) % m]
            a, b, c = pts[ia], pts[ib], pts[ic]
            turn = cross(a, b, c)
            if turn == 0:            # Remove collinear intermediate vertices.
                del idx[j]
                break
            if turn < 0:             # Concave corners cannot form ears.
                continue
            if any(inside_tri(pts[k], a, b, c) for k in idx if k not in (ia, ib, ic)):
                continue
            tris.append((ia, ib, ic))
            del idx[j]
            break
        else:
            break                     # No ear found in a degenerate polygon
    if len(idx) == 3 and cross(pts[idx[0]], pts[idx[1]], pts[idx[2]]) != 0:
        tris.append((idx[0], idx[1], idx[2]))
    return tris


# Model

@dataclass
class TriggerZone:
    camera_id: int = DEFAULT_CAMERA_ID
    enter_time: float = DEFAULT_ENTER_TIME
    min_hold: float = DEFAULT_MIN_HOLD
    exit_time: float = DEFAULT_EXIT_TIME
    robots: float = DEFAULT_ROBOTS
    points: list[Point] = field(default_factory=list)  # Empty or at least MIN_POINTS vertices


class TriggerZoneManager:
    def __init__(self) -> None:
        self.zones: list[TriggerZone] = []
        self.selected = -1
        # A draft replaces an existing zone when redraw_target is nonnegative.
        self.draft: Optional[list[Point]] = None
        self.redraw_target = -1
        self._undo: list[tuple[list[TriggerZone], int]] = []
        self._redo: list[tuple[list[TriggerZone], int]] = []
        self._pending: Optional[tuple[list[TriggerZone], int]] = None
        # Normalized points start with a virtual frame size of (1, 1).
        self.ref: tuple[float, float] = (1.0, 1.0)
        # Persist zone changes to config.ini.
        self.on_changed: Optional[Callable[[], None]] = None

    # State

    def valid(self, i: int) -> bool:
        return 0 <= i < len(self.zones)

    @property
    def drawing(self) -> bool:
        return self.draft is not None

    def status(self, i: int) -> str:
        if self.drawing and self.redraw_target == i:
            return "redrawing"
        z = self.zones[i]
        if not z.points:
            return "no shape"
        if self_intersecting(z.points):
            return "crossed"
        return ""

    def zone_at(self, pos: tuple[float, float]) -> int:
        """Prefer the selected zone, then the topmost zone under the pointer."""
        if self.valid(self.selected) and point_in_polygon(pos, self.zones[self.selected].points):
            return self.selected
        for i in range(len(self.zones) - 1, -1, -1):
            if self.zones[i].points and point_in_polygon(pos, self.zones[i].points):
                return i
        return -1

    def vertex_at(self, i: int, pos: tuple[float, float], radius: float) -> int:
        if not self.valid(i):
            return -1
        best, found = radius * radius, -1
        for k, (x, y) in enumerate(self.zones[i].points):
            d2 = (x - pos[0]) ** 2 + (y - pos[1]) ** 2
            if d2 <= best:
                best, found = d2, k
        return found

    def edge_at(self, i: int, pos: tuple[float, float], radius: float) -> tuple[int, Optional[Point]]:
        """Return the hit edge index and projected point for zone i."""
        if not self.valid(i):
            return -1, None
        pts = self.zones[i].points
        best, found, at = radius * radius, -1, None
        for k in range(len(pts)):
            d2, q = project_on_segment(pos, pts[k], pts[(k + 1) % len(pts)])
            if d2 <= best:
                best, found, at = d2, k, (int(round(q[0])), int(round(q[1])))
        return found, at

    # ------------------------------------------------------------- undo/redo

    def _snapshot(self) -> tuple[list[TriggerZone], int]:
        return copy.deepcopy(self.zones), self.selected

    def begin_change(self) -> None:
        """Snapshot state at the beginning of a change or gesture."""
        if self._pending is None:
            self._pending = self._snapshot()

    def end_change(self) -> None:
        """Record an undo step and save only if state changed."""
        if self._pending is None:
            return
        before, self._pending = self._pending, None
        if before[0] == self.zones:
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
        self.zones, self.selected = before_stack.pop()
        if not self.valid(self.selected):
            self.selected = len(self.zones) - 1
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

    def select(self, i: int) -> None:
        self.selected = i if self.valid(i) else -1

    def delete(self, i: int) -> None:
        if not self.valid(i):
            return
        self.cancel_draw()
        self.begin_change()
        del self.zones[i]
        # Shift subsequent zone indices after deletion.
        self.selected = min(i, len(self.zones) - 1)
        self.end_change()
        print(f"Trigger Zone {i + 1} deleted")

    def set_fields(self, i: int, **kw) -> None:
        """Treat each camera, threshold or timing edit as one undo step."""
        if not self.valid(i):
            return
        self.begin_change()
        for k, v in kw.items():
            setattr(self.zones[i], k, v)
        self.end_change()

    # Wrap a complete vertex or zone drag in begin_change and end_change.

    def move_vertex(self, i: int, k: int, pos: Point) -> None:
        self.zones[i].points[k] = pos

    def insert_vertex(self, i: int, edge: int, pos: Point) -> int:
        """Insert a vertex on an edge and return its index."""
        self.zones[i].points.insert(edge + 1, pos)
        return edge + 1

    def remove_vertex(self, i: int, k: int) -> bool:
        pts = self.zones[i].points
        if len(pts) <= MIN_POINTS:
            return False
        self.begin_change()
        del pts[k]
        self.end_change()
        return True

    def move_zone(self, i: int, dx: int, dy: int) -> None:
        self.zones[i].points = [(x + dx, y + dy) for x, y in self.zones[i].points]

    def reorder(self, src: int, dst: int) -> None:
        """Move src to dst. List position determines zone number and priority."""
        if not self.valid(src) or not self.valid(dst) or src == dst:
            return
        self.cancel_draw()
        sel = self.zones[self.selected] if self.valid(self.selected) else None
        self.zones.insert(dst, self.zones.pop(src))
        self.selected = next((k for k, z in enumerate(self.zones) if z is sel), -1)

    # Draft

    def start_draw(self, redraw: int = -1) -> None:
        """Start a new zone or redraw an existing outline."""
        self.draft = []
        self.redraw_target = redraw if self.valid(redraw) else -1

    def cancel_draw(self) -> None:
        self.draft = None
        self.redraw_target = -1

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
        pts, target = self.draft, self.redraw_target
        self.cancel_draw()
        self.begin_change()
        if self.valid(target):
            self.zones[target].points = pts
            self.selected = target
        else:
            self.zones.append(TriggerZone(points=pts))
            self.selected = len(self.zones) - 1
        self.end_change()
        print(f"Trigger Zone {self.selected + 1}: {len(pts)} points")
        return True

    # Frame size

    def set_frame_size(self, w: float, h: float) -> None:
        """Rescale points proportionally when source dimensions change."""
        rw, rh = self.ref
        if (w, h) == (rw, rh) or w <= 0 or h <= 0:
            return
        sx, sy = w / rw, h / rh

        def scale(zones: list[TriggerZone]) -> None:
            for z in zones:
                z.points = [(x * sx, y * sy) for x, y in z.points]

        scale(self.zones)
        for snap, _ in self._undo + self._redo + ([self._pending] if self._pending else []):
            scale(snap)
        if self.draft:
            self.draft = [(x * sx, y * sy) for x, y in self.draft]
        self.ref = (float(w), float(h))

    # ------------------------------------------------------------ config.ini

    def save(self, p: configparser.ConfigParser) -> None:
        """Save per-zone settings and normalized coordinates under [TriggerZones]."""
        p.add_section(SECTION)
        p.set(SECTION, "Count", str(len(self.zones)))
        p.set(SECTION, "Coords", "normalized")
        rw, rh = self.ref
        for n, z in enumerate(self.zones, start=1):
            p.set(SECTION, f"Zone{n}CameraId", str(z.camera_id))
            p.set(SECTION, f"Zone{n}Robots", f"{z.robots:g}")
            p.set(SECTION, f"Zone{n}EnterTime", f"{z.enter_time:g}")
            p.set(SECTION, f"Zone{n}ExitTime", f"{z.exit_time:g}")
            p.set(SECTION, f"Zone{n}MinHold", f"{z.min_hold:g}")
            if z.points:
                p.set(SECTION, f"Zone{n}Points",
                      ";".join(f"{x / rw:.5f},{y / rh:.5f}" for x, y in z.points))

    def load(self, p: configparser.ConfigParser, legacy_size: tuple[float, float] = (1.0, 1.0)) -> None:
        """Use the camera resolution for legacy pixel coordinates."""
        self.zones = []
        self._undo.clear()
        self._redo.clear()
        if not p.has_section(SECTION):
            return
        try:
            count = max(0, int(p.get(SECTION, "Count", fallback="0")))
        except ValueError:
            print("Config: TriggerZones Count is not an integer, no zones loaded")
            return

        normalized = p.get(SECTION, "Coords", fallback="") == "normalized"
        self.ref = (1.0, 1.0) if normalized else (float(legacy_size[0]), float(legacy_size[1]))

        def num(key: str, cast, default):
            raw = p.get(SECTION, key, fallback=None)
            if raw is None:
                return default
            try:
                return cast(raw)
            except ValueError:
                print(f"Config: {key} = '{raw}' is invalid, using {default}")
                return default

        for n in range(1, count + 1):
            z = TriggerZone(camera_id=num(f"Zone{n}CameraId", int, DEFAULT_CAMERA_ID),
                            enter_time=max(0.0, num(f"Zone{n}EnterTime", float, DEFAULT_ENTER_TIME)),
                            min_hold=max(0.0, num(f"Zone{n}MinHold", float, DEFAULT_MIN_HOLD)),
                            exit_time=max(0.0, num(f"Zone{n}ExitTime", float, DEFAULT_EXIT_TIME)),
                            robots=max(0.0, num(f"Zone{n}Robots", float, DEFAULT_ROBOTS)))
            raw_pts = p.get(SECTION, f"Zone{n}Points", fallback="")
            if raw_pts:
                pts = parse_points(raw_pts)
                if pts is None:
                    print(f"Config: Zone{n}Points = '{raw_pts}' is invalid, zone left without shape")
                else:
                    z.points = pts
            self.zones.append(z)
        self.selected = 0 if self.zones else -1
        print(f"Loaded {len(self.zones)} trigger zone(s)")
