"""
The order a dimmer effect walks its fixtures in
================================================

Every group dimmer effect (D1 beat bump now; chases, waves and the rest later)
asks one question first: in what order are these fixtures? The answer is the
order the operator selected them in, or the order the group stores. It is
never the fixture id and never the DMX address: a rig patched 1, 2, 3 along
the truss and then 4 on the far side would otherwise chase 1-2-3-4 across the
stage and back, and the operator who clicked 7, 2, 9 means 7, 2, 9.

A reorder mode can then rearrange that list:

* ``selection``     as selected (or as the group stores it).
* ``reverse``       the selection backwards.
* ``left_to_right`` by position across the stage, lowest x first.
* ``front_to_back`` downstage first. Downstage is +z: a fixture's yaw of 0
                    faces +z, toward the audience (fixture_groups.Fixture).
* ``centre_out``    nearest the centre line (x) first, then outward.
* ``shuffle``       a fixed permutation of the selection from `seed`. The
                    same seed and selection always give the same order.

Positional modes break ties by selection order, so two fixtures side by side
on different trusses keep the order the operator gave them. Nothing here
sorts by id, even as a tiebreak.

Ids are compared as given: the engine uses strings ("rf12"), tests may use
integers. The helper does not care which, as long as positions are looked up
by the same key.
"""

from __future__ import annotations

import random
from typing import Any, Callable, Dict, Hashable, Iterable, List, Mapping, Optional, Sequence, Tuple

ORDER_MODES = ("selection", "reverse", "left_to_right", "front_to_back", "centre_out", "shuffle")

# Accepted spellings, so an American "center_out" or a dashed name still works.
_ALIASES = {
    "selected": "selection",
    "selection_order": "selection",
    "group": "selection",
    "center_out": "centre_out",
    "left-to-right": "left_to_right",
    "front-to-back": "front_to_back",
    "centre-out": "centre_out",
    "center-out": "centre_out",
    "random": "shuffle",
}

Position = Tuple[float, float, float]


def normalise_mode(mode: Optional[str]) -> str:
    """The canonical name of a reorder mode. Raises ValueError for an unknown one."""
    key = str(mode or "selection").strip().lower()
    key = _ALIASES.get(key, key)
    if key not in ORDER_MODES:
        raise ValueError(f"unknown order mode {mode!r}; expected one of {', '.join(ORDER_MODES)}")
    return key


def _dedupe(ids: Iterable[Hashable]) -> List[Hashable]:
    """The ids in the order given, each once (the first time it was selected)."""
    seen = set()
    out: List[Hashable] = []
    for fid in ids:
        if fid in seen:
            continue
        seen.add(fid)
        out.append(fid)
    return out


def _position_of(fixture: Any) -> Position:
    if isinstance(fixture, (tuple, list)) and len(fixture) >= 3:
        return float(fixture[0]), float(fixture[1]), float(fixture[2])
    if isinstance(fixture, Mapping):
        return float(fixture.get("x", 0.0) or 0.0), float(fixture.get("y", 0.0) or 0.0), float(fixture.get("z", 0.0) or 0.0)
    return (
        float(getattr(fixture, "x", 0.0) or 0.0),
        float(getattr(fixture, "y", 0.0) or 0.0),
        float(getattr(fixture, "z", 0.0) or 0.0),
    )


def ordered_ids(
    selection: Sequence[Hashable],
    positions: Optional[Mapping[Hashable, Any]] = None,
    mode: Optional[str] = "selection",
    seed: int = 0,
    known: Optional[Callable[[Hashable], bool]] = None,
) -> List[Hashable]:
    """The fixture ids of `selection`, in the order an effect should walk them.

    `selection` is the order the fixtures were selected in, or the group's
    stored order. `positions` maps an id to its fixture (anything with x, y, z
    attributes or keys, or an (x, y, z) tuple); positional modes need it, and
    an id it does not cover sits at the origin. `known`, if given, drops ids
    it rejects (a fixture no longer in the rig) without disturbing the rest.
    """
    mode = normalise_mode(mode)
    ids = _dedupe(selection)
    if known is not None:
        ids = [fid for fid in ids if known(fid)]

    if mode == "selection" or len(ids) < 2:
        return list(ids)
    if mode == "reverse":
        return list(reversed(ids))
    if mode == "shuffle":
        shuffled = list(ids)
        random.Random(int(seed)).shuffle(shuffled)
        return shuffled

    lookup = positions or {}
    pos: Dict[Hashable, Position] = {fid: _position_of(lookup[fid]) if fid in lookup else (0.0, 0.0, 0.0)
                                     for fid in ids}
    rank = {fid: i for i, fid in enumerate(ids)}

    if mode == "left_to_right":
        key = lambda fid: (round(pos[fid][0], 4), rank[fid])  # noqa: E731
    elif mode == "front_to_back":
        key = lambda fid: (-round(pos[fid][2], 4), rank[fid])  # noqa: E731
    else:  # centre_out
        xs = [pos[fid][0] for fid in ids]
        centre = (min(xs) + max(xs)) / 2.0
        key = lambda fid: (round(abs(pos[fid][0] - centre), 4), rank[fid])  # noqa: E731
    return sorted(ids, key=key)


def ordered_fixtures(manager, selection: Sequence[Hashable], mode: Optional[str] = "selection", seed: int = 0) -> list:
    """`ordered_ids` against a FixtureGroupManager: the Fixture objects, in effect order."""
    fixtures = getattr(manager, "fixtures", {}) or {}
    ids = ordered_ids(selection, fixtures, mode, seed, known=lambda fid: fid in fixtures)
    return [fixtures[fid] for fid in ids]


def group_selection(manager, group: str) -> List[Hashable]:
    """A group's stored order: its fixture id list exactly as kept, unsorted."""
    found = manager.get_group(group) if manager is not None else None
    return list(found.fixture_ids) if found is not None else []


def apply_stored_order(ids: Sequence[Hashable], stored: Optional[Sequence[Hashable]]) -> List[Hashable]:
    """`ids` (a group's members, in whatever order they were loaded) put into a saved order.

    Members the saved order names come first, in its order; members it does
    not name (added to the group since) follow in their loaded order. Names
    in the saved order that are no longer members are dropped. So a saved
    order never adds or removes a fixture, it only arranges them.
    """
    members = _dedupe(ids)
    if not stored:
        return members
    member_set = set(members)
    head = [fid for fid in _dedupe(stored) if fid in member_set]
    placed = set(head)
    return head + [fid for fid in members if fid not in placed]
