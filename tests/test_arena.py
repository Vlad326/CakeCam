# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Test arena drawing, editing, undo, redo and config.ini persistence."""

import configparser

import pytest

from cakecam.arena import Arena
from cakecam.config import load_config, save_config
from cakecam.settings import Settings
from cakecam.zones import TriggerZoneManager

SQUARE = [(0, 0), (100, 0), (100, 100), (0, 100)]
TRIANGLE = [(0, 0), (40, 0), (20, 30)]


def arena_with(pts=SQUARE) -> Arena:
    a = Arena()
    a.start_draw()
    for p in pts:
        a.draft_add(p)
    assert a.finish_draw()
    return a


def _parser():
    p = configparser.ConfigParser(interpolation=None)
    p.optionxform = str
    return p


def flat(points):
    return [v for p in points for v in p]


# Drawing

def test_draw_needs_three_points():
    a = Arena()
    a.start_draw()
    a.draft_add((0, 0))
    a.draft_add((10, 0))
    assert not a.finish_draw() and a.drawing
    a.draft_add((5, 5))
    assert a.finish_draw() and not a.drawing
    assert a.points == [(0, 0), (10, 0), (5, 5)]
    assert a.status() == ""


def test_draft_pop_and_cancel():
    a = Arena()
    a.start_draw()
    a.draft_add((0, 0))
    a.draft_add((1, 1))
    a.draft_pop()
    assert a.draft == [(0, 0)]
    a.cancel_draw()
    assert not a.drawing and a.points == []


def test_redraw_replaces_shape_and_undo():
    a = arena_with(SQUARE)
    a.start_draw()
    for p in TRIANGLE:
        a.draft_add(p)
    assert a.finish_draw()
    assert a.points == TRIANGLE
    assert a.undo()
    assert a.points == SQUARE


def test_delete_and_undo():
    a = arena_with(SQUARE)
    a.delete()
    assert a.points == [] and a.status() == "no shape"
    assert a.undo()
    assert a.points == SQUARE


def test_bounds_cover_polygon():
    a = arena_with([(10.2, 20.7), (90.9, 20.7), (90.9, 80.1), (10.2, 80.1)])
    assert a.bounds() == (10, 20, 91, 81)
    assert Arena().bounds() is None


def test_vertex_and_edge_hit():
    a = arena_with(SQUARE)
    assert a.vertex_at((98, 3), 5) == 1
    assert a.vertex_at((50, 50), 5) == -1
    edge, at = a.edge_at((50, 2), 5)
    assert edge == 0 and at == (50, 0)
    assert a.edge_at((50, 50), 5)[0] == -1


def test_remove_vertex_keeps_minimum():
    a = arena_with(SQUARE)
    assert a.remove_vertex(3)
    assert len(a.points) == 3
    assert not a.remove_vertex(0)
    assert len(a.points) == 3


def test_gesture_is_one_undo_step():
    a = arena_with(SQUARE)
    a.begin_change()
    for x in range(100, 160, 10):
        a.move_vertex(1, (x, 0))
    a.end_change()
    assert a.points[1] == (150, 0)
    assert a.undo()
    assert a.points[1] == (100, 0)


def test_on_changed_called_for_saving():
    calls = []
    a = Arena()
    a.on_changed = lambda: calls.append(1)
    a.start_draw()
    for p in TRIANGLE:
        a.draft_add(p)
    a.finish_draw()
    a.begin_change()
    a.end_change()                            # Skip saves when unchanged.
    assert len(calls) == 1


# Normalized coordinates and resolution

def test_arena_follows_frame_size():
    a = Arena()
    a.set_frame_size(1280, 1024)
    a.start_draw()
    for p in [(128, 102.4), (640, 102.4), (640, 512)]:
        a.draft_add(p)
    a.finish_draw()
    a.set_frame_size(1920, 1080)
    assert flat(a.points) == pytest.approx(flat([(192, 108), (960, 108), (960, 540)]))
    for _ in range(5):
        a.set_frame_size(640, 480)
        a.set_frame_size(1280, 1024)
    assert flat(a.points) == pytest.approx(flat([(128, 102.4), (640, 102.4), (640, 512)]))


def test_config_stores_fractions_and_restores_pixels():
    a = Arena()
    a.set_frame_size(1000, 500)
    a.start_draw()
    for p in [(100, 50), (500, 50), (500, 250)]:
        a.draft_add(p)
    a.finish_draw()
    p = _parser()
    a.save(p)
    assert p.get("Arena", "Coords") == "normalized"
    assert p.get("Arena", "Points") == "0.10000,0.10000;0.50000,0.10000;0.50000,0.50000"
    a2 = Arena()
    a2.load(p, legacy_size=(1280, 1024))       # Ignore legacy_size for normalized coordinates.
    a2.set_frame_size(2000, 1000)
    assert flat(a2.points) == pytest.approx(flat([(200, 100), (1000, 100), (1000, 500)]))


def test_legacy_pixel_config_is_rescaled():
    p = _parser()
    p.read_string("[Arena]\nPoints=128,102;640,102;640,512\n")
    a = Arena()
    a.load(p, legacy_size=(1280, 1024))
    a.set_frame_size(1280, 1024)
    assert flat(a.points) == pytest.approx(flat([(128, 102), (640, 102), (640, 512)]))
    a.set_frame_size(640, 512)
    assert flat(a.points) == pytest.approx(flat([(64, 51), (320, 51), (320, 256)]))


# --------------------------------------------------------------- config.ini

def test_config_round_trip_with_arena(tmp_path):
    path = tmp_path / "config.ini"
    s = Settings()
    a = Arena()
    a.set_frame_size(1000, 1000)
    a.start_draw()
    for p in SQUARE:
        a.draft_add(p)
    a.finish_draw()
    save_config(s, TriggerZoneManager(), path, quiet=True, arena=a)

    s2 = Settings()
    a2 = Arena()
    load_config(s2, TriggerZoneManager(), path, arena=a2)
    assert s2 == s
    a2.set_frame_size(1000, 1000)
    assert a2.points == SQUARE
