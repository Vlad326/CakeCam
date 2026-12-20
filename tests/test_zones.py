# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Test zone geometry, drawing, history and config.ini persistence."""

import configparser

import pytest

from cakecam.zones import (DEFAULT_ENTER_TIME, DEFAULT_MIN_HOLD, TriggerZoneManager, parse_points,
                           point_in_polygon, polygon_area, self_intersecting, triangulate)

SQUARE = [(0, 0), (100, 0), (100, 100), (0, 100)]
# Concave polygon with a central notch at the top.
U_SHAPE = [(0, 0), (30, 0), (30, 60), (70, 60), (70, 0), (100, 0), (100, 100), (0, 100)]


def manager_with(*polys) -> TriggerZoneManager:
    z = TriggerZoneManager()
    for pts in polys:
        z.start_draw()
        for p in pts:
            z.draft_add(p)
        assert z.finish_draw()
    return z


# Geometry

def test_point_in_polygon_convex_and_concave():
    assert point_in_polygon((50, 50), SQUARE)
    assert not point_in_polygon((150, 50), SQUARE)
    assert point_in_polygon((15, 30), U_SHAPE)      # Inside the left leg
    assert not point_in_polygon((50, 30), U_SHAPE)  # Inside the notch
    assert point_in_polygon((50, 80), U_SHAPE)      # Inside the bridge


def test_self_intersecting():
    assert not self_intersecting(SQUARE)
    assert not self_intersecting(U_SHAPE)
    assert self_intersecting([(0, 0), (100, 100), (100, 0), (0, 100)])  # Self-intersecting bow tie


def test_parse_points_accepts_any_count_from_three():
    assert parse_points("0,0;10,0;5,5") == [(0, 0), (10, 0), (5, 5)]
    assert len(parse_points(";".join(f"{i},{i * 2}" for i in range(7)))) == 7
    assert parse_points("0,0;10,0") is None
    assert parse_points("0,0;x,1;2,2") is None


def test_vertex_and_edge_hit():
    z = manager_with(SQUARE)
    assert z.vertex_at(0, (98, 3), 5) == 1
    assert z.vertex_at(0, (50, 50), 5) == -1
    edge, at = z.edge_at(0, (50, 2), 5)
    assert edge == 0 and at == (50, 0)
    assert z.edge_at(0, (50, 50), 5)[0] == -1


def test_zone_at_prefers_selected_then_topmost():
    z = manager_with(SQUARE, [(50, 50), (150, 50), (150, 150), (50, 150)])
    assert z.zone_at((75, 75)) == 1          # Select the last zone drawn.
    z.select(0)
    assert z.zone_at((75, 75)) == 0          # Prefer the selected zone.
    z.select(-1)
    assert z.zone_at((75, 75)) == 1          # Prefer the topmost zone without a selection.
    assert z.zone_at((10, 10)) == 0
    assert z.zone_at((500, 500)) == -1


# Regression case from a real outline with a nearly collinear vertex at (747, 647).
REAL_ZONE = [(472, 698), (747, 647), (1046, 589), (867, 268), (762, 525), (612, 519), (384, 243)]


def _check_triangulation(pts):
    tris = triangulate(pts)
    assert tris, "triangulation failed"
    total = sum(abs(polygon_area([pts[a], pts[b], pts[c]])) for a, b, c in tris)
    assert abs(total - abs(polygon_area(pts))) < 1e-6 * max(1.0, abs(polygon_area(pts)))
    for a, b, c in tris:  # Every triangle stays inside the polygon and leaves the notch empty.
        cx = (pts[a][0] + pts[b][0] + pts[c][0]) / 3
        cy = (pts[a][1] + pts[b][1] + pts[c][1]) / 3
        assert point_in_polygon((cx, cy), pts)


def test_triangulate_concave_and_both_windings():
    for pts in (SQUARE, U_SHAPE, REAL_ZONE):
        _check_triangulation(pts)
        _check_triangulation(list(reversed(pts)))


def test_triangulate_collinear_points():
    # Consecutive collinear vertices inserted on an edge without moving them.
    _check_triangulation([(0, 0), (25, 0), (50, 0), (75, 0), (100, 0), (100, 100), (0, 100)])
    _check_triangulation([(0, 0), (100, 0), (100, 50), (60, 50), (50, 50), (40, 50), (0, 50)])


def test_triangulate_self_intersecting_returns_nothing():
    assert triangulate([(0, 0), (100, 100), (100, 0), (0, 100)]) == []


# Drawing

def test_draw_needs_three_points():
    z = TriggerZoneManager()
    z.start_draw()
    z.draft_add((0, 0))
    z.draft_add((10, 0))
    assert not z.finish_draw() and z.drawing
    z.draft_add((5, 5))
    assert z.finish_draw() and not z.drawing
    assert z.zones[0].points == [(0, 0), (10, 0), (5, 5)]
    assert z.selected == 0


def test_draft_pop_and_cancel():
    z = TriggerZoneManager()
    z.start_draw()
    z.draft_add((0, 0))
    z.draft_add((1, 1))
    z.draft_pop()
    assert z.draft == [(0, 0)]
    z.cancel_draw()
    assert not z.drawing and z.zones == []


def test_redraw_replaces_shape_keeps_settings():
    z = manager_with(SQUARE)
    z.set_fields(0, camera_id=2, enter_time=1.2)
    z.start_draw(redraw=0)
    for p in [(0, 0), (40, 0), (20, 30)]:
        z.draft_add(p)
    z.finish_draw()
    assert len(z.zones) == 1
    assert z.zones[0].points == [(0, 0), (40, 0), (20, 30)]
    assert (z.zones[0].camera_id, z.zones[0].enter_time) == (2, 1.2)


# Editing

def test_vertex_drag_is_one_undo_step():
    z = manager_with(SQUARE)
    z.begin_change()
    for x in range(100, 160, 10):              # Drag across many frames.
        z.move_vertex(0, 1, (x, 0))
    z.end_change()
    assert z.zones[0].points[1] == (150, 0)
    assert z.undo()
    assert z.zones[0].points[1] == (100, 0)
    assert z.redo()
    assert z.zones[0].points[1] == (150, 0)


def test_insert_vertex_on_edge_and_undo():
    z = manager_with(SQUARE)
    z.begin_change()
    k = z.insert_vertex(0, 0, (50, 0))
    z.move_vertex(0, k, (50, -20))
    z.end_change()
    assert z.zones[0].points == [(0, 0), (50, -20), (100, 0), (100, 100), (0, 100)]
    z.undo()
    assert z.zones[0].points == SQUARE


def test_remove_vertex_keeps_minimum():
    z = manager_with([(0, 0), (10, 0), (10, 10), (0, 10)])
    assert z.remove_vertex(0, 3)
    assert len(z.zones[0].points) == 3
    assert not z.remove_vertex(0, 0)          # Keep at least three vertices.
    assert len(z.zones[0].points) == 3


def test_click_without_change_adds_no_undo_step():
    z = manager_with(SQUARE)
    z.begin_change()
    z.end_change()                            # Click without moving.
    assert z.undo()                           # Undo creation of the zone itself.
    assert z.zones == []
    assert not z.undo()


def test_move_and_delete_with_undo():
    z = manager_with(SQUARE, [(200, 200), (300, 200), (250, 300)])
    z.begin_change()
    z.move_zone(0, 10, 5)
    z.end_change()
    assert z.zones[0].points[0] == (10, 5)
    z.delete(0)
    assert len(z.zones) == 1 and z.zones[0].points[0] == (200, 200)
    z.undo()
    assert len(z.zones) == 2 and z.zones[0].points[0] == (10, 5)


def test_new_change_clears_redo():
    z = manager_with(SQUARE)
    z.set_fields(0, camera_id=3)
    z.undo()
    z.set_fields(0, camera_id=4)
    assert not z.redo()
    assert z.zones[0].camera_id == 4


def test_on_changed_called_for_saving():
    calls = []
    z = TriggerZoneManager()
    z.on_changed = lambda: calls.append(1)
    z.start_draw()
    for p in [(0, 0), (10, 0), (10, 10)]:
        z.draft_add(p)
    z.finish_draw()
    z.begin_change()
    z.end_change()                            # Do not save unchanged state.
    assert len(calls) == 1


# ---------------------------------------------------------------- config.ini

def _parser():
    p = configparser.ConfigParser(interpolation=None)
    p.optionxform = str
    return p


def test_config_round_trip():
    z = manager_with(U_SHAPE, SQUARE)
    z.set_fields(0, camera_id=2, enter_time=0.5, min_hold=2.25)
    p = _parser()
    z.save(p)
    z2 = TriggerZoneManager()
    z2.load(p)
    assert [zz.points for zz in z2.zones] == [U_SHAPE, SQUARE]
    assert (z2.zones[0].camera_id, z2.zones[0].enter_time, z2.zones[0].min_hold) == (2, 0.5, 2.25)


def test_config_old_format_loads_with_defaults():
    p = _parser()
    p.read_string("[TriggerZones]\nCount=2\nZone1CameraId=1\nZone1Points=1,2;3,4;5,6;7,8\n"
                  "Zone2CameraId=3\n")
    z = TriggerZoneManager()
    z.load(p)
    assert z.zones[0].points == [(1, 2), (3, 4), (5, 6), (7, 8)]
    assert (z.zones[0].enter_time, z.zones[0].min_hold) == (DEFAULT_ENTER_TIME, DEFAULT_MIN_HOLD)
    assert z.zones[1].points == [] and z.status(1) == "no shape"


# Normalized coordinates and resolution

def flat(points):
    """Flatten point pairs because pytest.approx cannot compare nested lists."""
    return [v for p in points for v in p]


def test_zones_follow_frame_size():
    z = TriggerZoneManager()
    z.set_frame_size(1280, 1024)
    z.start_draw()
    for p in [(128, 102.4), (640, 102.4), (640, 512)]:
        z.draft_add(p)
    z.finish_draw()
    z.set_frame_size(1920, 1080)                       # Different video resolution
    assert flat(z.zones[0].points) == pytest.approx(flat([(192, 108), (960, 108), (960, 540)]))
    for _ in range(5):                                 # Round trip without accumulating error
        z.set_frame_size(640, 480)
        z.set_frame_size(1280, 1024)
    assert flat(z.zones[0].points) == pytest.approx(flat([(128, 102.4), (640, 102.4), (640, 512)]))


def test_undo_after_resize_is_scaled_too():
    z = TriggerZoneManager()
    z.set_frame_size(100, 100)
    z.start_draw()
    for p in [(10, 10), (50, 10), (50, 50)]:
        z.draft_add(p)
    z.finish_draw()
    z.begin_change()
    z.move_zone(0, 10, 0)
    z.end_change()
    z.set_frame_size(200, 200)
    z.undo()                                           # Before the move at the new resolution
    assert flat(z.zones[0].points) == pytest.approx(flat([(20, 20), (100, 20), (100, 100)]))


def test_config_stores_fractions_and_restores_pixels():
    z = TriggerZoneManager()
    z.set_frame_size(1000, 500)
    z.start_draw()
    for p in [(100, 50), (500, 50), (500, 250)]:
        z.draft_add(p)
    z.finish_draw()
    p = _parser()
    z.save(p)
    assert p.get("TriggerZones", "Coords") == "normalized"
    assert p.get("TriggerZones", "Zone1Points") == "0.10000,0.10000;0.50000,0.10000;0.50000,0.50000"
    z2 = TriggerZoneManager()
    z2.load(p, legacy_size=(1280, 1024))               # Ignore legacy_size for normalized points.
    z2.set_frame_size(2000, 1000)
    assert flat(z2.zones[0].points) == pytest.approx(flat([(200, 100), (1000, 100), (1000, 500)]))


def test_legacy_pixel_config_is_rescaled():
    p = _parser()
    p.read_string("[TriggerZones]\nCount=1\nZone1Points=128,102;640,102;640,512\n")
    z = TriggerZoneManager()
    z.load(p, legacy_size=(1280, 1024))
    z.set_frame_size(1280, 1024)                       # Same dimensions leave points unchanged.
    assert flat(z.zones[0].points) == pytest.approx(flat([(128, 102), (640, 102), (640, 512)]))
    z.set_frame_size(640, 512)
    assert flat(z.zones[0].points) == pytest.approx(flat([(64, 51), (320, 51), (320, 256)]))


def test_polygon_centroid_is_area_weighted():
    from cakecam.zones import polygon_centroid
    assert polygon_centroid([(0, 0), (4, 0), (4, 2), (0, 2)]) == pytest.approx((2, 1))
    assert polygon_centroid([(0, 0), (0, 2), (4, 2), (4, 0)]) == pytest.approx((2, 1))   # Reverse winding
    # Extra vertices along one edge must not shift the area centroid.
    pts = [(0, 0), (1, 0), (2, 0), (3, 0), (4, 0), (4, 4), (0, 4)]
    assert polygon_centroid(pts) == pytest.approx((2, 2))
    assert polygon_centroid([(0, 0), (6, 0), (0, 3)]) == pytest.approx((2, 1))


def test_zone_robots_saved_and_old_configs_get_default(tmp_path):
    import configparser
    from cakecam.zones import TriggerZone, TriggerZoneManager
    m = TriggerZoneManager()
    m.zones = [TriggerZone(camera_id=2, robots=0.7, points=[(0, 0), (10, 0), (10, 10)])]
    p = configparser.ConfigParser(interpolation=None)
    p.optionxform = str
    m.save(p)
    assert p["TriggerZones"]["Zone1Robots"] == "0.7"
    m2 = TriggerZoneManager()
    m2.load(p)
    assert m2.zones[0].robots == pytest.approx(0.7)
    p.remove_option("TriggerZones", "Zone1Robots")     # Configuration predating this field
    m2.load(p)
    assert m2.zones[0].robots == 0.5


def test_zone_exit_time_saved_and_default(tmp_path):
    import configparser
    from cakecam.zones import TriggerZone, TriggerZoneManager
    m = TriggerZoneManager()
    m.zones = [TriggerZone(exit_time=0.3, points=[(0, 0), (10, 0), (10, 10)])]
    p = configparser.ConfigParser(interpolation=None)
    p.optionxform = str
    m.save(p)
    assert p["TriggerZones"]["Zone1ExitTime"] == "0.3"
    m2 = TriggerZoneManager()
    m2.load(p)
    assert m2.zones[0].exit_time == pytest.approx(0.3)
    p.remove_option("TriggerZones", "Zone1ExitTime")
    m2.load(p)
    assert m2.zones[0].exit_time == 1.0


def test_reorder_moves_zone_keeps_selection_and_is_one_undo_step():
    from cakecam.zones import TriggerZone, TriggerZoneManager
    m = TriggerZoneManager()
    sq = [(0, 0), (10, 0), (10, 10)]
    m.zones = [TriggerZone(camera_id=c, points=list(sq)) for c in (1, 2, 3)]
    m.select(0)
    m.begin_change()                  # Simulate a complete list drag.
    m.reorder(0, 1)
    m.reorder(1, 2)
    m.end_change()
    assert [z.camera_id for z in m.zones] == [2, 3, 1]
    assert m.selected == 2            # Selection follows the moved zone.
    m.reorder(0, 5)                   # Ignore out-of-range moves.
    assert [z.camera_id for z in m.zones] == [2, 3, 1]
    assert m.undo()
    assert [z.camera_id for z in m.zones] == [1, 2, 3] and m.selected == 0
