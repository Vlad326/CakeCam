# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Test zone averages, entry thresholds, minimum shot duration and exit delays."""

import pytest

from cakecam.detector import Detection
from cakecam.director import MAIN, Director, scene_name, zone_counts
from cakecam.zones import TriggerZone

FPS = 50
DT = 1.0 / FPS


def zone(cam, x0, enter=0.7, hold=1.5, robots=1.5):
    # Set a two-robot threshold explicitly because the default of 0.5 accepts one robot.
    return TriggerZone(camera_id=cam, robots=robots, enter_time=enter, min_hold=hold,
                       points=[(x0, 0), (x0 + 100, 0), (x0 + 100, 100), (x0, 100)])


A, B = zone(1, 0), zone(2, 200)


def robot(cx, cy=50):
    return Detection(cx - 10, cy - 10, cx + 10, cy + 10, 0.9, "Robot")


class Sim:
    """Feed detections at a constant rate and call update on each frame as App does."""

    def __init__(self, zones, main=0, main_return=True):
        self.d, self.zones, self.main, self.t = Director(), zones, main, 0.0
        self.main_return = main_return

    def run(self, seconds, counts_fn):
        for _ in range(int(round(seconds * FPS))):
            self.t += DT
            self.d.add_frame(self.t, self.zones, counts_fn(self.t))
            if self.main_return:
                st = self.d.update(self.t, self.zones, self.main)
            else:
                st = self.d.update(self.t, self.zones, self.main, main_return=False)
        return st


def test_zone_counts_and_scene_name():
    assert zone_counts([A, B], [robot(50), robot(60), robot(250), robot(150)]) == [2, 1]
    assert zone_counts([TriggerZone(points=[])], [robot(50)]) == [0]
    assert scene_name(2) == "AICam_2"


def test_average_over_enter_time():
    z = [zone(1, 0, enter=0.4)]
    d = Director()
    for i, n in enumerate([2, 1, 2, 2]):          # Flickering detections
        d.add_frame(i * 0.1, z, [n])
    avg, full = d.averages(0.4, z)
    assert avg == [pytest.approx(1.75)] and full == [True]
    avg, full = d.averages(1.0, z)                   # All older samples expired.
    assert avg == [0.0] and full == [False]
    assert Director().averages(5.0, z) == ([0.0], [False])   # No detector results


def test_window_is_at_least_min():
    z = [zone(1, 0, enter=0.0)]
    s = Sim(z)
    assert s.run(0.1, lambda t: [2]).live == MAIN    # Incomplete 0.2 s window
    assert s.run(0.2, lambda t: [2]).live == 0


def test_enter_time_before_switch():
    s = Sim([A, B])
    st = s.run(0.5, lambda t: [2, 0])
    assert st.live == MAIN and st.needed == MAIN and st.camera == 0   # Incomplete 0.7 s window
    st = s.run(0.4, lambda t: [2, 0])
    assert st.live == 0 and st.camera == 1


def test_short_dip_does_not_reset():
    # A 0.1 s dropout leaves the 0.7 s average near 1.7, above 1.5.
    s = Sim([A])
    s.run(1.0, lambda t: [0])
    s.run(0.4, lambda t: [2])
    s.run(0.1, lambda t: [0])
    assert s.run(0.3, lambda t: [2]).live == 0


def test_robots_arriving_switch_after_most_of_enter_time():
    # Starting empty, two robots must occupy over 75% of the window.
    s = Sim([A])
    s.run(1.0, lambda t: [0])
    assert s.run(0.45, lambda t: [2]).live == MAIN
    assert s.run(0.15, lambda t: [2]).live == 0


def test_flicker_does_not_reset_enter_time():
    s = Sim([A])
    # Counts of 2, 1, 2, 2 average 1.75 without resetting the timer.
    st = s.run(1.0, lambda t: [1 if int(round(t / DT)) % 4 == 0 else 2])
    assert st.live == 0


def test_single_robot_never_switches():
    st = Sim([A]).run(3.0, lambda t: [1])
    assert st.live == MAIN and st.needed == MAIN


def test_false_flash_does_not_switch():
    # Three extra detections cannot raise the 0.7 s average to 1.5.
    s = Sim([A])
    st = s.run(0.06, lambda t: [2])
    st = s.run(2.0, lambda t: [1])
    assert st.live == MAIN


def test_min_hold_before_leaving():
    s = Sim([A], main=0)
    s.run(1.0, lambda t: [2])                        # A is on air.
    st = s.run(1.0, lambda t: [0])                   # Robots left before the 1.5 s hold elapsed.
    assert st.live == 0
    st = s.run(0.6, lambda t: [0])
    assert st.live == MAIN and st.camera == 0


def test_two_needed_zones_take_the_first_by_number():
    st = Sim([A, B]).run(1.0, lambda t: [2, 3])      # B has more detections but A has priority.
    assert st.live == 0 and st.camera == 1
    st = Sim([A, B]).run(1.0, lambda t: [1, 3])      # Only B qualifies.
    assert st.live == 1


def test_higher_priority_zone_takes_over_after_min_hold():
    s = Sim([zone(1, 0, enter=0.2, hold=0.5), zone(2, 200, enter=0.2, hold=0.5)])
    s.run(1.0, lambda t: [0, 2])                      # B is on air.
    assert s.run(0.3, lambda t: [2, 2]).live == 0     # A also qualifies after B's hold expires.


def test_zone_to_zone_needs_enter_and_hold():
    s = Sim([zone(1, 0, enter=0.2, hold=1.0), zone(2, 200, enter=0.2, hold=1.0)])
    s.run(0.5, lambda t: [2, 0])                     # A has been on air for about 0.3 s.
    st = s.run(0.4, lambda t: [0, 2])                # B qualifies but A's hold still applies.
    assert st.live == 0 and st.needed == 1
    st = s.run(0.5, lambda t: [0, 2])
    assert st.live == 1


def test_deleted_live_zone_falls_back_to_main():
    zones = [A, B]
    s = Sim(zones)
    s.run(1.0, lambda t: [0, 2])
    assert s.d.state.live == 1
    st = s.run(0.1, lambda t: [0])
    s.zones = [A]
    st = s.run(0.1, lambda t: [0])
    assert st.live == MAIN


def test_per_zone_robots_threshold():
    one = TriggerZone(camera_id=3, robots=0.5, points=A.points)      # One robot suffices.
    st = Sim([one]).run(1.0, lambda t: [1])
    assert st.live == 0 and st.camera == 3
    two = TriggerZone(camera_id=3, robots=1.5, points=A.points)
    assert Sim([two]).run(1.0, lambda t: [1]).live == MAIN
    assert TriggerZone().robots == 0.5


def test_main_camera_min_hold():
    one = TriggerZone(camera_id=1, robots=0.5, enter_time=0.2, min_hold=0.3, exit_time=0.0, points=A.points)

    def flicker(hold):
        s = Sim([one])
        s.d.update = (lambda f: lambda t, z, m: f(t, z, m, hold))(s.d.update)
        s.run(1.0, lambda t: [1])                     # Zone on air
        s.run(0.5, lambda t: [0])                     # Robot leaves and main returns.
        assert s.d.state.live == MAIN
        return s.run(0.3, lambda t: [1]).live         # Robot returns after 0.3 s.

    assert flicker(0.0) == 0          # Without a main hold the shot switches straight back.
    assert flicker(1.0) == MAIN       # A one-second hold keeps main on air.


def test_zone_exit_time():
    corner = TriggerZone(camera_id=1, robots=0.5, enter_time=0.2, min_hold=0.3, exit_time=0.2, points=A.points)
    center = TriggerZone(camera_id=2, robots=0.5, enter_time=0.2, min_hold=0.3, exit_time=2.0, points=B.points)
    s = Sim([corner, center])
    s.run(1.0, lambda t: [1, 0])                      # Corner on air
    assert s.run(0.5, lambda t: [0, 0]).live == MAIN  # Return quickly to overhead.
    s.run(1.0, lambda t: [0, 1])                      # Center on air
    assert s.run(1.5, lambda t: [0, 0]).live == 1     # A brief separation keeps the center shot.
    assert s.run(0.5, lambda t: [0, 1]).live == 1
    s.run(1.9, lambda t: [0, 0])
    assert s.d.state.live == 1
    assert s.run(0.4, lambda t: [0, 0]).live == MAIN  # Two seconds without qualifying zones


def test_exit_time_default():
    assert TriggerZone().exit_time == 1.0


def test_main_return_disabled_keeps_live_zone():
    s = Sim([A, B], main_return=False)
    assert s.run(1.0, lambda t: [2, 0]).live == 0       # A on air
    st = s.run(2.0, lambda t: [0, 0])                   # Keep the shot even with no detections.
    assert st.live == 0 and st.camera == 1
    st = s.run(1.0, lambda t: [0, 2])                   # Switch when B qualifies.
    assert st.live == 1 and st.camera == 2


def test_reorder_keeps_live_zone_and_history():
    a, b = zone(1, 0, enter=0.3, hold=0.3), zone(2, 200, enter=0.3, hold=0.3)
    s = Sim([a, b])
    s.run(1.0, lambda t: [0, 2])
    assert s.d.state.live == 1 and s.d.state.camera == 2
    s.zones = [b, a]                                  # Move B to the top.
    st = s.run(0.05, lambda t: [2, 0])                # Counts follow the new order.
    assert st.live == 0 and st.camera == 2            # B stays on air without a cut.
    assert st.averages[0] > 1.5                       # Preserve B's history.


def test_deleted_live_zone_does_not_hand_over_to_neighbour():
    a, b = zone(1, 0, enter=0.3, hold=0.3), zone(2, 200, enter=0.3, hold=0.3)
    s = Sim([a, b])
    s.run(1.0, lambda t: [2, 0])
    s.zones = [b]                                     # Delete the active zone A.
    assert s.run(0.05, lambda t: [0]).live == MAIN
