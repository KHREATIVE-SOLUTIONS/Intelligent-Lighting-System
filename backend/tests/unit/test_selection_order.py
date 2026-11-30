"""The shared fixture-order helper: selection order, never id or address."""

from types import SimpleNamespace

import pytest

from app.services.effects.fixture_groups import Fixture, FixtureGroupManager
from app.services.effects.selection_order import (
    ORDER_MODES,
    apply_stored_order,
    group_selection,
    normalise_mode,
    ordered_fixtures,
    ordered_ids,
)


def at(x, z=0.0):
    return SimpleNamespace(x=x, y=0.0, z=z)


def test_selection_order_is_kept_not_sorted_by_id():
    assert ordered_ids([7, 2, 9]) == [7, 2, 9]
    assert ordered_ids(["rf7", "rf2", "rf9"]) == ["rf7", "rf2", "rf9"]


def test_duplicates_keep_their_first_place():
    assert ordered_ids([7, 2, 7, 9, 2]) == [7, 2, 9]


def test_reverse():
    assert ordered_ids([7, 2, 9], mode="reverse") == [9, 2, 7]


def test_left_to_right_by_x_with_ties_in_selection_order():
    positions = {7: at(2.0), 2: at(-1.0), 9: at(2.0), 4: at(0.0)}
    # 7 and 9 share x: selected 9 before 7 here, so 9 stays first.
    assert ordered_ids([9, 7, 2, 4], positions, "left_to_right") == [2, 4, 9, 7]
    assert ordered_ids([7, 9, 2, 4], positions, "left_to_right") == [2, 4, 7, 9]


def test_front_to_back_puts_downstage_plus_z_first():
    positions = {1: at(0, z=-2.0), 2: at(0, z=3.0), 3: at(0, z=0.5)}
    assert ordered_ids([1, 2, 3], positions, "front_to_back") == [2, 3, 1]


def test_centre_out():
    positions = {"a": at(-3), "b": at(-1), "c": at(0), "d": at(1), "e": at(3)}
    # Ties (b and d, a and e) go in the order they were selected.
    assert ordered_ids(["e", "d", "c", "b", "a"], positions, "centre_out") == ["c", "d", "b", "e", "a"]
    assert normalise_mode("center_out") == "centre_out"


def test_shuffle_is_stable_for_a_seed_and_a_permutation():
    sel = list(range(20))
    one = ordered_ids(sel, mode="shuffle", seed=42)
    assert one == ordered_ids(sel, mode="shuffle", seed=42)
    assert sorted(one) == sel
    assert one != sel
    assert ordered_ids(sel, mode="shuffle", seed=43) != one


def test_positional_modes_never_fall_back_to_id_order():
    # Every fixture at the same spot: the only order left is the selection's.
    positions = {i: at(1.0, 1.0) for i in (5, 1, 3)}
    for mode in ("left_to_right", "front_to_back", "centre_out"):
        assert ordered_ids([5, 1, 3], positions, mode) == [5, 1, 3]


def test_unknown_mode_is_refused():
    with pytest.raises(ValueError):
        normalise_mode("by_id")
    assert set(ORDER_MODES) >= {"selection", "reverse", "left_to_right", "front_to_back", "centre_out", "shuffle"}


def test_manager_helpers_use_the_group_s_stored_order_and_drop_missing():
    manager = FixtureGroupManager()
    manager.add_fixtures([Fixture(id=f"rf{i}", name=str(i), dmx_address=i * 10, x=float(i)) for i in (1, 2, 3)])
    manager.create_custom_group("front", ["rf3", "rf1", "rf2"])
    assert group_selection(manager, "front") == ["rf3", "rf1", "rf2"]
    fixtures = ordered_fixtures(manager, ["rf3", "gone", "rf1"])
    assert [f.id for f in fixtures] == ["rf3", "rf1"]


def test_apply_stored_order_arranges_but_never_adds_or_removes():
    assert apply_stored_order(["a", "b", "c", "d"], ["c", "x", "a"]) == ["c", "a", "b", "d"]
    assert apply_stored_order(["a", "b"], None) == ["a", "b"]
