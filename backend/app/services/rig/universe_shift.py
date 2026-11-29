"""
Universe shift of the live patch
================================

The off-by-one fix that moves the rig rather than the output: every fixture
the show drives goes one universe up or down, addresses unchanged. Pure, so
the plan, its problems and the undo fingerprint are testable without a
database. The endpoint (api/endpoints/dmx.py) loads the rows, asks for a plan
and applies it through the same rebuild-and-install path Activate uses.

Which fixtures move: the ones the show drives (``is_active`` not False). A
switched-off fixture stays where it is, so it is the one thing a moved
fixture can land on: a moved fixture whose channels overlap a staying one on
its new universe is a collision. Moved fixtures keep their relative layout,
so they cannot collide with each other unless they already did.

Nothing here sends anything.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

# The rig schemas (schemas/rig.py) take universes 0-15.
MIN_UNIVERSE = 0
MAX_UNIVERSE = 15

PROBLEM_BELOW_MINIMUM = "below_minimum"
PROBLEM_ABOVE_MAXIMUM = "above_maximum"
PROBLEM_COLLISION = "collision"

VALID_SHIFTS = (1, -1)


def _row(rf: Mapping[str, Any]) -> Dict[str, Any]:
    start = int(rf["dmx_address"])
    footprint = max(1, int(rf.get("footprint") or 1))
    return {
        "id": int(rf["id"]),
        "name": rf.get("name") or f"fixture {rf['id']}",
        "universe": int(rf.get("universe") or 0),
        "start": start,
        "end": start + footprint - 1,
        "moves": rf.get("is_active") is not False,
    }


def plan_shift(fixtures: Iterable[Mapping[str, Any]], shift: int) -> Dict[str, Any]:
    """Every driven fixture's old and new universe, and why the shift cannot be made.

    ``fixtures``: dicts with id, name, universe, dmx_address, footprint and
    is_active. Returns ``moves`` (one per moving fixture, each with its own
    ``problem`` or None), ``problems`` (sentences) and ``ok``.
    """
    if shift not in VALID_SHIFTS:
        raise ValueError(f"shift must be +1 or -1, not {shift!r}")
    rows = [_row(f) for f in fixtures]
    staying = [r for r in rows if not r["moves"]]
    moves: List[Dict[str, Any]] = []
    problems: List[str] = []
    for r in sorted((r for r in rows if r["moves"]), key=lambda r: (r["universe"], r["start"], r["id"])):
        new = r["universe"] + shift
        problem: Optional[str] = None
        detail: Optional[str] = None
        if new < MIN_UNIVERSE:
            problem = PROBLEM_BELOW_MINIMUM
            detail = (f"{r['name']} is on universe {r['universe']}, and there is no universe {new}: "
                      f"universes start at {MIN_UNIVERSE}.")
        elif new > MAX_UNIVERSE:
            problem = PROBLEM_ABOVE_MAXIMUM
            detail = (f"{r['name']} is on universe {r['universe']}, and universe {new} is past the last "
                      f"one this app patches ({MAX_UNIVERSE}).")
        else:
            for other in staying:
                if other["universe"] == new and r["start"] <= other["end"] and other["start"] <= r["end"]:
                    problem = PROBLEM_COLLISION
                    detail = (f"{r['name']} would land on channels {r['start']}-{r['end']} of universe {new}, "
                              f"over {other['name']} ({other['start']}-{other['end']}), which is switched off "
                              "and does not move.")
                    break
        if detail:
            problems.append(detail)
        moves.append({
            "id": r["id"], "name": r["name"], "dmx_address": r["start"],
            "old_universe": r["universe"], "new_universe": new,
            "problem": problem, "detail": detail,
        })
    return {"shift": shift, "moves": moves, "problems": problems, "ok": not problems and bool(moves)}


def fingerprint(fixtures: Iterable[Mapping[str, Any]]) -> str:
    """A digest of everything about a rig's patch an undo depends on.

    Any later edit to which fixtures exist, where they are patched, their mode
    or whether they are switched on changes it, and the undo is refused.
    """
    rows = sorted(
        (int(f["id"]), int(f.get("universe") or 0), int(f["dmx_address"]),
         f.get("mode_id"), f.get("is_active") is not False)
        for f in fixtures
    )
    return hashlib.sha256(json.dumps(rows).encode("utf-8")).hexdigest()


def undo_moves(previous: Mapping[int, int], current: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """The moves that put each fixture back on the universe it had before the shift."""
    by_id = {int(f["id"]): f for f in current}
    return [
        {"id": fid, "name": by_id[fid].get("name") or f"fixture {fid}",
         "old_universe": int(by_id[fid].get("universe") or 0), "new_universe": int(universe)}
        for fid, universe in sorted(previous.items()) if fid in by_id
    ]
