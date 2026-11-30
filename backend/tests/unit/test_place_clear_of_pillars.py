"""
`place_clear_of_pillars` and `pillar_notes` (slice 47, backlog #57)
===================================================================

The one rule every placement path on the server asks: a place inside a
pillar's footprint grown by 0.15 m, between its base and its top, is slid
clear of it inside the walls; anything else comes back as it was.
"""

import pytest

from app.services.room_scan.pillars import inside_room_walls, pillar_notes, place_clear_of_pillars


def shell(*pillars, width=10.0, depth=8.0, outline=None):
    room = {"width": width, "depth": depth, "height": 5.0}
    if outline is not None:
        room["outline"] = outline
    return {"source": "scan", "room": room, "pillars": list(pillars)}


def round_pillar(x, z, radius=0.3, name="Pillar 1", **more):
    return {"name": name, "shape": "round", "center_x": x, "center_z": z, "radius": radius, **more}


def test_a_clear_place_comes_back_as_it_was_with_no_name():
    assert place_clear_of_pillars(shell(round_pillar(0, 0)), 2.0, 3.0, 1.0) == (2.0, 1.0, None, True)
    assert place_clear_of_pillars(None, 0.0, 3.0, 0.0) == (0.0, 0.0, None, True)


def test_a_place_inside_is_slid_the_nearer_way_along_x_and_a_second_run_moves_nothing():
    room = shell(round_pillar(0, 0))
    x, z, name, clear = place_clear_of_pillars(room, 0.1, 3.0, 0.0)
    assert (name, clear, z) == ("Pillar 1", True, 0.0)
    assert x == pytest.approx(0.452, abs=0.001)
    assert place_clear_of_pillars(room, x, 3.0, z) == (x, z, None, True)


def test_over_a_short_pillar_is_not_in_it():
    room = shell(round_pillar(0, 0, height=1.0))
    assert place_clear_of_pillars(room, 0.0, 3.0, 0.0)[2] is None
    assert place_clear_of_pillars(room, 0.0, 0.5, 0.0)[2] == "Pillar 1"


def test_the_walls_turn_it_the_other_way_and_allowed_is_asked():
    # Against the right-hand wall: out of its left side.
    room = shell(round_pillar(4.6, 0, radius=0.3))
    x, _, name, clear = place_clear_of_pillars(room, 4.7, 3.0, 0.0)
    assert clear and name == "Pillar 1" and x < 4.6
    # A caller that refuses both sides along X gets the nearest place any way round.
    x, z, _, clear = place_clear_of_pillars(shell(round_pillar(0, 0)), 0.0, 3.0, 0.1, lambda px, pz: abs(px) < 0.2)
    assert clear and abs(x) < 0.2 and z > 0.4


def test_with_nowhere_clear_it_is_left_and_named():
    assert place_clear_of_pillars(
        shell(round_pillar(0, 0)), 0.0, 3.0, 0.0, lambda px, pz: False,
    ) == (0.0, 0.0, "Pillar 1", False)


def test_inside_room_walls_reads_an_outline_and_a_box():
    box = inside_room_walls(shell())
    assert box(4.9, 3.9) and not box(5.1, 0)
    ell = inside_room_walls(shell(outline=[
        {"x": -5, "z": -4}, {"x": 5, "z": -4}, {"x": 5, "z": 0}, {"x": 0, "z": 0}, {"x": 0, "z": 4}, {"x": -5, "z": 4},
    ]))
    assert ell(-2, 2) and not ell(2, 2)
    assert inside_room_walls(None)(100, 100)


def test_pillar_notes_words():
    assert pillar_notes({"Pillar 1": ["Spot 1"], "Pillar 2": []}, [("Par 1", "Pillar 3")]) == [
        "Pillar 1: 1 fixture that would have stood inside it was slid clear of it: Spot 1.",
        "Par 1 is inside Pillar 3 and has no clear place inside the walls: it was left there.",
    ]
    assert pillar_notes({}, []) == []
