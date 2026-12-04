"""Backlog #69: at a -18 dB send a real record is as bright as at 0 dB from 30 s on.

Opt in, like tests/test_real_record_tempo_hold.py: skipped unless the five CC BY
records are present ($LIS_REAL_TRACKS, else the nearest `.grok-team/tracks`
above the repository). The records are never in the repository. Each play is a
fresh boot of the real analyser and venue engine on the virtual clock (the
bench's `play`), the first 150 s of the record at 0 and -18 dB.

Before #69 (docs/REAL_RECORD_BENCH.md, "What looks wrong" point 1) the send was
trusted only 60-90 s in, and after 30 s every record rendered 27-51% dimmer at
-18 dB than at 0 dB; the 10 s windows came within #63's tolerance from 80-120 s.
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
NAMES = ("Electrodoodle", "Exit the Premises", "Pixelland", "Raving Energy", "Rhinoceros")
SECONDS = 150.0
FROM_S = 30.0
# The send corrections, every analysis block from FROM_S: the fader's step apart.
STEP_DB = 18.0
STEP_TOL_DB = 0.1

needs_records = pytest.mark.skipif(
    not all(n in RECORDS for n in NAMES),
    reason="real records not present (set LIS_REAL_TRACKS to the folder holding the five CC BY records)",
)


@pytest.fixture(scope="module")
def plays():
    cache = {}

    def get(name):
        if name not in cache:
            samples = RRB.decode(RECORDS[name], SECONDS)
            cache[name] = {g: asyncio.run(RRB.play(RRB.as_track(name, samples, g), g)) for g in RRB.GAINS_DB}
        return cache[name]

    return get


@needs_records
@pytest.mark.parametrize("name", NAMES)
def test_the_level_is_the_faders_step_apart_from_30_s(plays, name):
    """Both sends taken by 30 s, and on every analysis block after it the
    corrections are 18 dB apart: the level the rig scales on is gain free."""
    p = plays(name)
    ref, quiet = p[0.0], p[-18.0]
    assert ref.t[-1] >= SECONDS - 1.0 and quiet.t[-1] >= SECONDS - 1.0
    for play in (ref, quiet):
        assert play.learned_at is not None and play.learned_at <= FROM_S, (name, play.gain_db, play.learned_at)
    k = min(len(ref.chunk_t), len(quiet.chunk_t))
    after = ref.chunk_t[:k] >= FROM_S
    gap = quiet.send_correction_db[:k][after] - ref.send_correction_db[:k][after]
    assert np.max(np.abs(gap - STEP_DB)) <= STEP_TOL_DB, (name, float(gap.min()), float(gap.max()))


BRIGHT = [
    pytest.param(name, id=name, marks=[pytest.mark.xfail(strict=True, reason=(
        "#69 limit: the level is gain free from 21.3 s (corrections exactly 18.00 dB apart), but D5 "
        "picks a different look timeline by gain on this record, the same before and after #69 "
        "(11 picks at 0 dB against 8 at -18 dB; chorus 28.6 against 28.1 s, a sine wave from 73.8 "
        "against 75.0 s), so -18 dB renders 4.6% brighter after 30 s (0.0531 against 0.0508; "
        "#63's tolerance is 3%). Before #69: 40.8% dimmer. See docs/REAL_RECORD_BENCH.md, #69."))]
                 if name == "Exit the Premises" else [])
    for name in NAMES
]


@needs_records
@pytest.mark.parametrize("name", BRIGHT)
def test_minus_18_db_is_as_bright_as_0_db_from_30_s(plays, name):
    """The rig: #63's tolerance on the mean from 30 s (the bench's own check)."""
    p = plays(name)
    res = RRB.compare_gains(p[0.0], p[-18.0], after_s=FROM_S)
    assert res["within_63_tolerance"], (name, res["ref_mean"], res["other_mean"], res["rel_diff"])
