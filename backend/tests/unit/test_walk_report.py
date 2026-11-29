"""
Function walk report (services/fixture_test/walk_report.py)
===========================================================

The pure parts the handoff pack and the walk summary share: reading back the
patch a walk was taken on, one outcome per fixture, the summary line and the
stale marker. A malformed record never raises.
"""

from types import SimpleNamespace

from app.services.fixture_test import walk_report as wr
from app.services.fixture_test.function_walk import fixture_record
from app.services.fixture_test.setup_check import patch_signature


def _rf(id, address, mode_id=7, universe=0, name=None):
    return SimpleNamespace(id=id, name=name or f"Light {id}", universe=universe, dmx_address=address,
                           mode_id=mode_id, mode=SimpleNamespace(name="7ch") if mode_id else None, group_name="G")


def _rig(walks):
    return SimpleNamespace(id=1, name="Rig", function_walks=walks)


def _record(rf, *results, signature=None):
    answers = {f"s{i}": {"title": f"Step {i}", "result": r, "note": None} for i, r in enumerate(results)}
    return fixture_record("w", rf.name, signature or patch_signature(rf.universe, rf.dmx_address, rf.mode_id), answers)


def test_taken_on_reads_the_signature_back_and_never_raises():
    assert wr.taken_on("u2a101m7") == {"universe": 2, "dmx_address": 101, "mode_id": 7}
    assert wr.taken_on(patch_signature(None, None, None)) == {"universe": 0, "dmx_address": 0, "mode_id": 0}
    for bad in (None, "", "u1a2", "nonsense", 12, {"u": 1}):
        assert wr.taken_on(bad) is None


def test_one_outcome_per_fixture():
    assert wr.outcome([{"result": "pass"}, {"result": "fail"}, {"result": "skip"}]) == wr.OUTCOME_FAIL
    assert wr.outcome([{"result": "pass"}, {"result": "skip"}]) == wr.OUTCOME_PASS
    assert wr.outcome([{"result": "skip"}, {"result": "skip"}]) == wr.OUTCOME_SKIPPED
    assert wr.outcome([]) == wr.OUTCOME_SKIPPED


def test_the_summary_line_counts_walked_failed_not_walked_and_stale():
    a, b, c, d = _rf(1, 1), _rf(2, 11), _rf(3, 21), _rf(4, 31)
    assert wr.walk_summary(_rig(None), [a, b])["line"] == wr.NO_WALK_LINE
    assert wr.walk_summary(_rig({"9": "junk"}), [a, b])["line"] == wr.NO_WALK_LINE

    walks = {"1": _record(a, "pass"), "2": _record(b, "pass", "fail"),
             "3": _record(c, "fail", signature="u0a99m7")}
    summary = wr.walk_summary(_rig(walks), [d, c, b, a])

    assert summary["line"] == "Walked 2 of 4, 1 failed, 1 not walked, 1 stale (re-patched since the walk, walk again)."
    assert (summary["walked"], summary["failed_fixtures"], summary["not_walked"], summary["stale"]) == (2, 1, 1, 1)
    # Patch order, whatever order the rows came in.
    assert [f["fixture_id"] for f in summary["fixtures"]] == [1, 2, 3, 4]
    stale = summary["fixtures"][2]
    assert stale["stale"] and stale["outcome"] == wr.OUTCOME_FAIL and stale["failed"] == []
    assert stale["taken_on"] == {"universe": 0, "dmx_address": 99, "mode_id": 7, "mode": "7ch"}
    assert wr.taken_on_words(stale) == "universe 1 address 99, mode 7ch"
    assert wr.stale_words(stale).startswith("STALE: re-patched since the walk (now universe 1 address 21, mode 7ch)")
    assert wr.stale_words(summary["fixtures"][0]) == ""
    # Only current failures count, as readiness counts them.
    assert summary["with_failures"] == [2]


def test_a_stale_walk_in_another_mode_is_named_by_the_lookup_or_by_its_id():
    a = _rf(1, 1)
    walks = {"1": _record(a, "pass", signature="u0a1m12")}

    named = wr.walk_summary(_rig(walks), [a], {12: "16ch"})["fixtures"][0]
    unnamed = wr.walk_summary(_rig(walks), [a])["fixtures"][0]

    assert wr.taken_on_words(named) == "universe 1 address 1, mode 16ch"
    assert wr.taken_on_words(unnamed) == "universe 1 address 1, mode id 12 (not in the library now)"


def test_outcome_words_flatten_notes_and_count_skips():
    a = _rf(1, 1)
    answers = {"r": {"title": "Colour: Red", "result": "fail", "note": "came up\n  green"},
               "t": {"title": "Tilt", "result": "fail", "note": "  "}}
    walks = {"1": fixture_record("w", "x", patch_signature(0, 1, 7), answers)}
    f = wr.walk_summary(_rig(walks), [a])["fixtures"][0]
    assert wr.outcome_words(f) == "FAIL: Colour: Red (came up green), Tilt"

    walks = {"1": _record(a, "pass", "skip", "skip")}
    assert wr.outcome_words(wr.walk_summary(_rig(walks), [a])["fixtures"][0]) == "PASS (2 step(s) skipped)"
    walks = {"1": _record(a, "skip")}
    assert wr.outcome_words(wr.walk_summary(_rig(walks), [a])["fixtures"][0]) == "SKIPPED"
    assert wr.outcome_words(wr.walk_summary(_rig({}), [a])["fixtures"][0]) == "NOT WALKED"
