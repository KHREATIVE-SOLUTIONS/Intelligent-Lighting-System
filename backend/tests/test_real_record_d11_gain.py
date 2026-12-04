"""Backlog #70: on a real record, D11 fires the same hits at -18 dB as at 0 dB after 30 s.

Opt in, like tests/test_real_record_cold_start.py: skipped unless the five CC BY
records are present ($LIS_REAL_TRACKS, else the nearest `.grok-team/tracks`
above the repository). The records are never in the repository. Each play is a
fresh boot of the real analyser and venue engine on the virtual clock (the
bench's `play`), the first 150 s of the record at 0 and -18 dB. By 30 s both
sends are learned (#69), so the rig renders alike and the flash ledger grants
alike.

D11's events are its hits and its pre-drop blackouts (a blackout whose drop
never confirms is no hit). They are compared with the bench's `compare_hits`:
the same kind within a quarter beat. Before #70 (docs/REAL_RECORD_BENCH.md)
none of the five records has a drop, yet D11 planned 2-6 blackouts per play
after 30 s, and on Electrodoodle only 2 of 9 events matched.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "look_bench"))

import real_record_bench as RRB  # noqa: E402

FOLDER = RRB.default_folder()
RECORDS = {p.stem: p for p in RRB.find_records(FOLDER)} if FOLDER is not None and FOLDER.is_dir() else {}
NAMES = ("Electrodoodle", "Exit the Premises", "Pixelland", "Raving Energy", "Rhinoceros")
SECONDS = 150.0
FROM_S = 30.0

needs_records = pytest.mark.skipif(
    not all(n in RECORDS for n in NAMES),
    reason="real records not present (set LIS_REAL_TRACKS to the folder holding the five CC BY records)",
)

# Records whose remaining difference was measured and explained, as strict
# xfails: if one starts to pass, the marker goes. D11's inputs reach it
# identical at both gains on every block with sound, except the programme level
# on Electrodoodle's quietest blocks, all far under the drop confirmation's line.
# docs/REAL_RECORD_BENCH.md, #70 limits.
KNOWN = {
    "Electrodoodle": (
        "#70 limit, the beat clock: it wanders between 80 and 120 BPM on this record and differently "
        "at each gain (6.4 beats apart by 60 s), so D11's bars are not the same bars (2 of 8 / 10 "
        "events on the same beat; before #70 2 of 9 / 10)."),
    "Pixelland": (
        "#70 limit, D11's bar placement: each block falls wholly in the bar of the frame that reads "
        "it, the gains' clocks can settle a few ms apart (#69), and on this record's slow climb one block "
        "tips the build watch's 3% rising edge, so it anchors a bar apart (blackouts for beats 184 "
        "and 188, and one for 216 at 0 dB only; 5 of 8 / 7 events on the same beat; before #70 8 of "
        "10 / 10, with 6 blackouts at each gain). Sharing blocks across the bar line fixed it but "
        "anchored the musical contracts' build a bar early, and was taken out."),
    "Exit the Premises": (
        "#70 limit, the beat clock's bar line: the engine clock's beat count is one beat apart "
        "between the gains from the start (133.99 / 132.99 at 60 s, 304.61 / 303.61 at 140 s; the "
        "hits' inputs differ only on the first 3 blocks, digital silence), so the bar line is on a "
        "different 1 and "
        "the one blackout D11 plans lands 2 beats apart (65 of 66 / 66 on the same beat; before #70 "
        "61 of 67 / 66)."),
    "Raving Energy": (
        "#70 limit, the flash ledger: D11's inputs are identical and the clocks within 0.01 beat, but "
        "the ledger grants against the rig's rendered levels, which differ by a few thousandths frame "
        "by frame (#69), and grants two more accents at -18 dB (76 of 76 / 78 on the same beat; "
        "before #70 70 of 75 / 77)."),
}


@pytest.fixture(scope="module")
def plays():
    cache = {}

    def get(name):
        if name not in cache:
            samples = RRB.decode(RECORDS[name], SECONDS)
            cache[name] = {g: asyncio.run(RRB.play(RRB.as_track(name, samples, g), g)) for g in RRB.GAINS_DB}
        return cache[name]

    return get


def _param(name):
    marks = [pytest.mark.xfail(strict=True, reason=KNOWN[name])] if name in KNOWN else []
    return pytest.param(name, id=name, marks=marks)


@needs_records
@pytest.mark.parametrize("name", [_param(n) for n in NAMES])
def test_d11_fires_the_same_hits_on_the_same_beats_at_both_gains_after_30_s(plays, name):
    p = plays(name)
    ref, quiet = p[0.0], p[-18.0]
    assert ref.t[-1] >= SECONDS - 1.0 and quiet.t[-1] >= SECONDS - 1.0
    for play in (ref, quiet):
        assert play.learned_at is not None and play.learned_at <= FROM_S, (name, play.gain_db, play.learned_at)
    res = RRB.compare_hits(ref, quiet, after_s=FROM_S)
    assert res["ref_count"] > 0, res                              # D11 is doing something to compare
    assert res["ref"] == res["other"], res                         # the same counts by kind
    assert not res["only_ref"] and not res["only_other"], res     # and each on the same beat
