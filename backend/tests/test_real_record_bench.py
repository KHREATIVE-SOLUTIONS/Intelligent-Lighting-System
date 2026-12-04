"""Backlog #66: the real-record look bench (scripts/look_bench/real_record_bench.py).

Two parts:

* The report code, on hand-built signals with known answers. Always runs, in
  well under a second.
* Real records, opt in: skipped unless the records folder exists ($LIS_REAL_TRACKS,
  else the nearest `.grok-team/tracks` above the repository). The records are
  never in the repository. One record is played at 0 dB and at -18 dB through
  the real analyser and the venue engine on the virtual clock.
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

FPS = 60.0


# ---------------------------------------------------------------------------
# The report code, on a hand-built play
# ---------------------------------------------------------------------------


def _synthetic_play(gain_db: float = 0.0, scale: float = 1.0, seconds: float = 40.0,
                    bpm: float = 120.0, lock_at: float = 2.0) -> RRB.Play:
    """Four fixtures running a one-beat chase on a clock locked at `lock_at`.

    Fixture k is at `scale` on beats where beat % 4 == k, else exactly 0. The
    section is verse for the first half and drop for the second.
    """
    t = np.arange(1, int(seconds * FPS) + 1) / FPS
    beats = t * bpm / 60.0
    locked = t >= lock_at
    level = np.zeros((len(t), 4))
    on = np.floor(beats).astype(int) % 4
    level[np.arange(len(t)), on] = scale
    level[~locked] = 0.0
    sections = ["verse" if x < seconds / 2 else "drop" for x in t]
    fids = ["a", "b", "c", "d"]
    chase_off = [(int(i), tuple(f for k, f in enumerate(fids) if k != on[i]),
                  tuple(f for k, f in enumerate(fids) if k != on[i]), 1.0) for i in np.flatnonzero(locked)]
    d5 = ["chase, 1 beat a step" if x else "" for x in locked]
    chunk_t = np.arange(0.0, seconds, 2048 / 44100.0)
    return RRB.Play(
        track="synthetic", gain_db=gain_db, t=t, level=level, fids=fids, sections=sections,
        locked=locked, clock_bpm=np.where(locked, bpm, np.nan), clock_beats=beats,
        d5=d5, d5_effect=["chase" if x else "" for x in locked],
        hits=[(20.5, "drop"), (24.0, "accent")], chase_off=chase_off,
        chunk_t=chunk_t, analyser_bpm=np.full(len(chunk_t), bpm),
        send_learned=chunk_t >= 12.0, send_correction_db=np.full(len(chunk_t), -3.0),
    )


def test_the_report_reads_a_hand_built_play_exactly():
    r = RRB.report(_synthetic_play())
    tempo = r["tempo"]
    assert tempo["lock_s"] == pytest.approx(2.0, abs=1.0 / FPS)
    assert tempo["bpm_median"] == 120.0 and tempo["bpm_steady_share"] == 1.0
    assert tempo["tempo_retakes"] == 0 and tempo["lock_losses"] == 0
    assert tempo["bpm_every_10s"][0] == [10, 120.0]
    # One entry into drop, at the half way point.
    assert r["sections"]["drops_at_s"] == [pytest.approx(20.0, abs=1.0 / FPS)]
    # One of four fixtures lit at a time after the lock.
    per = r["sections"]["intensity_by_section"]
    assert per["drop"]["mean"] == 0.25 and per["drop"]["p95"] == 0.25
    assert r["d5"]["picks"] == 1 and r["d5"]["switches"] == 0 and r["d5"]["first_pick_s"] == pytest.approx(2.0, abs=0.1)
    assert r["d11"]["count"] == 2 and r["d11"]["by_kind"] == {"drop": 1, "accent": 1}
    off = r["off_fixtures"]
    assert off["layer_zero_share"] == 1.0 and off["wire_zero_share"] == 1.0
    assert off["chase_frames_with_off"] == off["wire_frames"] > 0
    beats = r["beats"]
    # Two fixtures swap on every beat, except the first after the lock (dark to one lit).
    assert beats["beats_with_change_share"] == 1.0
    assert beats["fixtures_changing_per_beat"] == pytest.approx(2.0 - 1.0 / beats["beats"], abs=0.005)
    assert beats["control_share"] == 0.0
    assert r["send"]["learned_at_s"] == pytest.approx(12.0, abs=0.05) and r["send"]["final_correction_db"] == -3.0


def test_the_report_catches_what_it_is_there_to_catch():
    """An off fixture left at a remainder, a wandering tempo, and a static rig all show."""
    p = _synthetic_play()
    # The wire leaves 1/255 on fixture "a" whenever its step has it off.
    off_a = (np.floor(p.clock_beats).astype(int) % 4 != 0) & p.locked
    p.level[off_a, 0] = 1.0 / 255.0
    # The clock re-takes a tempo at 30 s and wanders to 80.
    p.clock_bpm[p.t >= 30.0] = 80.0
    r = RRB.report(p)
    assert r["off_fixtures"]["layer_zero_share"] == 1.0
    # Only the frames where "a" is the lit step are clean: a quarter.
    assert r["off_fixtures"]["wire_zero_share"] == pytest.approx(0.25, abs=0.01)
    assert r["tempo"]["tempo_retakes"] == 1 and r["tempo"]["bpm_steady_share"] < 0.8

    # A handover (the layer fading in over the look) is counted apart, not as a remainder.
    h = _synthetic_play()
    first = h.chase_off[0][0]
    h.chase_off = [(n, off, zero, 0.5 if n < first + 10 else 1.0) for n, off, zero, _ in h.chase_off]
    h.level[first:first + 10, :] = 0.2
    off = RRB.report(h)["off_fixtures"]
    assert off["handover_frames"] == 10 and off["handover_frames_lit"] == 10
    assert off["wire_zero_share"] == 1.0 and off["wire_frames"] == len(h.chase_off) - 10
    assert off["wire_zero_share_all_frames"] == pytest.approx(1.0 - 10 / len(h.chase_off), abs=0.001)


def test_settled_tempo_is_a_held_tempo_not_a_lock_flag():
    p = _synthetic_play(lock_at=2.0)
    s = RRB.settled_report(p)
    assert s["steady_15s_from_s"] == pytest.approx(2.0, abs=1.0 / FPS)
    assert s["held_from_s"] == pytest.approx(2.0, abs=1.0 / FPS)
    # Locked from 2 s, but flipping to 80 between 8 and 12 s: holds 15 s only from 12 s.
    p.clock_bpm[(p.t >= 8.0) & (p.t < 12.0)] = 80.0
    s = RRB.settled_report(p)
    assert s["steady_15s_from_s"] == pytest.approx(12.0, abs=1.0 / FPS)
    assert s["held_from_s"] == pytest.approx(12.0, abs=1.0 / FPS)
    # A flip near the end: steady 15 s early on, but never held to the end until after it.
    p.clock_bpm[(p.t >= 36.0) & (p.t < 37.0)] = 170.0
    s = RRB.settled_report(p)
    assert s["steady_15s_from_s"] == pytest.approx(12.0, abs=1.0 / FPS)
    assert s["held_from_s"] == pytest.approx(37.0, abs=1.0 / FPS)

    still = _synthetic_play()
    still.level[:] = 0.5
    assert RRB.report(still)["beats"]["beats_with_change_share"] == 0.0


def test_the_gain_comparison_uses_the_63_tolerance():
    ref = _synthetic_play()
    same = _synthetic_play(gain_db=-18.0, scale=1.0)
    near = _synthetic_play(gain_db=-18.0, scale=0.98)       # 2% dimmer: inside rel 0.03
    far = _synthetic_play(gain_db=-18.0, scale=0.5)
    assert RRB.compare_gains(ref, same)["within_63_tolerance"]
    assert RRB.compare_gains(ref, near)["within_63_tolerance"]
    res = RRB.compare_gains(ref, far)
    assert not res["within_63_tolerance"] and res["rel_diff"] == pytest.approx(-0.5)
    assert res["within_from_s"] is None
    # Only frames after 30 s count: a dim start does not.
    late = _synthetic_play(gain_db=-18.0)
    late.level[late.t < 30.0] *= 0.1
    assert RRB.compare_gains(ref, late)["within_63_tolerance"]
    assert RRB.within_tolerance(0.0015, 0.0) and not RRB.within_tolerance(0.0025, 0.0)


# ---------------------------------------------------------------------------
# Real records (opt in)
# ---------------------------------------------------------------------------

FOLDER = RRB.default_folder()
RECORDS = RRB.find_records(FOLDER) if FOLDER is not None and FOLDER.is_dir() else []
# The record the checks run on, and how much of it. Pixelland: a steady 115 BPM
# that librosa and the analyser agree on. docs/REAL_RECORD_BENCH.md gives the
# same checks on the other four records (Electrodoodle's clock never holds one
# tempo for 15 s in its first 75 s, for one).
RECORD = "Pixelland"
SECONDS = 150.0

needs_records = pytest.mark.skipif(
    not any(p.stem == RECORD for p in RECORDS),
    reason=f"real records not present (set LIS_REAL_TRACKS to a folder holding {RECORD}.mp3)",
)


@pytest.fixture(scope="module")
def real_plays():
    path = next(p for p in RECORDS if p.stem == RECORD)
    samples = RRB.decode(path, SECONDS)
    return {g: asyncio.run(RRB.play(RRB.as_track(path.stem, samples, g), g)) for g in RRB.GAINS_DB}


@needs_records
def test_real_record_the_beat_clock_locks_within_15_s(real_plays):
    """Locked, and holding one tempo (+-2%) for 15 s from a moment inside the first 15 s:
    the lock flag alone is raised at 2 s even on a record whose clock then wanders."""
    for gain, p in real_plays.items():
        tempo = RRB.tempo_report(p)
        assert tempo["lock_s"] is not None and tempo["lock_s"] <= 15.0, (gain, tempo)
        assert tempo["steady_15s_from_s"] is not None and tempo["steady_15s_from_s"] <= 15.0, (gain, tempo)
        assert abs(tempo["bpm_median"] - tempo["analyser_bpm_median"]) / tempo["analyser_bpm_median"] < 0.02, tempo


@needs_records
def test_real_record_beats_drive_per_fixture_changes(real_plays):
    """Scored once the send is learned: before that a -18 dB play is too dim for a 0.1 step."""
    for gain, p in real_plays.items():
        assert p.learned_at is not None, gain
        b = RRB.beat_report(p, p.learned_at)
        assert b["beats"] > 100, (gain, b)
        assert b["beats_with_change_share"] >= 0.5, (gain, b)
        assert b["beats_with_change_share"] > 5 * b["control_share"], (gain, b)


@needs_records
def test_real_record_off_fixtures_read_zero(real_plays):
    """In D5's layer on every chase frame; on the wire on every frame the layer is fully in
    (during a handover the look under it shows through by design, counted apart)."""
    for gain, p in real_plays.items():
        off = RRB.off_report(p)
        assert off["chase_frames_with_off"] > 600, (gain, off)
        assert off["layer_zero_share"] == 1.0, (gain, off)
        assert off["wire_frames"] > 600 and off["wire_zero_share"] == 1.0, (gain, off)


@needs_records
def test_real_record_the_send_is_learned_18_db_apart(real_plays):
    """What #63 does deliver on a real record: by the end the two sends are the fader's step apart."""
    gap = real_plays[-18.0].send_correction_db[-1] - real_plays[0.0].send_correction_db[-1]
    assert gap == pytest.approx(18.0, abs=0.1)


@needs_records
@pytest.mark.xfail(strict=True, reason=(
    "#66 finding: from a cold start the send is trusted only 60-90 s into a real record and "
    "converges by about 90-130 s (#63's documented cold-start limit), so after 30 s Pixelland "
    "at -18 dB renders 31.8% dimmer than at 0 dB (0.0270 against 0.0395 rig mean); after both "
    "sends are learned still 19.6% (decisions diverge: a false track change at 136 s vs 130 s; "
    "after #67 removed it, 26.7% and 13.5%). "
    "See docs/REAL_RECORD_BENCH.md."))
def test_real_record_minus_18_db_is_as_bright_as_0_db_after_30_s(real_plays):
    res = RRB.compare_gains(real_plays[0.0], real_plays[-18.0])
    assert res["within_63_tolerance"], res
