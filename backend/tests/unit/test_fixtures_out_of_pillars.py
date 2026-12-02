"""
`fixtures_out_of_pillars` and `standing_notes` (slice 49, backlog #58)
======================================================================

A pillar added or changed by hand, or a room a scan stores, slides a fixture
standing inside it clear of it, by slice 47's rule. What has to hold: only the
fixtures inside the pillars asked about move; each move is carry.py's shape
with `from` exactly as stored, so the room's Undo puts it back exactly; a
fixture already clear, over a short pillar, or in a room with no pillars
gives nothing at all.
"""

from types import SimpleNamespace

import pytest

from app.services.room_scan.carry import apply_moves, put_back, put_back_words
from app.services.room_scan.pillars import fixtures_out_of_pillars, standing_notes


def shell(*pillars, width=10.0, depth=8.0):
    return {"source": "scan", "room": {"width": width, "depth": depth, "height": 5.0}, "pillars": list(pillars)}


def round_pillar(x, z, radius=0.3, name="Pillar 1", **more):
    return {"name": name, "shape": "round", "center_x": x, "center_z": z, "radius": radius, **more}


def fixture(fid, x, y, z, name=None, rotation_y=12.5):
    return SimpleNamespace(
        id=fid, name=name or f"Spot {fid}", position_x=x, position_y=y, position_z=z, rotation_y=rotation_y,
    )


def test_a_fixture_inside_is_slid_and_the_move_is_exact_and_undoable():
    room = shell(round_pillar(1.0, 1.0))
    spot = fixture(1, 1.1234567, 1.0000001, 1.0)
    moves, stuck = fixtures_out_of_pillars(room, [spot])
    assert stuck == []
    assert len(moves) == 1
    move = moves[0]
    assert (move["rig_fixture_id"], move["name"], move["clear_of"]) == (1, "Spot 1", "Pillar 1")
    # `from` is the stored values, unrounded; `to` the same but for X and Z, slid the nearer way along X.
    assert move["from"] == {"x": 1.1234567, "y": 1.0000001, "z": 1.0, "rotation_y": 12.5}
    assert move["to"]["y"] == 1.0000001 and move["to"]["rotation_y"] == 12.5 and move["to"]["z"] == 1.0
    assert move["to"]["x"] == pytest.approx(1.452, abs=0.001)

    apply_moves([spot], moves)
    assert (spot.position_x, spot.position_z) == (move["to"]["x"], 1.0)
    # Slid, it is clear: asked again it moves nothing.
    assert fixtures_out_of_pillars(room, [spot]) == ([], [])

    restored, skipped = put_back([spot], moves)
    assert skipped == [] and len(restored) == 1
    assert (spot.position_x, spot.position_y, spot.position_z) == (1.1234567, 1.0000001, 1.0)
    assert put_back_words(1, 0, "pillars") == "1 fixture put back where it stood before it."


def test_nothing_for_a_room_without_pillars_a_clear_fixture_or_one_over_a_short_pillar():
    spot = fixture(1, 1.0, 3.0, 1.0)
    assert fixtures_out_of_pillars(None, [spot]) == ([], [])
    assert fixtures_out_of_pillars({"source": "scan", "room": {"width": 10, "depth": 8, "height": 5}}, [spot]) == ([], [])
    assert fixtures_out_of_pillars(shell(), [spot]) == ([], [])
    assert fixtures_out_of_pillars(shell(round_pillar(-3.0, -3.0)), [spot]) == ([], [])
    # Hung at 3 m over a pillar 1 m tall: not in it.
    assert fixtures_out_of_pillars(shell(round_pillar(1.0, 1.0, height=1.0)), [spot]) == ([], [])
    assert (spot.position_x, spot.position_y, spot.position_z) == (1.0, 3.0, 1.0)


def test_only_the_pillars_asked_about_move_a_fixture_but_it_is_slid_clear_of_all():
    old = round_pillar(-2.0, 0.0, name="Old post")
    new = round_pillar(2.0, 0.0, name="New post")
    room = shell(old, new)
    in_old = fixture(1, -2.0, 1.0, 0.0)
    in_new = fixture(2, 2.05, 1.0, 0.0)
    moves, _ = fixtures_out_of_pillars(room, [in_old, in_new], [new])
    assert [move["rig_fixture_id"] for move in moves] == [2]
    # Every pillar asked: the whole room, both.
    moves, _ = fixtures_out_of_pillars(room, [in_old, in_new])
    assert sorted(move["clear_of"] for move in moves) == ["New post", "Old post"]


def test_nowhere_clear_is_stuck_and_named_and_not_moved():
    # A room 1 m square with a pillar filling it: nowhere inside the walls is clear.
    room = shell(round_pillar(0.0, 0.0, radius=0.8), width=1.0, depth=1.0)
    spot = fixture(1, 0.0, 1.0, 0.0)
    moves, stuck = fixtures_out_of_pillars(room, [spot])
    assert moves == [] and stuck == [("Spot 1", "Pillar 1")]
    assert standing_notes(moves, stuck) == [
        "Spot 1 is inside Pillar 1 and has no clear place inside the walls: it was left there.",
    ]


def test_the_words():
    room = shell(round_pillar(1.0, 1.0))
    moves, stuck = fixtures_out_of_pillars(room, [fixture(1, 1.0, 1.0, 1.0), fixture(2, 1.1, 1.0, 1.1, name="Wash")])
    assert standing_notes(moves, stuck) == [
        "Pillar 1: 2 fixtures standing inside it were slid clear of it: Spot 1, Wash.",
    ]
