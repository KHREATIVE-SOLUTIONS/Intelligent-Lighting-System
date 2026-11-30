"""
Room scan: pillars standing in the room (slice 45, backlog #55).

Every scan is built in code. What is checked: a round column and a turned box
column standing clear of the walls from the floor to the ceiling come back as
pillars, named in the assumptions; a column built into a wall, a speaker that
stops short of the ceiling and a block too big to be a column do not; none of
the rooms the other tests read gains a pillar; a truss beside a pillar comes
back as it would without it; a point cloud and a quarter turn give the same.
"""

import math

import numpy as np
import pytest

from app.services.room_scan import ScanOptions, extract_room, read_scan_file
from tests.unit.room_scan_meshes import (
    ROOM, as_scanned, big_room_mesh, box, merge, room_mesh, sample_surface, shaped_room_mesh, turned_box,
    write_obj, write_ply,
)


def cylinder(cx, cz, radius, y0, y1, segments=48):
    vertices, faces = [], []
    for k in range(segments):
        angle = 2 * math.pi * k / segments
        vertices += [(cx + radius * math.cos(angle), y0, cz + radius * math.sin(angle)),
                     (cx + radius * math.cos(angle), y1, cz + radius * math.sin(angle))]
    for k in range(segments):
        a, b = 2 * k, 2 * ((k + 1) % segments)
        faces += [(a, b, b + 1), (a, b + 1, a + 1)]
    return np.array(vertices, dtype=np.float64), np.array(faces, dtype=np.int64)


def scan(parts, name="room.obj", **options):
    vertices, faces = merge(parts)
    return extract_room(read_scan_file(name, write_obj(vertices, faces)), ScanOptions(**options))


def with_room(*extra, truss=True):
    return [room_mesh(truss=truss)] + list(extra)


TOP = ROOM["height"]


class TestFound:

    def test_a_round_column_is_a_round_pillar(self):
        found = scan(with_room(cylinder(2.0, 1.5, 0.25, 0.0, TOP)))
        pillars = found.shell["pillars"]
        assert len(pillars) == 1
        p = pillars[0]
        assert p["shape"] == "round" and p["name"] == "Pillar 1"
        assert p["radius"] == pytest.approx(0.25, abs=0.03)
        assert (p["center_x"], p["center_z"]) == pytest.approx((2.0, 1.5), abs=0.05)
        assert p["base_height"] == 0.0 and "height" not in p and p["suggested"] is True
        assert "pillar" in p["basis"]
        assert any(line.startswith("Pillar 1 was read as a pillar (round") for line in found.assumptions)

    def test_a_turned_box_column_is_a_box_pillar_at_its_heading(self):
        found = scan(with_room(turned_box(-2.0, 2.0, 0.6, 0.4, 0.0, TOP, 30.0)))
        p = found.shell["pillars"][0]
        assert p["shape"] == "box"
        assert (p["width"], p["depth"]) == pytest.approx((0.6, 0.4), abs=0.03)
        assert p["heading_deg"] == pytest.approx(30.0, abs=1.5)
        assert (p["center_x"], p["center_z"]) == pytest.approx((-2.0, 2.0), abs=0.05)

    def test_a_square_column_stands_square(self):
        p = scan(with_room(box(-1.25, -0.75, 0.0, TOP, 2.0, 2.5))).shell["pillars"][0]
        assert p["shape"] == "box" and p["heading_deg"] == 0.0
        assert (p["width"], p["depth"]) == pytest.approx((0.5, 0.5), abs=0.03)

    def test_two_columns_are_named_upstage_first(self):
        found = scan(with_room(cylinder(2.0, 2.5, 0.2, 0.0, TOP), cylinder(-2.0, 1.0, 0.2, 0.0, TOP)))
        assert [(p["name"], round(p["center_z"])) for p in found.shell["pillars"]] == [("Pillar 1", 1), ("Pillar 2", 2)]

    def test_a_point_cloud_finds_it_too(self):
        vertices, faces = merge(with_room(cylinder(2.0, 1.5, 0.3, 0.0, TOP)))
        cloud = sample_surface(vertices, faces, 300_000)
        found = extract_room(read_scan_file("cloud.ply", write_ply(cloud)), ScanOptions())
        pillars = found.shell["pillars"]
        assert len(pillars) == 1 and pillars[0]["shape"] == "round"
        assert pillars[0]["radius"] == pytest.approx(0.3, abs=0.05)

    def test_a_scan_turned_and_moved_gives_the_same_pillar(self):
        vertices, faces = merge(with_room(cylinder(2.0, 1.5, 0.25, 0.0, TOP)))
        placed = as_scanned(vertices, 25.0, offset=(3.0, 1.0, -2.0), up="z", units_per_metre=100.0)
        p = extract_room(read_scan_file("room.obj", write_obj(placed, faces)), ScanOptions()).shell["pillars"][0]
        assert (p["center_x"], p["center_z"]) == pytest.approx((2.0, 1.5), abs=0.1)

    def test_a_quarter_turn_turns_the_pillar_with_the_room(self):
        found = scan(with_room(box(1.7, 2.3, 0.0, TOP, 1.3, 1.7)), rotate=90)
        p = found.shell["pillars"][0]
        # (x, z) goes to (-z, x); its sides change places, its heading stays square.
        assert (p["center_x"], p["center_z"]) == pytest.approx((-1.5, 2.0), abs=0.05)
        assert (p["width"], p["depth"], p["heading_deg"]) == pytest.approx((0.4, 0.6, 0.0), abs=0.03)


class TestNotFound:

    @pytest.mark.parametrize("label, part", [
        ("built into a wall", box(5.6, 6.0, 0.0, TOP, 0.0, 0.5)),
        ("a hand's width from a wall", cylinder(5.75, 0.0, 0.2, 0.0, TOP)),
        ("a speaker that stops at 1.8 m", box(2.0, 2.6, 0.0, 1.8, 1.0, 1.6)),
        ("hanging from the ceiling to 2 m", cylinder(2.0, 1.5, 0.25, 2.0, TOP)),
        ("too big to be a column", box(1.0, 3.0, 0.0, TOP, 1.0, 3.0)),
        ("too thin to be a column", cylinder(2.0, 1.5, 0.05, 0.0, TOP)),
        ("a slab, not a column", box(1.0, 2.2, 0.0, TOP, 1.0, 1.25)),
    ])
    def test_nothing_is_added(self, label, part):
        assert scan(with_room(part)).shell["pillars"] == [], label

    @pytest.mark.parametrize("label, mesh", [
        ("the room", lambda: room_mesh()),
        ("the big room with a ring", lambda: big_room_mesh(with_ring=True)),
        ("the big room with an angled truss", lambda: big_room_mesh(with_angled_truss=True)),
        ("the L-shaped room with a truss", lambda: shaped_room_mesh(truss=True)),
    ])
    def test_no_room_the_other_tests_read_has_a_pillar(self, label, mesh):
        assert scan([mesh()]).shell["pillars"] == [], label


class TestNothingElseChanges:

    def test_a_truss_beside_a_pillar_is_the_truss_it_was(self):
        alone = scan(with_room()).shell
        beside = scan(with_room(cylinder(1.0, 1.4, 0.25, 0.0, TOP))).shell
        assert len(beside["pillars"]) == 1
        assert beside["truss_lines"] == alone["truss_lines"]
        assert beside["hanging_bands"] == alone["hanging_bands"]
        assert beside["scan"]["other_overhead_objects"] == alone["scan"]["other_overhead_objects"]
        # More surface samples the mesh differently: a raised area may come back a centimetre out.
        assert len(beside["risers"]) == len(alone["risers"])
        for b, a in zip(beside["risers"], alone["risers"]):
            assert (b["kind"], b["name"]) == (a["kind"], a["name"])
            for key in ("center_x", "center_z", "width", "depth", "height"):
                assert b[key] == pytest.approx(a[key], abs=0.02)
        assert beside["room"] == alone["room"]
