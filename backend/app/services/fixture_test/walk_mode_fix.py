"""
Check DMX mode: which other mode would explain a failed function walk
====================================================================

A function that fails on the walk most often means the unit is set to a
different DMX mode than the patch: the console sends red on channel 2 and the
unit reads its red on channel 3, or the unit takes more channels than the
patch gives it and the next fixture's start lands in the middle of it.

For one fixture this ranks the profile's other modes by how well each would
explain what failed, with a one-line plain reason, and plans the change to
one of them (old and new mode, footprint, and every address collision the
new footprint would make). It never changes anything: the endpoint writes,
only after the operator picks a mode and confirms, and refuses a change that
would collide.

    failed = failed_functions(record, signature)    # what the saved walk says failed
    ranked = rank_modes(rf, modes, rows, failed)    # read-only
    plan   = plan_change(rf, mode, rows)            # read-only

Pure: reads the rows and modes it is given, writes nothing.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services.fixture_test import function_walk as fw
from app.services.rig.patching_service import PatchingService, fixture_rows
from app.services.rig.programming_audit import build_programming_audit

# The channel types each walk function is driven by.
FUNCTION_CHANNELS: Dict[str, Tuple[str, ...]] = {
    fw.F_INTENSITY: ("dimmer",),
    fw.F_COLOUR: ("red", "green", "blue", "white", "amber", "lime", "uv", "cyan", "magenta", "yellow"),
    fw.F_COLOUR_WHEEL: ("color_wheel",),
    fw.F_SHUTTER: ("shutter",),
    fw.F_STROBE: ("strobe", "shutter"),
    fw.F_PAN: ("pan",),
    fw.F_TILT: ("tilt",),
    fw.F_GOBO: ("gobo", "gobo2"),
    fw.F_ZOOM: ("zoom",),
    fw.F_FOCUS: ("focus",),
}
FUNCTION_WORDS: Dict[str, str] = {
    fw.F_INTENSITY: "intensity", fw.F_COLOUR: "colour", fw.F_COLOUR_WHEEL: "colour wheel",
    fw.F_SHUTTER: "shutter", fw.F_STROBE: "strobe", fw.F_PAN: "pan", fw.F_TILT: "tilt",
    fw.F_GOBO: "gobo", fw.F_ZOOM: "zoom", fw.F_FOCUS: "focus",
}

# How much each kind of evidence counts. A failed function whose channels sit
# elsewhere in a mode is the classic wrong-mode symptom; a footprint that fits
# the patch where the present one does not is next.
SCORE_MOVED = 4
SCORE_FITS_WHERE_OVERLAPS = 3
SCORE_FILLS_GAP = 2
SCORE_MISSING = 2
SCORE_DIFFERENT_COUNT = 1

LIKELY = "likely"
POSSIBLE = "possible"
UNLIKELY = "unlikely"


def _attr(channel: Any, name: str, default: Any = None) -> Any:
    if isinstance(channel, dict):
        return channel.get(name, default)
    return getattr(channel, name, default)


def _ctype(channel: Any) -> str:
    value = _attr(channel, "channel_type", "other")
    return str(getattr(value, "value", value) or "other")


def layout(channels: Sequence[Any]) -> Dict[str, int]:
    """channel type -> its first coarse channel number (counted from 1), for one mode."""
    out: Dict[str, int] = {}
    for channel in channels or ():
        if _attr(channel, "is_fine", False):
            continue
        number = int(_attr(channel, "channel_number", 0) or 0)
        ctype = _ctype(channel)
        if number > 0 and (ctype not in out or number < out[ctype]):
            out[ctype] = number
    return out


def failed_functions(record: Any, signature: str) -> List[Dict[str, str]]:
    """The functions this saved walk says failed, if it is about the patch as it is now.

    One entry per function, with the step titles that failed: [{function, titles}].
    """
    if not isinstance(record, dict) or record.get("signature") != signature:
        return []
    results = record.get("results")
    if not isinstance(results, dict):
        return []
    by_function: Dict[str, List[str]] = {}
    for key, value in results.items():
        if isinstance(value, dict) and value.get("result") == fw.RESULT_FAIL:
            function = str(value.get("function") or key.split("_")[0])
            by_function.setdefault(function, []).append(str(value.get("title") or key))
    return [{"function": f, "titles": t} for f, t in by_function.items()]


def _label(rf: Any) -> str:
    return rf.name or f"Light at address {rf.dmx_address}"


def address_label(universe: int, address: int) -> str:
    """ "1.001": universe counted from 1, as the readiness checks name it."""
    return f"{int(universe) + 1}.{int(address):03d}"


def footprint_label(universe: int, address: int, count: int) -> str:
    end = int(address) + max(1, int(count)) - 1
    return f"{address_label(universe, address)}-{end:03d}"


def _next_fixture(rf: Any, data: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The fixture that starts next after this one in its universe, if any."""
    universe, address = int(rf.universe or 0), int(rf.dmx_address or 0)
    after = [d for d in data if d["id"] != rf.id and int(d["universe"]) == universe
             and d["dmx_address"] and int(d["dmx_address"]) > address]
    return min(after, key=lambda d: (int(d["dmx_address"]), int(d["id"]))) if after else None


def collisions(rf: Any, channel_count: int, rows: Sequence[Any], *,
               universe: Optional[int] = None, address: Optional[int] = None) -> List[Dict[str, Any]]:
    """Every overlap, or run past channel 512, this fixture would be part of with this footprint.

    The rule the readiness addresses check uses (find_conflicts and the audit's
    1-512 range), with only this fixture's footprint changed, and, when
    `universe` or `address` is given, its start moved there (Find address).
    """
    data = [dict(d) for d in fixture_rows(rows)]
    for d in data:
        if d["id"] == rf.id:
            d["channel_count"] = int(channel_count)
            d["has_mode"] = True
            if universe is not None:
                d["universe"] = int(universe)
            if address is not None:
                d["dmx_address"] = int(address)
    names = {d["id"]: d["name"] or f"Fixture {d['id']}" for d in data}
    out: List[Dict[str, Any]] = []
    for c in PatchingService.find_conflicts(data):
        a, b = c["fixture_a_id"], c["fixture_b_id"]
        if rf.id in (a, b):
            other = b if a == rf.id else a
            out.append({"kind": "overlap", "fixture_ids": [a, b], "names": [names[a], names[b]],
                        "message": f"{names[rf.id]} would overlap {names[other]}."})
    for row in build_programming_audit(data)["patch_report"]:
        if row["fixture_id"] == rf.id and not row["range_ok"]:
            out.append({"kind": "past_end", "fixture_ids": [rf.id], "names": [names[rf.id]],
                        "message": f"{names[rf.id]} would run past channel 512."})
    return out


def _mode_entry(mode: Any) -> Dict[str, Any]:
    return {"id": mode.id, "name": mode.name, "channel_count": int(mode.channel_count)}


def _function_evidence(function: str, current: Dict[str, int],
                       candidate: Dict[str, int]) -> Optional[Tuple[int, str]]:
    """Whether this mode would explain the failed function: its channels moved, or it has none."""
    types = FUNCTION_CHANNELS.get(function, ())
    words = FUNCTION_WORDS.get(function, function)
    patched = [t for t in types if t in current]
    if not patched:
        return None
    moved = [t for t in patched if t in candidate and candidate[t] != current[t]]
    if moved:
        t = moved[0]
        return SCORE_MOVED, (f"{words.capitalize()} failed, and in this mode the {t.replace('_', ' ')} channel "
                             f"is channel {candidate[t]}, not {current[t]}.")
    if not any(t in candidate for t in patched):
        return SCORE_MISSING, (f"{words.capitalize()} failed, and this mode has no {words} channel, "
                               f"so a unit set to it would not do {words}.")
    return None


def rank_modes(rf: Any, modes: Sequence[Any], rows: Sequence[Any],
               failed: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """The profile's other modes, most likely to explain the failure first, each with one plain reason.

    `modes`: the profile's FixtureModes with channels loaded. `failed`: from
    failed_functions. A mode whose footprint would overlap another fixture or
    run past 512 is listed last, marked `collides`, whatever its score: it
    cannot be applied as the patch stands.
    """
    current = getattr(rf, "mode", None)
    current_layout = layout(current.channels) if current is not None else {}
    current_count = int(current.channel_count) if current is not None else None
    data = fixture_rows(rows)
    nxt = _next_fixture(rf, data)
    gap = int(nxt["dmx_address"]) - int(rf.dmx_address) if nxt else None
    overlaps_now = gap is not None and current_count is not None and current_count > gap

    candidates: List[Dict[str, Any]] = []
    for mode in modes:
        if current is not None and mode.id == current.id:
            continue
        count = int(mode.channel_count)
        evidence: List[Tuple[int, str]] = []
        cand_layout = layout(mode.channels)
        for f in failed:
            found = _function_evidence(f["function"], current_layout, cand_layout)
            if found:
                evidence.append(found)
        if gap is not None and count <= gap:
            if overlaps_now:
                evidence.append((SCORE_FITS_WHERE_OVERLAPS, (
                    f"The patched {current_count} channels run into {nxt['name'] or 'the next fixture'} "
                    f"at {address_label(nxt['universe'], nxt['dmx_address'])}; this mode's {count} fit.")))
            if count == gap and count != current_count:
                evidence.append((SCORE_FILLS_GAP, (
                    f"Its {count} channels fill the gap to the next fixture exactly.")))
        if current_count is not None and count != current_count:
            evidence.append((SCORE_DIFFERENT_COUNT, (
                f"It uses {count} channels, not {current_count}, so every channel after the change shifts.")))
        clashes = collisions(rf, count, rows)
        score = sum(s for s, _ in evidence)
        evidence.sort(key=lambda e: -e[0])
        if clashes:
            reason = f"Would collide: {clashes[0]['message']}"
        elif evidence:
            reason = evidence[0][1]
        else:
            reason = "Same channel layout for what failed, so it would not explain the failure."
        candidates.append({
            **_mode_entry(mode),
            "score": score,
            "likelihood": LIKELY if score >= SCORE_MOVED else POSSIBLE if score >= SCORE_MISSING else UNLIKELY,
            "reason": reason,
            "evidence": [text for _, text in evidence],
            "collides": bool(clashes),
            "collisions": clashes,
            "footprint": footprint_label(rf.universe or 0, rf.dmx_address or 1, count),
        })
    candidates.sort(key=lambda c: (c["collides"], -c["score"],
                                   abs(c["channel_count"] - (current_count or 0)), c["id"]))
    if not candidates:
        message = ("This profile has no other DMX mode, so the mode is not the cause. "
                   "Check the address and the DMX line to this light.")
    elif not failed:
        message = "No failed function on record for this patch, so the modes are ranked by footprint only."
    else:
        message = "Pick the mode the unit is actually set to (check its display), then confirm."
    return {
        "fixture_id": rf.id,
        "label": _label(rf),
        "universe": rf.universe or 0,
        "dmx_address": rf.dmx_address,
        "current": _mode_entry(current) if current is not None else None,
        "failed": list(failed),
        "next_fixture": ({"id": nxt["id"], "name": nxt["name"],
                          "address": address_label(nxt["universe"], nxt["dmx_address"])} if nxt else None),
        "candidates": candidates,
        "message": message,
    }


def plan_change(rf: Any, mode: Any, rows: Sequence[Any]) -> Dict[str, Any]:
    """Changing this fixture to `mode`: old and new mode and footprint, and the collisions it would make."""
    current = getattr(rf, "mode", None)
    universe, address = rf.universe or 0, rf.dmx_address or 1
    count = int(mode.channel_count)
    clashes = collisions(rf, count, rows)
    before = _mode_entry(current) if current is not None else None
    return {
        "fixture_id": rf.id,
        "label": _label(rf),
        "universe": universe,
        "dmx_address": rf.dmx_address,
        "before": ({**before, "footprint": footprint_label(universe, address, before["channel_count"])}
                   if before else None),
        "after": {**_mode_entry(mode), "footprint": footprint_label(universe, address, count)},
        "collisions": clashes,
        "refused": bool(clashes),
    }
