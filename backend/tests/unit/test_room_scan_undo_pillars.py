"""
A room scan's undo keeps out of pillars (slice 48, backlog #58)
================================================================

services/room_scan/undo.py, without a database. An undo puts a scan's moved
guesses back where they stood. Where that place now stands inside a pillar of
the stored room (one added since, or read by the very scan being undone, whose
suggestion slid the guess out of it), the undo slides it clear as every other
way of placing a fixture does, and names the pillar. With no shell given (the
room is being taken off the rig) every place goes back exactly.
"""

from types import SimpleNamespace

import pytest

from app.services.room_scan.undo import pillar_words, plan_undo, record_moves, restore

SHIFTED = ["position_source:template", "position_unconfirmed", "position_hint:room_scan"]
GUESS = ["position_source:template", "position_unconfirmed"]


def fixture(fixture_id, at):
    return SimpleNamespace(id=fixture_id, name=f"Spot {fixture_id}", position_x=at[0], position_y=at[1],
                           position_z=at[2], tags=list(SHIFTED))


def record(*moves):
    return record_moves(None, [
        {"rig_fixture_id": n, "name": f"Spot {n}", "from": came, "to": went, "tags_before": GUESS}
        for n, came, went in moves
    ], "club.obj")


def shell(*pillars):
    return {"source": "scan", "room": {"width": 20.0, "depth": 16.0, "height": 8.0}, "pillars": list(pillars)}


def round_pillar(x, z, radius=0.3, **extra):
    return {"name": "Pillar 1", "shape": "round", "center_x": x, "center_z": z, "radius": radius,
            "base_height": 0.0, **extra}


def test_a_place_to_go_back_to_inside_a_pillar_is_slid_clear_and_named():
    spot, other = fixture(1, (0.0, 4.0, 0.5)), fixture(2, (3.0, 4.0, 0.5))
    plan = plan_undo([spot, other], record((1, (0.1, 6.0, -1.5), (0.0, 4.0, 0.5)),
                                           (2, (3.0, 6.0, -1.5), (3.0, 4.0, 0.5))),
                     shell(round_pillar(0.0, -1.5)))

    first, second = plan.to_dict()["restores"]
    # Along X at its own depth and height, the nearer way: out of the right side.
    assert first["to"] == {"x": pytest.approx(0.452), "y": 6.0, "z": -1.5}
    assert first["clear_of"] == "Pillar 1"
    assert second["to"] == {"x": 3.0, "y": 6.0, "z": -1.5} and "clear_of" not in second
    assert pillar_words(plan) == ["Pillar 1: 1 fixture that would have stood inside it was slid clear of it: Spot 1."]

    restore(plan)
    assert (spot.position_x, spot.position_y, spot.position_z) == (pytest.approx(0.452), 6.0, -1.5)
    assert spot.tags == GUESS, "the tags go back as they always did"


@pytest.mark.parametrize("room", [None, shell(), shell(round_pillar(-6.0, 5.0)), {"source": "scan"}])
def test_with_no_pillar_in_the_way_every_place_goes_back_exactly(room):
    came = (0.1234567, 6.0000001, -1.5000003)
    spot = fixture(1, (0.0, 4.0, 0.5))
    plan = plan_undo([spot], record((1, came, (0.0, 4.0, 0.5))), room)

    assert "clear_of" not in plan.to_dict()["restores"][0] and pillar_words(plan) == []
    restore(plan)
    assert (spot.position_x, spot.position_y, spot.position_z) == came


def test_a_place_over_a_short_pillar_is_not_in_it():
    spot = fixture(1, (0.0, 4.0, 0.5))
    plan = plan_undo([spot], record((1, (0.0, 6.0, -1.5), (0.0, 4.0, 0.5))),
                     shell(round_pillar(0.0, -1.5, height=2.0)))
    assert plan.to_dict()["restores"][0]["to"] == {"x": 0.0, "y": 6.0, "z": -1.5}


def test_nowhere_clear_goes_back_where_it_was_and_says_so():
    # A pillar wider than the room: no clear place inside the walls.
    spot = fixture(1, (0.0, 4.0, 0.5))
    plan = plan_undo([spot], record((1, (0.0, 6.0, -1.5), (0.0, 4.0, 0.5))),
                     shell(round_pillar(0.0, 0.0, radius=30.0)))
    entry = plan.to_dict()["restores"][0]
    assert entry["to"] == {"x": 0.0, "y": 6.0, "z": -1.5} and entry["inside_pillar"] == "Pillar 1"
    assert pillar_words(plan) == [
        "Spot 1 is inside Pillar 1 and has no clear place inside the walls: it was left there."
    ]
