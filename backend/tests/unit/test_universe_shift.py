"""The pure patch-shift plan: moves, the three refusals, and the undo fingerprint."""

import pytest

from app.services.rig import universe_shift as us


def fx(id, universe, address, footprint=4, active=True, name=None, mode_id=1):
    return {"id": id, "name": name or f"F{id}", "universe": universe, "dmx_address": address,
            "footprint": footprint, "is_active": active, "mode_id": mode_id}


def test_every_driven_fixture_moves_and_keeps_its_address():
    plan = us.plan_shift([fx(1, 0, 1), fx(2, 0, 5), fx(3, 1, 1)], 1)
    assert plan["ok"] and plan["problems"] == []
    assert [(m["id"], m["old_universe"], m["new_universe"], m["dmx_address"]) for m in plan["moves"]] == [
        (1, 0, 1, 1), (2, 0, 1, 5), (3, 1, 2, 1)]


def test_moved_fixtures_cannot_collide_with_each_other():
    # Universe 0 lands on 1 while 1 moves on to 2: no collision.
    assert us.plan_shift([fx(1, 0, 1), fx(2, 1, 1)], 1)["ok"]


@pytest.mark.parametrize("shift,universe,problem", [(-1, 0, "below_minimum"), (1, 15, "above_maximum")])
def test_out_of_range_universes_are_problems(shift, universe, problem):
    plan = us.plan_shift([fx(1, universe, 1)], shift)
    assert not plan["ok"] and plan["moves"][0]["problem"] == problem


def test_a_switched_off_fixture_stays_and_its_footprint_counts():
    plan = us.plan_shift([fx(1, 0, 10, footprint=4), fx(2, 1, 13, footprint=2, active=False, name="Spare")], 1)
    assert [m["id"] for m in plan["moves"]] == [1]
    assert plan["moves"][0]["problem"] == "collision"   # 10-13 over 13-14
    assert us.plan_shift([fx(1, 0, 10, footprint=3), fx(2, 1, 13, active=False)], 1)["ok"]  # 10-12: clear


@pytest.mark.parametrize("bad", [0, 2, -2, None, "1"])
def test_only_plus_or_minus_one(bad):
    with pytest.raises(ValueError):
        us.plan_shift([fx(1, 0, 1)], bad)


def test_the_fingerprint_changes_with_any_patch_edit():
    base = [fx(1, 1, 1), fx(2, 1, 5)]
    print_ = us.fingerprint(base)
    assert us.fingerprint(list(reversed(base))) == print_
    for changed in ([fx(1, 1, 2), fx(2, 1, 5)], [fx(1, 2, 1), fx(2, 1, 5)], [fx(1, 1, 1)],
                    [fx(1, 1, 1), fx(2, 1, 5, active=False)], [fx(1, 1, 1, mode_id=9), fx(2, 1, 5)]):
        assert us.fingerprint(changed) != print_
