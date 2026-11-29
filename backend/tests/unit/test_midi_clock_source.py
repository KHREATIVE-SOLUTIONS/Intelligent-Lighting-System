"""
MIDI clock: tempo, bar position and beat grid from synthetic tick streams.

The parser is fed (status byte, timestamp) directly; no MIDI port, no mido.
"""

import random

import pytest

from app.services.audio.midi_clock import (
    CLOCK,
    CONTINUE,
    SONG_POSITION,
    START,
    STOP,
    MidiClockSource,
)


def tick_period(bpm):
    return 60.0 / (bpm * 24.0)


def ticks(src, start, count, bpm, jitter_s=0.0, rng=None):
    """Feed `count` ticks from `start` at `bpm`; returns the next tick's time
    on the exact grid."""
    p = tick_period(bpm)
    for k in range(count):
        t = start + k * p
        if jitter_s:
            t += rng.uniform(-jitter_s, jitter_s)
        src.feed(CLOCK, t)
    return start + count * p


def test_steady_128_bpm_reads_128_0():
    src = MidiClockSource()
    src.feed(START, 0.0)
    end = ticks(src, 0.001, 24 * 8, 128.0)
    snap = src.snapshot(end)
    assert snap.active
    assert snap.bpm == pytest.approx(128.0, abs=0.2)
    assert src.status(end)["bpm"] == 128.0  # one decimal


def test_two_ms_of_usb_jitter_still_reads_within_half_a_bpm():
    rng = random.Random(7)
    src = MidiClockSource()
    t = 0.0
    readings = []
    for _ in range(16):  # sixteen beats, read once a beat
        t = ticks(src, t, 24, 128.0, jitter_s=0.002, rng=rng)
        if src.bpm(t) is not None:
            readings.append(src.bpm(t))
    settled = readings[4:]  # after the fit window has filled
    assert max(abs(b - 128.0) for b in settled) < 0.5


def test_jitter_does_not_trip_a_tempo_change():
    rng = random.Random(11)
    src = MidiClockSource()
    src.feed(START, 0.0)
    t = ticks(src, 0.0, 24 * 32, 128.0, jitter_s=0.002, rng=rng)
    snap = src.snapshot(t)
    assert snap.phase_locked
    # Re-anchored at most on the first beats while the fit settled.
    assert snap.phase_epoch <= 1


def test_tempo_change_120_to_128_is_followed_within_two_beats():
    src = MidiClockSource()
    t = ticks(src, 0.0, 24 * 8, 120.0)
    assert src.bpm(t) == pytest.approx(120.0, abs=0.2)
    t = ticks(src, t, 24 * 2, 128.0)  # two beats at the new tempo
    assert src.bpm(t) == pytest.approx(128.0, abs=0.5)


def test_tempo_change_with_jitter_is_followed_within_two_beats():
    rng = random.Random(3)
    src = MidiClockSource()
    t = ticks(src, 0.0, 24 * 8, 120.0, jitter_s=0.002, rng=rng)
    t = ticks(src, t, 24 * 2, 128.0, jitter_s=0.002, rng=rng)
    assert src.bpm(t) == pytest.approx(128.0, abs=0.5)


def test_every_24th_tick_is_a_beat_with_its_timestamp():
    src = MidiClockSource()
    src.feed(START, 0.0)
    p = tick_period(120.0)
    seen = []
    for k in range(24 * 3):
        t = 0.01 + k * p
        before = src.snapshot(t).beat_count if k else -1
        src.feed(CLOCK, t)
        snap = src.snapshot(t)
        if snap.beat_count != before:
            seen.append((k, snap.last_beat_t))
    assert [k for k, _ in seen] == [0, 24, 48]
    assert seen[1][1] == pytest.approx(0.01 + 24 * p)


def test_start_resets_to_beat_one_of_the_bar():
    src = MidiClockSource()
    t = ticks(src, 0.0, 24 * 6 + 5, 128.0)  # free running, somewhere in a bar
    count_before = src.snapshot(t).beat_count
    src.feed(START, t)
    t = ticks(src, t + 0.001, 1, 128.0)  # the first tick after Start
    snap = src.snapshot(t)
    assert snap.beat_in_bar == 1
    assert snap.beat_count % 4 == 0
    assert snap.beat_count > count_before  # the running count never goes back
    t = ticks(src, t, 24, 128.0)
    assert src.snapshot(t).beat_in_bar == 2


def test_song_position_pointer_and_continue_resume_mid_bar():
    src = MidiClockSource()
    t = ticks(src, 0.0, 24 * 4, 128.0)
    src.feed(STOP, t)
    # 16th note 8 = beat 3 of bar 1 (two beats in).
    src.feed(SONG_POSITION, t, bytes([8, 0]))
    src.feed(CONTINUE, t)
    t = ticks(src, t, 1, 128.0)
    assert src.snapshot(t).beat_in_bar == 3


def test_ticks_while_stopped_hold_the_song():
    src = MidiClockSource()
    src.feed(START, 0.0)
    t = ticks(src, 0.0, 24 * 4, 128.0)
    src.feed(STOP, t)
    count = src.snapshot(t).beat_count
    t = ticks(src, t, 24 * 4, 128.0)  # the mixer keeps sending clock
    snap = src.snapshot(t)
    assert not snap.active and not snap.phase_locked
    assert snap.beat_count == count
    status = src.status(t)
    assert status["running"] is False and status["bpm"] == 128.0  # tempo still shown


def test_stop_goes_stale_at_once():
    src = MidiClockSource()
    src.feed(START, 0.0)
    t = ticks(src, 0.0, 24 * 8, 128.0)
    assert src.snapshot(t).phase_locked
    src.feed(STOP, t)
    snap = src.snapshot(t + 0.001)
    assert not snap.active and not snap.phase_locked and snap.phase_position is None


def test_no_ticks_for_a_second_goes_stale():
    src = MidiClockSource()
    t = ticks(src, 0.0, 24 * 8, 128.0)
    assert src.snapshot(t).active
    # The lock goes after about two missed beats, the source at 1 s.
    assert not src.snapshot(t + 1.0).phase_locked
    assert not src.snapshot(t + 1.05).active
    assert src.status(t + 1.05)["running"] is False
    # Ticks come back: a fresh fit and grid, active again.
    t2 = ticks(src, t + 3.0, 24 * 3, 128.0)
    snap = src.snapshot(t2)
    assert snap.active and snap.phase_locked
    assert snap.bpm == pytest.approx(128.0, abs=0.2)


def test_a_tick_stamped_just_after_the_reader_is_still_fresh():
    # The MIDI thread stamps a tick a moment after the audio thread read the
    # clock: that must not read as stale and drop the lock for a block.
    src = MidiClockSource()
    t = ticks(src, 0.0, 24 * 8, 128.0)
    snap = src.snapshot(t - tick_period(128.0) - 0.002)
    assert snap.active and snap.phase_locked


def test_phase_grid_follows_the_ticks():
    src = MidiClockSource()
    src.feed(START, 0.0)
    t = ticks(src, 0.0, 24 * 8 + 1, 128.0)  # ends on the downbeat of bar 3
    period = 60.0 / 128.0
    last_beat = (24 * 8) * tick_period(128.0)
    snap = src.snapshot(last_beat + period / 2)
    assert snap.phase_locked
    assert snap.phase_period == pytest.approx(period, rel=1e-3)
    assert snap.phase_position == pytest.approx(snap.beat_count + 0.5, abs=0.01)
    assert snap.beat_count % 4 == 0


@pytest.mark.parametrize("bpm", [60.0, 200.0])
def test_covers_60_to_200_bpm(bpm):
    src = MidiClockSource()
    t = ticks(src, 0.0, 24 * 6, bpm)
    snap = src.snapshot(t)
    assert snap.active and snap.bpm == pytest.approx(bpm, abs=0.2)


def test_outside_the_range_is_not_a_beat_source():
    src = MidiClockSource()
    t = ticks(src, 0.0, 24 * 6, 240.0)
    assert not src.snapshot(t).active


def test_a_dropped_usb_tick_is_not_a_tempo_change():
    src = MidiClockSource()
    src.feed(START, 0.0)
    p = tick_period(128.0)
    for k in range(24 * 8):
        t = k * p
        if k == 100:
            t += 0.012  # one late USB packet, still counted
        src.feed(CLOCK, t)
    snap = src.snapshot(24 * 8 * p)
    assert snap.bpm == pytest.approx(128.0, abs=0.2)
    assert snap.phase_epoch <= 1


def test_other_messages_are_ignored():
    src = MidiClockSource()
    assert src.feed(0x90, 0.0) is False  # a note on
    assert src.feed(SONG_POSITION, 0.0, b"") is False  # truncated
    assert src.status(0.0)["ignored"] == 2
