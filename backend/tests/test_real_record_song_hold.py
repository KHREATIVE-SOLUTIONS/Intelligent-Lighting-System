"""Backlog #67: one real record is one song; two records back to back are two.

Opt in, like tests/test_real_record_bench.py: skipped unless the five CC BY
records are present ($LIS_REAL_TRACKS, else the nearest `.grok-team/tracks`
above the repository). The records are never in the repository. Each play is a
fresh boot of the real analyser and venue engine on the virtual clock (the
bench's `play`), and a song change is the engine's own `_on_song_change`.

Before #67 the engine called a new song inside one record in seven of these ten
plays, from the tempo tracker re-reading the record's pulse at half or 2:3
(Raving Energy, Rhinoceros, Electrodoodle) and from Pixelland's late move from
C major to B flat minor.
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

# The join: the first JOIN_S of the outgoing record, then the incoming one from
# its start, so 75 s of the incoming record are heard after the join: past the
# 30 s a new song is held for, so a second (false) call would show.
OUTGOING, INCOMING = "Pixelland", "Exit the Premises"
JOIN_S = 75.0
# The change must be called within this long of the outgoing record's end.
# Measured (#67): on the hard cut 32.2 s (0 dB) and 22.3 s (-18 dB) after the
# join, in live plays; with the crossfade 17 s (replayed analyser inputs, not
# a live play). These two records share a key (harmonic novelty peaks at 0.36), so
# the call is on tempo (115 -> 128), and the detector takes about 5 s once the
# analyser trusts the new tempo; the rest is the analyser withholding tempo
# for up to 20 s after the cut, longer at 0 dB than at -18 dB.
CALLED_WITHIN_S = 40.0

needs_records = pytest.mark.skipif(
    not all(n in RECORDS for n in NAMES),
    reason="real records not present (set LIS_REAL_TRACKS to the folder holding the five CC BY records)",
)


def _join(a: np.ndarray, b: np.ndarray, fade_s: float, rate: int) -> np.ndarray:
    """`a` then `b`; with a fade, an equal-power crossfade over `a`'s last `fade_s`."""
    n = int(round(fade_s * rate))
    if n <= 0:
        return np.concatenate([a, b]).astype(np.float32)
    x = np.linspace(0.0, np.pi / 2.0, n, dtype=np.float32)
    mid = a[-n:] * np.cos(x) + b[:n] * np.sin(x)
    return np.concatenate([a[:-n], mid, b[n:]]).astype(np.float32)


@needs_records
@pytest.mark.parametrize("name", NAMES)
def test_one_real_record_is_one_song_at_both_gains(name):
    samples = RRB.decode(RECORDS[name], SECONDS)
    for gain in RRB.GAINS_DB:
        p = asyncio.run(RRB.play(RRB.as_track(name, samples, gain), gain))
        assert p.t[-1] >= SECONDS - 1.0, (name, gain, p.t[-1])
        assert p.song_changes == [], (name, gain, p.song_changes)


@needs_records
@pytest.mark.parametrize("fade_s", [0.0, 4.0], ids=["hard_cut", "crossfade_4s"])
def test_two_real_records_back_to_back_are_one_song_change_at_the_join(fade_s):
    rate = RRB.sa.SAMPLE_RATE
    a = RRB.decode(RECORDS[OUTGOING], JOIN_S)
    b = RRB.decode(RECORDS[INCOMING], SECONDS - JOIN_S + fade_s)
    joined = _join(a, b, fade_s, rate)
    incoming_from = JOIN_S - fade_s
    for gain in RRB.GAINS_DB:
        p = asyncio.run(RRB.play(RRB.as_track("join", joined, gain), gain))
        assert p.t[-1] >= SECONDS - fade_s - 1.0, (gain, p.t[-1])
        assert len(p.song_changes) == 1, (fade_s, gain, p.song_changes)
        assert incoming_from < p.song_changes[0] <= JOIN_S + CALLED_WITHIN_S, (fade_s, gain, p.song_changes)
