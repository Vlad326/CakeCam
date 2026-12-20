# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Select an OBS camera by zone priority. Count box centers, then average counts over each full
entry window to smooth missed detections. The first zone above its threshold wins. Respect the
current shot's minimum hold. Return to main only after the active zone's exit delay when
enabled.
"""

from __future__ import annotations

import collections
from dataclasses import dataclass, field
from typing import Optional, Sequence

from .detector import Detection
from .zones import MIN_POINTS, TriggerZone, point_in_polygon

MIN_WINDOW_S = 0.2    # Shorter windows are too noisy.
MAIN = -1             # Main camera sentinel


def scene_name(camera_id: int) -> str:
    return f"AICam_{camera_id}"


def zone_counts(zones: Sequence[TriggerZone], detections: Sequence[Detection]) -> list[int]:
    centers = [d.center for d in detections]
    return [sum(point_in_polygon(c, z.points) for c in centers) if len(z.points) >= MIN_POINTS else 0
            for z in zones]


def window(zone: TriggerZone) -> float:
    return max(zone.enter_time, MIN_WINDOW_S)


@dataclass
class DirectorState:
    live: int = MAIN                 # On-air zone or MAIN
    camera: int = 0                  # On-air camera ID
    needed: int = MAIN               # Current target zone
    live_for: float = 0.0            # Seconds on air
    averages: list[float] = field(default_factory=list)   # Per-zone mean counts


class Director:
    """Track zone objects so reordering preserves history and the current shot."""

    def __init__(self) -> None:
        # Timestamp and counts keyed by zone identity for each detection batch
        self._history: collections.deque = collections.deque()
        self._live_zone: Optional[TriggerZone] = None     # None selects main.
        self._live_idx = MAIN
        self._live_since = 0.0
        self._idle_since = 0.0     # Start of the interval with no qualifying zones
        self._was_idle = True
        self.state = DirectorState()

    def add_frame(self, t: float, zones: Sequence[TriggerZone], counts: Sequence[int]) -> None:
        """Add per-zone counts for a processed frame."""
        self._history.append((t, {id(z): c for z, c in zip(zones, counts)}))

    def averages(self, t: float, zones: Sequence[TriggerZone]) -> tuple[list[float], list[bool]]:
        """Return each mean and whether history covers its entire window."""
        longest = max((window(z) for z in zones), default=MIN_WINDOW_S)
        # Retain one older sample to prove coverage of the longest window.
        h = self._history
        while len(h) >= 2 and h[1][0] <= t - longest:
            h.popleft()
        avgs, full = [], []
        for z in zones:
            since = t - window(z)
            key = id(z)
            n = s = 0
            for ft, counts in reversed(h):
                if ft < since:
                    break
                n += 1
                s += counts.get(key, 0)
            avgs.append(s / n if n else 0.0)
            full.append(bool(h) and h[0][0] <= since and n > 0)
        return avgs, full

    def _find_live(self, zones: Sequence[TriggerZone]) -> int:
        """Find the active zone by identity or by value after undo. Fall back to main if deleted."""
        if self._live_zone is None:
            return MAIN
        idx = next((k for k, z in enumerate(zones) if z is self._live_zone), None)
        if idx is None:
            idx = next((k for k, z in enumerate(zones) if z == self._live_zone), MAIN)
            self._live_zone = zones[idx] if idx != MAIN else None
        return idx

    def update(self, t: float, zones: Sequence[TriggerZone], main_camera_id: int,
               main_min_hold: float = 0.0, main_return: bool = True) -> DirectorState:
        avg, full = self.averages(t, zones)
        # List order determines priority.
        needed = next((i for i, a in enumerate(avg) if full[i] and a > zones[i].robots), MAIN)
        idle = needed == MAIN
        if idle and not self._was_idle:
            self._idle_since = t
        self._was_idle = idle
        live = self._find_live(zones)
        if live == MAIN and self._live_zone is None and self._live_idx != MAIN:   # Active zone removed
            self._live_idx, self._live_since = MAIN, t
        if needed != live:
            hold = zones[live].min_hold if live != MAIN else main_min_hold
            # Entry is already averaged. Only returning to main requires the exit delay.
            wait = zones[live].exit_time if idle and live != MAIN else 0.0
            # Stay on the current zone when returning to main is disabled.
            allow = main_return or needed != MAIN
            if allow and t - self._live_since >= hold and (not idle or t - self._idle_since >= wait):
                live, self._live_since = needed, t
        self._live_idx = live
        self._live_zone = zones[live] if live != MAIN else None

        camera = zones[live].camera_id if live != MAIN else main_camera_id
        self.state = DirectorState(live, camera, needed, t - self._live_since, avg)
        return self.state
