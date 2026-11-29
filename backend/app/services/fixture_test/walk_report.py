"""
Function walk report
====================

What the saved function walk results (`rigs.function_walks`) say about every
fixture in a rig, read only. The function walk summary route, its CSV and the
venue handoff pack (README.txt, function-walk.md, function-walk.csv and the
printable patch sheet) all read `walk_summary()`, so they agree.

Per fixture: its last walk's answer for each step, the patch it was walked on
(universe, address and mode, read back from the record's signature), when, and
whether that walk still counts. A walk taken at another address or mode is
stale: the same rule readiness uses (`setup_check.patch_signature`). A stale
walk is shown, marked, and never counted as walked or failed.

Outcome per fixture: "no response" if the light was marked as not responding
at all (wrong address, no DMX, no power), else "fail" if any step failed, else
"pass" if any step passed (skipped steps alongside are counted and named), else
"skipped" (every step skipped), or "not walked" when no walk is saved for it.
No response is its own outcome, counted on its own and never as a fail: no
function was seen to be wrong, the light was not seen at all. A record saved
before no response existed simply has no such step.

Universes in the summary are the rig's own (counted from 0), as the walk route
gives them; the handoff pack adds 1, as the rest of the pack does.
"""

import csv
import io
import re
from typing import Any, Dict, List, Optional, Sequence

from app.services.fixture_test.function_walk import (
    RESULT_FAIL,
    RESULT_NO_RESPONSE,
    RESULT_PASS,
    RESULT_SKIP,
    RESULTS,
    current_failures,
    no_response_step,
)
from app.services.fixture_test.setup_check import patch_signature

SUMMARY_NOT_WALKED = "not walked"

OUTCOME_PASS = "pass"
OUTCOME_FAIL = "fail"
OUTCOME_SKIPPED = "skipped"
OUTCOME_NO_RESPONSE = "no response"
OUTCOME_NOT_WALKED = SUMMARY_NOT_WALKED

# How a step's answer reads in the CSVs: "no response" in words, like the outcome.
RESULT_WORDS = {RESULT_NO_RESPONSE: OUTCOME_NO_RESPONSE}


def result_words(result: Any) -> Any:
    return RESULT_WORDS.get(result, result)

NO_WALK_LINE = "No function walk was done on this rig."

_SIGNATURE = re.compile(r"^u(\d+)a(\d+)m(\d+)$")


def _label(rf: Any) -> str:
    return rf.name or f"Light at address {rf.dmx_address}"


def in_patch_order(rows: Sequence[Any]) -> List[Any]:
    """Universe, then address, then row id."""
    return sorted(rows, key=lambda rf: (rf.universe or 0, rf.dmx_address or 0, rf.id or 0))


def taken_on(signature: Any) -> Optional[Dict[str, int]]:
    """The universe (from 0), address and mode id a walk was given on, or None if not recorded."""
    match = _SIGNATURE.match(signature) if isinstance(signature, str) else None
    if not match:
        return None
    universe, address, mode_id = (int(g) for g in match.groups())
    return {"universe": universe, "dmx_address": address, "mode_id": mode_id}


def outcome(steps: Sequence[Dict[str, Any]]) -> str:
    results = {s.get("result") for s in steps}
    if RESULT_NO_RESPONSE in results:
        return OUTCOME_NO_RESPONSE
    if RESULT_FAIL in results:
        return OUTCOME_FAIL
    if RESULT_PASS in results:
        return OUTCOME_PASS
    return OUTCOME_SKIPPED


def _mode_name(mode_id: int, rf: Any, mode_names: Optional[Dict[int, str]]) -> Optional[str]:
    if not mode_id:
        return None
    if mode_id == rf.mode_id and rf.mode is not None:
        return rf.mode.name
    return (mode_names or {}).get(mode_id)


def walk_summary(rig: Any, rows: Sequence[Any], mode_names: Optional[Dict[int, str]] = None) -> Dict[str, Any]:
    """Every fixture in patch order, with each saved step's answer and note.

    `mode_names` (mode id to name) names the mode a stale walk was taken in
    when it is not the fixture's mode now; without it that mode goes by its id.
    """
    walks = rig.function_walks if isinstance(rig.function_walks, dict) else {}
    totals = {r: 0 for r in RESULTS}
    fixtures = []
    for rf in in_patch_order(rows):
        record = walks.get(str(rf.id))
        signature = patch_signature(rf.universe, rf.dmx_address, rf.mode_id)
        entry: Dict[str, Any] = {
            "fixture_id": rf.id, "label": _label(rf), "universe": rf.universe or 0,
            "dmx_address": rf.dmx_address, "mode": rf.mode.name if rf.mode else None,
            "group": rf.group_name, "walked": False, "walked_at": None, "current": False,
            "steps": [], "counts": {r: 0 for r in RESULTS}, "failed": [],
            "outcome": OUTCOME_NOT_WALKED, "stale": False, "taken_on": None,
            "failed_steps": [], "skipped_steps": 0, "no_response": None,
        }
        if isinstance(record, dict) and isinstance(record.get("results"), dict):
            current = record.get("signature") == signature
            steps = []
            for key, value in record["results"].items():
                if not isinstance(value, dict):
                    continue
                result = value.get("result")
                steps.append({"key": key, "function": value.get("function"),
                              "title": value.get("title") or key, "result": result,
                              "note": value.get("note")})
                if current and result in entry["counts"]:
                    entry["counts"][result] += 1
                    totals[result] += 1
            where = taken_on(record.get("signature"))
            if where is not None:
                where["mode"] = _mode_name(where["mode_id"], rf, mode_names)
            entry.update(
                walked=True, walked_at=record.get("walked_at"), current=current,
                steps=steps, failed=current_failures(record, signature),
                outcome=outcome(steps), stale=not current, taken_on=where,
                # What the walk said, current or not: a stale failure is still shown, marked stale.
                failed_steps=[{"title": s["title"], "note": s["note"]} for s in steps if s["result"] == RESULT_FAIL],
                skipped_steps=sum(1 for s in steps if s["result"] == RESULT_SKIP),
                # The step it was marked on and the note ({key, title, note}), current or not.
                no_response=no_response_step(record["results"]),
            )
        fixtures.append(entry)
    current_walks = [f for f in fixtures if f["walked"] and f["current"]]
    gone = [f["fixture_id"] for f in current_walks if f["outcome"] == OUTCOME_NO_RESPONSE]
    return {
        "rig_id": rig.id, "rig_name": rig.name, "fixtures": fixtures, "counts": totals,
        "walked": len(current_walks),
        "with_failures": [f["fixture_id"] for f in fixtures if f["failed"]],
        "total": len(fixtures),
        "failed_fixtures": sum(1 for f in current_walks if f["outcome"] == OUTCOME_FAIL),
        "no_response": len(gone),
        "no_response_fixtures": gone,
        "not_walked": sum(1 for f in fixtures if not f["walked"]),
        "stale": sum(1 for f in fixtures if f["stale"]),
        "line": summary_line(fixtures),
    }


def summary_line(fixtures: Sequence[Dict[str, Any]]) -> str:
    """"Walked X of Y, N failed, M no response, K not walked", and how many are stale; or that no walk was done.

    X, N and M count only walks that still count. A light that did not respond
    was walked (someone looked for it), so it is in X, and in M, never in N.
    """
    if not any(f["walked"] for f in fixtures):
        return NO_WALK_LINE
    walked = [f for f in fixtures if f["walked"] and f["current"]]
    failed = sum(1 for f in walked if f["outcome"] == OUTCOME_FAIL)
    gone = sum(1 for f in walked if f["outcome"] == OUTCOME_NO_RESPONSE)
    not_walked = sum(1 for f in fixtures if not f["walked"])
    stale = sum(1 for f in fixtures if f["stale"])
    line = (f"Walked {len(walked)} of {len(fixtures)}, {failed} failed, {gone} no response, "
            f"{not_walked} not walked")
    if stale:
        line += f", {stale} stale (re-patched since the walk, walk again)"
    return line + "."


def _cell(value: Any) -> str:
    """A CSV cell a spreadsheet will show as text, never run as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def summary_csv(summary: Dict[str, Any]) -> str:
    """One row per fixture per step: GET .../function-walk/summary.csv."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(["Fixture", "Group", "Universe", "Address", "Mode", "Walked at",
                     "Patch unchanged since walk", "Step", "Result", "Note"])
    for f in summary["fixtures"]:
        head = [f["label"], f["group"], f["universe"], f["dmx_address"], f["mode"],
                f["walked_at"], ("yes" if f["current"] else "no") if f["walked"] else ""]
        if not f["steps"]:
            writer.writerow([_cell(v) for v in head + ["", SUMMARY_NOT_WALKED, ""]])
            continue
        for step in f["steps"]:
            writer.writerow([_cell(v) for v in head + [step["title"], result_words(step["result"]), step["note"]]])
    return out.getvalue()


# ---------------------------------------------------------------------------
# In words, for the handoff pack (universes counted from 1)
# ---------------------------------------------------------------------------


def one_line(text: Any) -> str:
    """Operator text on one line."""
    return " ".join(str(text or "").split())


def outcome_words(f: Dict[str, Any]) -> str:
    """PASS, FAIL: what failed (with notes), NO RESPONSE (with the note), SKIPPED or NOT WALKED."""
    if f["outcome"] == OUTCOME_NO_RESPONSE:
        gone = f.get("no_response") or {}
        note = one_line(gone.get("note"))
        return ("NO RESPONSE: the light did not respond at all; find its address, then check its DMX mode"
                + (f" ({note})" if note else ""))
    if f["outcome"] == OUTCOME_FAIL:
        failed = ", ".join(
            one_line(s["title"]) + (f" ({one_line(s['note'])})" if one_line(s["note"]) else "")
            for s in f["failed_steps"]
        )
        return f"FAIL: {failed}"
    if f["outcome"] == OUTCOME_PASS:
        skipped = f["skipped_steps"]
        return "PASS" + (f" ({skipped} step(s) skipped)" if skipped else "")
    return f["outcome"].upper()


def patch_words(universe: int, address: Any, mode: Optional[str], mode_id: Optional[int] = None) -> str:
    """'universe 1 address 21, mode 7ch', universe counted from 1."""
    if mode:
        named = f"mode {mode}"
    elif mode_id:
        named = f"mode id {mode_id} (not in the library now)"
    else:
        named = "no mode"
    return f"universe {universe + 1} address {address}, {named}"


def taken_on_words(f: Dict[str, Any]) -> str:
    where = f["taken_on"]
    if where is None:
        return "patch not recorded"
    return patch_words(where["universe"], where["dmx_address"], where.get("mode"), where.get("mode_id"))


def stale_words(f: Dict[str, Any]) -> str:
    """The stale marker: empty when the walk still counts."""
    if not f["stale"]:
        return ""
    return (f"STALE: re-patched since the walk (now {patch_words(f['universe'], f['dmx_address'], f['mode'])}); "
            "this result does not count, walk it again")
