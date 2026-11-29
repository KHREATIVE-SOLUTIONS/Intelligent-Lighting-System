"""
Re-match fixtures on a stand-in profile to a newly imported one
===============================================================

A venue import (MVR, GDTF, MA2, CSV) that cannot match a fixture type puts
the fixture on a stand-in profile whose model is the file's type name
(venue_import/apply.py _placeholder). After a real profile for that type is
imported from an OFL or GDTF file, `preview` finds those fixtures, in every
rig, whose type name matches the new profile (manufacturer and name, or name
alone; case, punctuation and spaces ignored) and proposes the mode whose
channel count equals the fixture's patched footprint.

`check_apply` refuses a batch whose new footprints would overlap another
fixture's addresses or run past 512; `apply` then moves `fixture_id` and
`mode_id` and drops the `unmatched_type` tag, and nothing else. Stand-in
profiles are left in the library.
"""

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from app.services.rig.patching_service import MAX_DMX_CHANNELS, NO_MODE_CHANNELS
from app.services.rig.readiness import is_unmatched, missing_type
from app.services.venue_import.apply import PLACEHOLDER_MANUFACTURER, TAG_UNMATCHED
from app.services.venue_import.matching import PLACEHOLDER_SOURCE


class RematchError(ValueError):
    """A batch that cannot be applied; the message names why."""


def norm(text: Optional[str]) -> str:
    """'Robe MegaPointe' and 'robe mega-pointe' both read 'robemegapointe'."""
    return re.sub(r"[^0-9a-z]+", "", (text or "").lower())


def is_stand_in(profile: Any) -> bool:
    return profile is not None and (
        getattr(profile, "source", None) == PLACEHOLDER_SOURCE
        or (getattr(profile, "manufacturer", "") or "").strip() == PLACEHOLDER_MANUFACTURER
    )


def profile_keys(profile: Any) -> set:
    """The names a venue file could have called this profile by."""
    model = norm(profile.model)
    keys = {model, norm(f"{profile.manufacturer or ''} {profile.model or ''}")}
    return {k for k in keys if k} if model else set()


def footprint(rf: Any) -> Optional[int]:
    """The channel count the fixture is patched with; None when it has no mode."""
    mode = getattr(rf, "mode", None)
    return int(mode.channel_count) if mode is not None and mode.channel_count else None


def _mode_dict(mode: Any) -> Dict[str, Any]:
    return {"id": mode.id, "name": mode.name, "channel_count": mode.channel_count}


def matches(profile: Any, rows: Iterable[Any]) -> List[Any]:
    """Rig fixtures on a stand-in (or tagged unmatched) whose type name is this profile's."""
    if is_stand_in(profile):
        return []
    keys = profile_keys(profile)
    return [
        rf for rf in rows
        if rf.fixture_id != profile.id and is_unmatched(rf) and norm(missing_type(rf)) in keys
    ]


def preview(profile: Any, modes: Sequence[Any], rows: Iterable[Any]) -> Dict[str, Any]:
    """The fixtures that would move to `profile`, each with its proposed mode or candidates."""
    modes = sorted(modes, key=lambda m: m.id or 0)
    out = []
    for rf in matches(profile, rows):
        size = footprint(rf)
        fits = [m for m in modes if size is not None and m.channel_count == size]
        proposed = fits[0] if len(fits) == 1 else None
        if proposed is not None:
            reason = None
        elif not fits and size is None:
            reason = "The fixture has no patched footprint; pick a mode."
        elif not fits:
            reason = f"No mode has {size} channels; pick one (the address span changes)."
        else:
            reason = f"{len(fits)} modes have {size} channels; pick one."
        current = rf.fixture
        out.append({
            "id": rf.id,
            "name": (rf.name or "").strip() or f"Fixture {rf.id}",
            "rig_id": rf.rig_id,
            "rig_name": getattr(getattr(rf, "rig", None), "name", None),
            "universe": rf.universe or 0,
            "dmx_address": rf.dmx_address,
            "footprint": size,
            "type_name": missing_type(rf),
            "current_profile": {
                "id": rf.fixture_id,
                "manufacturer": getattr(current, "manufacturer", None),
                "model": getattr(current, "model", None),
                "stand_in": is_stand_in(current),
            },
            "proposed_mode_id": proposed.id if proposed is not None else None,
            "candidate_modes": [_mode_dict(m) for m in (fits if len(fits) > 1 else ([] if proposed else modes))],
            "reason": reason,
        })
    return {
        "profile": {"id": profile.id, "manufacturer": profile.manufacturer, "model": profile.model},
        "modes": [_mode_dict(m) for m in modes],
        "fixtures": out,
        "fixture_count": len(out),
    }


def check_apply(
    profile: Any,
    modes: Sequence[Any],
    rows: Sequence[Any],
    moves: Dict[int, int],
) -> List[Tuple[Any, Any]]:
    """(rig fixture, new mode) for each move, or RematchError naming the first problem.

    `rows` are every fixture of the rigs involved (for the overlap check);
    `moves` maps rig fixture id -> mode id. Reads only.
    """
    if not moves:
        raise RematchError("No fixtures were chosen to move.")
    by_mode = {m.id: m for m in modes}
    eligible = {rf.id: rf for rf in matches(profile, rows)}
    planned: List[Tuple[Any, Any]] = []
    for rf_id, mode_id in moves.items():
        rf = eligible.get(rf_id)
        if rf is None:
            raise RematchError(f"Fixture {rf_id} is not on a stand-in profile matching {profile.manufacturer} {profile.model}.")
        mode = by_mode.get(mode_id)
        if mode is None:
            raise RematchError(f"Mode {mode_id} is not a mode of {profile.manufacturer} {profile.model}.")
        planned.append((rf, mode))

    new_size = {rf.id: int(mode.channel_count) for rf, mode in planned}
    spans = []
    for rf in rows:
        size = new_size.get(rf.id) or footprint(rf) or NO_MODE_CHANNELS
        spans.append((rf, rf.universe or 0, rf.dmx_address, rf.dmx_address + size - 1))
    label = lambda rf: (rf.name or "").strip() or f"Fixture {rf.id}"  # noqa: E731
    for rf, mode in planned:
        start, end = rf.dmx_address, rf.dmx_address + int(mode.channel_count) - 1
        universe = rf.universe or 0
        if end > MAX_DMX_CHANNELS:
            raise RematchError(
                f"{label(rf)} in {mode.name} ({mode.channel_count} ch) at {universe}.{start} would run past channel 512."
            )
        for other, o_uni, o_start, o_end in spans:
            if other.id == rf.id or other.rig_id != rf.rig_id or o_uni != universe:
                continue
            if start <= o_end and o_start <= end:
                raise RematchError(
                    f"{label(rf)} in {mode.name} ({mode.channel_count} ch) would span {universe}.{start}-{end}, "
                    f"overlapping {label(other)} at {o_uni}.{o_start}-{o_end}."
                )
    return planned


def apply(profile: Any, planned: Sequence[Tuple[Any, Any]]) -> List[Dict[str, Any]]:
    """Move each planned fixture; keeps address, universe, position, rotation, group and other tags."""
    moved = []
    for rf, mode in planned:
        old = rf.fixture_id
        rf.fixture_id = profile.id
        rf.mode_id = mode.id
        tags = list(rf.tags or [])
        if TAG_UNMATCHED in tags:
            rf.tags = [t for t in tags if t != TAG_UNMATCHED]
        moved.append({
            "id": rf.id, "name": (rf.name or "").strip() or f"Fixture {rf.id}",
            "from_profile_id": old, "mode_id": mode.id, "mode_name": mode.name,
            "channel_count": mode.channel_count,
        })
    return moved
