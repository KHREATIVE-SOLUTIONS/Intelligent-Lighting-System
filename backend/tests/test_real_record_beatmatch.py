"""Backlog #77: a beatmatched blend between two real records is one song change.

Opt in, like tests/test_real_record_song_hold.py: skipped unless the five CC BY
records are present ($LIS_REAL_TRACKS as their folder, or any value to opt in,
else the nearest `.grok-team/tracks` above the repository). The records are
never in the repository.

Each mix is built the way a DJ plays it: the outgoing record from its start; at
its beat nearest BLEND_FROM_S, the incoming record from its first beat, time
stretched to the outgoing tempo (librosa) and beat aligned, on an equal-power
crossfade of 16 or 32 bars (bars counted from that beat; the records'
downbeats are not known); then the incoming record alone for TAIL_S, past the
30 s a new song is held for, so a second (false) call would show. Each play is
a fresh boot of the real analyser and venue engine on the virtual clock (the
bench's `play`), and a song change is the engine's own `_on_song_change`.

The ask is one change, within 2 bars after the blend ends. Where the detector
calls late or not at all, the case is a strict xfail carrying the measured
numbers (docs/REAL_RECORD_BENCH.md, #77).
"""

from __future__ import annotations

import asyncio
import functools
import sys
from pathlib import Path
from typing import List, Tuple

import numpy as np
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "look_bench"))

import real_record_bench as RRB  # noqa: E402

FOLDER = RRB.default_folder()
RECORDS = {p.stem: p for p in RRB.find_records(FOLDER)} if FOLDER is not None and FOLDER.is_dir() else {}
NAMES = ("Electrodoodle", "Exit the Premises", "Pixelland", "Raving Energy", "Rhinoceros")

needs_records = pytest.mark.skipif(
    not all(n in RECORDS for n in NAMES),
    reason="real records not present (set LIS_REAL_TRACKS to the folder holding the five CC BY records)",
)


def test_mix_is_built_at_the_outgoing_tempo_on_an_equal_power_fade():
    """The mix builder on plain tones (always runs): powers sum to one over the fade."""
    rate = RRB.sa.SAMPLE_RATE
    a = np.ones(rate * 4, dtype=np.float32)
    b = np.ones(rate * 4, dtype=np.float32)
    mix = crossfade(a, b, start=rate, length=rate)
    assert np.allclose(mix[:rate], 1.0)
    x = np.linspace(0.0, np.pi / 2.0, rate, dtype=np.float32)
    assert np.allclose(mix[rate:2 * rate], np.cos(x) + np.sin(x))
    assert np.allclose(np.cos(x) ** 2 + np.sin(x) ** 2, 1.0, atol=1e-6)
    assert np.allclose(mix[2 * rate:], 1.0)

# The tempo each record is played at (the analyser's, docs/REAL_RECORD_BENCH.md).
TEMPO = {"Electrodoodle": 80.1, "Exit the Premises": 128.0, "Pixelland": 114.9,
         "Raving Energy": 121.9, "Rhinoceros": 126.1}
BLEND_FROM_S = 60.0
TAIL_S = 40.0
CALLED_WITHIN_BARS = 2.0


def crossfade(a: np.ndarray, b: np.ndarray, start: int, length: int) -> np.ndarray:
    """`a` until `start`, an equal-power fade into `b` over `length` samples, then `b`
    (`b`'s sample 0 is played at `start`)."""
    x = np.linspace(0.0, np.pi / 2.0, length, dtype=np.float32)
    out = np.empty(start + len(b), dtype=np.float32)
    out[:start] = a[:start]
    out[start:start + length] = a[start:start + length] * np.cos(x) + b[:length] * np.sin(x)
    out[start + length:] = b[length:]
    return out


@functools.lru_cache(maxsize=None)
def _record(name: str) -> np.ndarray:
    return RRB.decode(RECORDS[name], None)


@functools.lru_cache(maxsize=None)
def beatmatched_mix(outgoing: str, incoming: str, bars: int) -> Tuple[np.ndarray, float, float]:
    """The mix, the blend's start and its end in seconds."""
    import librosa

    rate = RRB.sa.SAMPLE_RATE
    a, b = _record(outgoing), _record(incoming)
    bpm = TEMPO[outgoing]
    ratio = bpm / TEMPO[incoming]
    if abs(ratio - 1.0) > 1e-3:
        b = librosa.effects.time_stretch(b, rate=ratio)
    _, a_beats = librosa.beat.beat_track(y=a[:int((BLEND_FROM_S + 10.0) * rate)], sr=rate,
                                         start_bpm=bpm, units="time")
    start_s = float(a_beats[np.argmin(np.abs(a_beats - BLEND_FROM_S))])
    _, b_beats = librosa.beat.beat_track(y=b[:30 * rate], sr=rate, start_bpm=bpm, units="time")
    b = b[int(round(float(b_beats[0]) * rate)):]
    bar_s = 240.0 / bpm
    length = int(round(bars * bar_s * rate))
    start = int(round(start_s * rate))
    end_s = start_s + bars * bar_s
    assert start + length <= len(a), (outgoing, bars)
    b = b[:int(round((bars * bar_s + TAIL_S) * rate))]
    return crossfade(a, b, start, length), start_s, end_s


@functools.lru_cache(maxsize=None)
def play_mix(outgoing: str, incoming: str, bars: int) -> List[Tuple[float, List[float]]]:
    """Song changes per gain, in bars from the blend's end."""
    mix, _, end_s = beatmatched_mix(outgoing, incoming, bars)
    bar_s = 240.0 / TEMPO[outgoing]
    out = []
    for gain in RRB.GAINS_DB:
        p = asyncio.run(RRB.play(RRB.as_track("mix", mix, gain), gain))
        assert p.t[-1] >= len(mix) / RRB.sa.SAMPLE_RATE - 1.0, (gain, p.t[-1])
        out.append((gain, [round((t - end_s) / bar_s, 1) for t in p.song_changes]))
    return out


def _xfail(reason: str):
    return pytest.mark.xfail(strict=True, reason=reason)


# Measured 4 Dec 2026, live plays, song changes in bars from the blend's end at
# 0 / -18 dB. Every case misses the ask; each marker says how.
_LATE = ("called once at both gains, but late: the 8 s window and the 3 s hold put the call "
         "after the blend, where the incoming record's sound has fully replaced the outgoing one")
_DOUBLE = ("two calls, from the paths before #77, not the beatmatch path: the tempo path at 60 -> 80 "
           "(Electrodoodle's analyser first reads 60, a 3:4 misread; 4:3 is not folded, #67), then "
           "the harmony path, whose profile restarted mid-blend, once the incoming record is alone")
_NO_MOVE = ("missed at both gains: sound and harmony never move together. These records share a key "
            "or a sound (offline: no 4-bar window over 4.0 dB and 0.45 at once), so the mix reads "
            "as one record")
CASES = [
    pytest.param("Electrodoodle", "Pixelland", 16, id="electrodoodle_pixelland_16",
                 marks=_xfail(f"{_DOUBLE}: -9.4, +4.9 / -9.7, +4.9")),
    pytest.param("Electrodoodle", "Pixelland", 32, id="electrodoodle_pixelland_32",
                 marks=_xfail(f"{_DOUBLE}: -22.7, +13.0 / +5.0")),
    pytest.param("Exit the Premises", "Raving Energy", 16, id="exit_raving_16",
                 marks=_xfail(f"{_LATE}: +4.2 / +4.7")),
    pytest.param("Exit the Premises", "Raving Energy", 32, id="exit_raving_32",
                 marks=_xfail(f"{_LATE}: +7.8 / +7.8")),
    pytest.param("Pixelland", "Exit the Premises", 16, id="pixelland_exit_16",
                 marks=_xfail(f"{_NO_MOVE}: none / none")),
    pytest.param("Raving Energy", "Rhinoceros", 16, id="raving_rhinoceros_16",
                 marks=_xfail(f"{_NO_MOVE}: none / none")),
    pytest.param("Rhinoceros", "Exit the Premises", 16, id="rhinoceros_exit_16",
                 marks=_xfail(f"{_NO_MOVE}: none / none")),
]


@needs_records
@pytest.mark.parametrize("outgoing, incoming, bars", CASES)
def test_a_beatmatched_blend_is_one_song_change_by_two_bars_after_it_ends(outgoing, incoming, bars):
    calls = play_mix(outgoing, incoming, bars)
    for gain, changes in calls:
        assert len(changes) == 1 and 0.0 <= changes[0] <= CALLED_WITHIN_BARS, calls


# What #77 does reach on a real pair, held so it cannot slip back: one change,
# after the blend, within this many bars (measured +4.2 to +7.8). Before #77 this
# pair read as one record at both gains (harmony novelty under 0.65, same tempo).
CALLED_BY_BARS = 10.0


@needs_records
@pytest.mark.parametrize("bars", [16, 32])
def test_exit_the_premises_into_raving_energy_is_one_song_change_after_the_blend(bars):
    calls = play_mix("Exit the Premises", "Raving Energy", bars)
    for gain, changes in calls:
        assert len(changes) == 1 and 0.0 <= changes[0] <= CALLED_BY_BARS, calls
