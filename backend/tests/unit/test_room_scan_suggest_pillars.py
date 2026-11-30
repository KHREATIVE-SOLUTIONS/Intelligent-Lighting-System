"""
Room scan: a suggestion never leaves a guess inside a pillar (slice 46, backlog #56).

What is checked:

  * a template guess standing inside a pillar (its footprint grown by
    PILLAR_CLEARANCE_M) is slid clear of it along X at its own depth and
    height, the nearer way, and the pillar is named in the notes;
  * the same reading again moves nothing, so a nudge is not undone by the row
    rule that placed the row;
  * a turned box pillar is slid out of as it stands turned;
  * a wall in the way of both slides: the nearest place any way round;
  * a move the row rule made that ends in a pillar is carried on clear of it,
    and its reason says so;
  * a row laid round a ring through a pillar, grouped or not, moves nothing
    and names no pillar on a second reading;
  * a fixture over a short pillar, a confirmed fixture, and a room with no
    pillars are left alone.
"""

from types import SimpleNamespace

import pytest

from app.services.room_scan import suggest_positions
from app.services.room_scan.pillars import PAST_EDGE_M, PILLAR_CLEARANCE_M, clear_of_pillars, pillar_holding

GUESS = ["position_source:template", "position_unconfirmed"]
OUT = PILLAR_CLEARANCE_M + PAST_EDGE_M


def fixture(id, x, y, z, group="Pars", tags=None):
    return SimpleNamespace(
        id=id, name=f"Par {id}", group_name=group, position_x=x, position_y=y, position_z=z,
        rotation_y=0.0, tags=list(GUESS if tags is None else tags), universe=0, dmx_address=id * 10 + 1,
    )


def room(pillars, width=12.0, depth=10.0, height=6.0):
    return {"source": "scan", "room": {"width": width, "depth": depth, "height": height}, "pillars": pillars}


def round_pillar(x=0.0, z=0.0, radius=0.3, **extra):
    return {"name": "Pillar 1", "shape": "round", "center_x": x, "center_z": z, "radius": radius, **extra}


def apply(fixtures, moves):
    by_id = {f.id: f for f in fixtures}
    for move in moves:
        by_id[move.rig_fixture_id].position_x, by_id[move.rig_fixture_id].position_y, \
            by_id[move.rig_fixture_id].position_z = move.to_position


def test_a_guess_inside_a_pillar_is_slid_clear_along_the_row_and_the_pillar_is_named():
    fixtures = [fixture(1, -1.0, 0.5, 0.0), fixture(2, 0.0, 0.5, 0.0), fixture(3, 1.0, 0.5, 0.0)]
    moves, notes = suggest_positions(fixtures, room([round_pillar()]))
    assert [m.rig_fixture_id for m in moves] == [2]
    x, y, z = moves[0].to_position
    assert abs(abs(x) - (0.3 + OUT)) < 1e-3 and y == 0.5 and z == 0.0
    assert "Pillar 1" in moves[0].reason
    assert any(note.startswith("Pillar 1: 1 fixture") and "Par 2" in note for note in notes)


def test_the_same_reading_again_moves_nothing():
    fixtures = [fixture(1, -1.0, 0.5, 0.0), fixture(2, 0.1, 0.5, 0.0), fixture(3, 1.0, 0.5, 0.0)]
    shell = room([round_pillar()])
    moves, _ = suggest_positions(fixtures, shell)
    # Nearer way: it stood a little to +X of the middle.
    assert moves[0].to_position[0] > 0
    apply(fixtures, moves)
    again, notes = suggest_positions(fixtures, shell)
    assert again == []
    assert not any("Pillar 1" in note for note in notes)


def test_a_turned_box_pillar_is_slid_out_of_as_it_stands():
    # 1 m wide and 0.4 deep, turned 90 degrees: on the plan it is 0.4 across X and 1 m along Z.
    box = {"name": "Column A", "shape": "box", "center_x": 0.0, "center_z": 0.0, "width": 1.0, "depth": 0.4,
           "heading_deg": 90.0}
    moves, notes = suggest_positions([fixture(1, 0.1, 0.5, 0.3)], room([box]))
    assert len(moves) == 1
    x, _, z = moves[0].to_position
    assert abs(x - (0.2 + OUT)) < 1e-3 and z == 0.3
    assert any(note.startswith("Column A:") for note in notes)


def test_walls_in_the_way_of_both_slides_take_the_nearest_place_any_way_round():
    # A room 2 m across keeps a guess within 0.8 m of the middle; the pillar grown reaches 0.85.
    moves, _ = suggest_positions([fixture(1, 0.0, 0.5, 0.0)], room([round_pillar(radius=0.7)], width=2.0))
    x, _, z = moves[0].to_position
    assert x == 0.0 and abs(z - (0.7 + OUT)) < 1e-3


def test_a_move_the_row_rule_made_into_a_pillar_is_carried_on_clear_of_it():
    # Brought in from beyond the wall to 1.8 m, where a pillar stands; +X is the wall.
    fixtures = [fixture(1, 2.5, 0.5, 0.0, group="A")]
    shell = room([round_pillar(x=1.8, radius=0.2)], width=4.0)
    moves, _ = suggest_positions(fixtures, shell)
    assert len(moves) == 1
    assert abs(moves[0].to_position[0] - (1.8 - 0.2 - OUT)) < 1e-3
    assert "inside the walls" in moves[0].reason and "then clear of Pillar 1" in moves[0].reason
    apply(fixtures, moves)
    assert suggest_positions(fixtures, shell)[0] == []


@pytest.mark.parametrize("group", ["Ring", ""])
def test_a_row_laid_round_a_ring_through_a_pillar_moves_nothing_on_a_second_reading(group):
    # A ring 2 m round its middle at 4 m; its first place is upstage, (0, -2), where a column stands.
    shell = {
        **room([round_pillar(x=0.0, z=-2.0)]),
        "truss_rings": [{"name": "Ring 1", "center_x": 0.0, "center_z": 0.0, "radius": 2.0, "height": 4.0}],
    }
    fixtures = [fixture(i, -1.5 + i, 4.0, 0.0, group=group) for i in range(4)]
    moves, notes = suggest_positions(fixtures, shell)
    assert any("then clear of Pillar 1" in move.reason for move in moves)
    apply(fixtures, moves)
    for f in fixtures:
        assert pillar_holding(shell, f.position_x, f.position_y, f.position_z) is None
    again, notes = suggest_positions(fixtures, shell)
    assert again == []
    assert not any("Pillar 1" in note for note in notes)


def test_a_fixture_over_a_short_pillar_a_confirmed_one_and_a_room_with_none_are_left_alone():
    short = round_pillar(height=2.0)
    assert suggest_positions([fixture(1, 0.0, 4.0, 0.0)], room([short]))[0] == []
    assert suggest_positions([fixture(1, 0.0, 0.5, 0.0, tags=[])], room([round_pillar()]))[0] == []
    assert suggest_positions([fixture(1, 0.0, 0.5, 0.0)], room([]))[0] == []


def test_pillar_holding_respects_base_and_top_and_clear_of_pillars_steps_past_two():
    shell = room([round_pillar(base_height=1.0, height=2.0)])
    assert pillar_holding(shell, 0.0, 0.5, 0.0) is None
    assert pillar_holding(shell, 0.0, 2.0, 0.0) is not None
    assert pillar_holding(shell, 0.0, 3.5, 0.0) is None
    two = room([round_pillar(), {**round_pillar(x=0.9), "name": "Pillar 2"}])
    x, z = clear_of_pillars(two, 0.1, 0.5, 0.0, lambda px, pz: True)
    assert pillar_holding(two, x, 0.5, z) is None
    # Out of the far side of both was further than out the near side of the first.
    assert x < 0
