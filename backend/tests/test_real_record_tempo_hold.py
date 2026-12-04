"""Backlog #68: the beat clock holds a real record's tempo.

Opt in, like tests/test_real_record_bench.py: skipped unless the five CC BY
records are present ($LIS_REAL_TRACKS, else the nearest `.grok-team/tracks`
above the repository). The records are never in the repository. Each play is a
fresh boot of the real analyser and venue engine on the virtual clock (the
bench's `play`), the first 150 s of the record at 0 and -18 dB.

Before #68 (docs/REAL_RECORD_BENCH.md, "What looks wrong" point 3) the clock
sat at 120 (3:2) on Electrodoodle, an 80 BPM record, and re-took its tempo
55-69 times; on Exit the Premises (128) it visited 160 and 108, 83 re-takes;
Raving Energy and Rhinoceros were held at half tempo for their first 12-30 s.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import numpy as np
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "look_bench"))

import real_record_bench as RRB  # noqa: E402

FOLDER = RRB.default_folder()
RECORDS = {p.stem: p for p in RRB.find_records(FOLDER)} if FOLDER is not None and FOLDER.is_dir() else {}
# Each record's tempo: the analyser's median over the play, which librosa's
# offline estimate agrees with to within 1% (docs/REAL_RECORD_BENCH.md).
TEMPO = {
    "Electrodoodle": 80.1,
    "Exit the Premises": 128.0,
    "Pixelland": 115.0,
    "Raving Energy": 121.9,
    "Rhinoceros": 126.0,
}
SECONDS = 150.0
# Judged from here: the analyser publishes at about 4 s, and a first level it
# got wrong is corrected within a few seconds more.
AFTER_S = 20.0
WITHIN = 0.04
# "Most of the play": the share of frames after AFTER_S the clock must hold
# within WITHIN of the record's tempo. Electrodoodle has a stretch (about
# 67-90 s) that the analyser's drum-aware tracker itself hears at 120, 3:2,
# and it is slow to come back from it (see the #68 section of the doc).
HELD_SHARE = 0.6
# Re-takes (the bench's: a frame-to-frame tempo change over 1.5%) in the play.
MAX_RETAKES = 10

needs_records = pytest.mark.skipif(
    not all(n in RECORDS for n in TEMPO),
    reason="real records not present (set LIS_REAL_TRACKS to the folder holding the five CC BY records)",
)


def held_share(p: RRB.Play, tempo: float) -> float:
    """Share of the frames after AFTER_S where the clock is locked within WITHIN of `tempo`."""
    after = p.t >= AFTER_S
    ok = p.locked & (np.abs(np.nan_to_num(p.clock_bpm) / tempo - 1.0) <= WITHIN)
    return float(ok[after].mean())


@needs_records
@pytest.mark.parametrize("name", list(TEMPO))
def test_the_beat_clock_holds_a_real_records_tempo_at_both_gains(name):
    samples = RRB.decode(RECORDS[name], SECONDS)
    for gain in RRB.GAINS_DB:
        p = asyncio.run(RRB.play(RRB.as_track(name, samples, gain), gain))
        assert p.t[-1] >= SECONDS - 1.0, (name, gain, p.t[-1])
        tempo = RRB.tempo_report(p)
        share = held_share(p, TEMPO[name])
        assert share >= HELD_SHARE, (name, gain, round(share, 3), tempo)
        assert tempo["tempo_retakes"] <= MAX_RETAKES, (name, gain, tempo)
