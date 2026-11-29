"""
Tap tempo: the pure source, the selector, and the engine following it.

Taps are fed with explicit times; the engine is driven frame by frame at the
live cadence (about 21.5 analysis blocks and 60 frames a second), as in the
Pro DJ Link phase lock tests.
"""

import math
import random

import pytest

from app.services.audio.beat_source import AUDIO, AUTO, TAP, BeatSelector, PhaseRef
from app.services.audio.tap_tempo import ClientClock, TapError, TapTempo
from app.services.effects.effects_engine import EffectsConfig, EffectsEngine

P128 = 60.0 / 128.0


def tap_series(tap, start, n, period=P128, jitter=None):
    times = []
    for k in range(n):
        t = start + k * period + (jitter[k % len(jitter)] if jitter else 0.0)
        tap.tap(t)
        times.append(t)
    return times


def wrap(x):
    return (x + 0.5) % 1.0 - 0.5


# --- the pure source ---------------------------------------------------------


def test_eight_taps_at_128_give_128():
    tap = TapTempo()
    tap_series(tap, 10.0, 8, jitter=[0.004, -0.006, 0.002, 0.005, -0.003, 0.0, -0.004, 0.003])
    assert tap.bpm == pytest.approx(128.0, abs=0.3)
    status = tap.status(14.0)
    assert status["running"] and status["taps"] == 8 and status["bpm"] == pytest.approx(128.0, abs=0.3)


def test_bpm_is_the_median_of_the_last_eight_intervals():
    tap = TapTempo()
    times = tap_series(tap, 0.0, 6, period=0.5)  # 120 BPM
    tap_series(tap, times[-1] + 0.48, 9, period=0.48)  # 125 BPM, 9 more taps
    assert tap.bpm == pytest.approx(125.0, abs=0.05)


def test_one_tap_is_no_tempo_yet():
    tap = TapTempo()
    tap.tap(1.0)
    assert not tap.running and not tap.snapshot(1.1).active
    assert tap.status(1.1) == {"running": False, "bpm": None, "taps": 1, "beat_in_bar": None}


def test_a_two_second_gap_starts_a_new_series():
    tap = TapTempo()
    times = tap_series(tap, 0.0, 6)
    assert tap.status(times[-1])["taps"] == 6
    restart = times[-1] + 2.1
    assert tap.tap(restart)["reason"] == "new series"
    assert tap.status(restart)["taps"] == 1
    # The old tempo carries on until the new series has an interval of its own.
    assert tap.bpm == pytest.approx(128.0, abs=0.01)
    tap_series(tap, restart, 5, period=0.6)
    assert tap.bpm == pytest.approx(100.0, abs=0.01)
    assert tap.status(restart + 3.0)["taps"] == 5


def test_intervals_outside_60_to_200_bpm_are_ignored():
    tap = TapTempo()
    tap.tap(0.0)
    assert tap.tap(0.25)["reason"] == "too soon"  # 240 BPM: a bounce
    assert not tap.running
    assert tap.tap(1.4)["reason"] == "new series"  # 43 BPM: start again here
    tap.tap(1.9)
    assert tap.bpm == pytest.approx(120.0)


def test_an_outlier_tap_is_rejected():
    tap = TapTempo()
    times = tap_series(tap, 0.0, 6)
    assert tap.tap(times[-1] + 0.35)["reason"] == "outlier"
    assert tap.bpm == pytest.approx(128.0, abs=0.01)
    assert tap.status(times[-1] + 0.4)["taps"] == 6
    # The next tap on the beat still counts (two beats from the last good one).
    assert tap.tap(times[-1] + 2 * P128)["accepted"]
    assert tap.bpm == pytest.approx(128.0, abs=0.01)
    assert tap.status(times[-1] + 1.0)["taps"] == 7


def test_three_agreeing_rejects_are_a_new_tempo_without_a_pause():
    tap = TapTempo()
    times = tap_series(tap, 0.0, 6)
    t = times[-1]
    results = [tap.tap(t + 0.6 * k)["reason"] for k in (1, 2, 3)]
    assert results == ["outlier", "outlier", "new tempo"]
    assert tap.bpm == pytest.approx(100.0, abs=0.01)
    assert tap.status(t + 1.9)["taps"] == 3


def test_the_first_tap_is_beat_one():
    tap = TapTempo()
    tap.tap(5.0)
    tap.tap(5.0 + P128)
    snap = tap.snapshot(5.0 + 0.01)
    assert snap.beat_in_bar == 1  # the first tap
    assert tap.snapshot(5.0 + P128 + 0.01).beat_in_bar == 2


def test_a_new_series_puts_beat_one_on_its_first_tap_and_counts_forward():
    tap = TapTempo()
    tap.set_bpm(120.0, 0.0)
    before = tap.snapshot(10.3)
    assert before.beat_in_bar == 1 + 20 % 4  # beat 21 since the start: beat 1
    tap.tap(10.55)  # half way through a beat, after a long gap: a new series
    snap = tap.snapshot(10.55)
    assert snap.beat_in_bar == 1
    assert snap.beat_count > before.beat_count and snap.beat_count % 4 == 0
    assert snap.phase_position == pytest.approx(snap.beat_count)
    assert snap.bar_epoch > before.bar_epoch
    # The tempo carries on from the tap: beat 2 half a second later.
    assert tap.snapshot(10.55 + 0.51).beat_in_bar == 2


def test_free_run_keeps_phase_after_the_taps_stop():
    tap = TapTempo()
    times = tap_series(tap, 0.0, 8)
    first = tap.snapshot(times[0]).beat_count
    for minutes in (0.5, 5, 60):
        later = times[-1] + minutes * 60.0
        snap = tap.snapshot(later)
        assert snap.active and snap.phase_locked
        beats = (later - times[0]) / P128
        assert snap.phase_position - first == pytest.approx(beats, abs=1e-6)
        assert snap.beat_in_bar == int(math.floor(beats)) % 4 + 1


def test_nudge_moves_the_phase_by_the_step():
    tap = TapTempo()
    times = tap_series(tap, 0.0, 8)
    now = times[-1] + 0.2
    before = tap.snapshot(now).phase_position
    tap.nudge(0.010)  # earlier
    assert tap.snapshot(now).phase_position - before == pytest.approx(0.010 / P128)
    tap.nudge(-0.030)  # later
    assert tap.snapshot(now).phase_position - before == pytest.approx(-0.020 / P128)


def test_the_count_never_runs_backwards():
    tap = TapTempo()
    times = tap_series(tap, 0.0, 8)
    now = times[-1] + 0.005  # just past a beat
    count = tap.snapshot(now).beat_count
    tap.nudge(-0.05)  # later: the grid's position drops below that beat
    assert tap.snapshot(now).beat_count == count
    tap.resync(now)
    tap.scale(0.5, now)
    assert tap.snapshot(now).beat_count >= count


def test_half_and_double():
    tap = TapTempo()
    times = tap_series(tap, 0.0, 8, period=0.5)  # 120
    now = times[-1] + 0.1
    last_beat = tap.snapshot(now).last_beat_t
    assert tap.scale(0.5, now) == pytest.approx(60.0)
    assert tap.bpm == pytest.approx(60.0)
    # The last beat stays where it was.
    assert tap.snapshot(now).last_beat_t == pytest.approx(last_beat)
    assert tap.scale(2.0, now) == pytest.approx(120.0)
    with pytest.raises(TapError):
        tap.scale(2.0, now)  # 240: past what the lights can follow
    assert tap.bpm == pytest.approx(120.0)
    tap.scale(0.5, now)
    with pytest.raises(TapError):
        tap.scale(0.5, now)  # 30
    assert tap.bpm == pytest.approx(60.0)


def test_actions_need_a_tempo():
    tap = TapTempo()
    for action in (lambda: tap.nudge(0.01), lambda: tap.resync(1.0), lambda: tap.scale(2.0, 1.0)):
        with pytest.raises(TapError):
            action()


def test_resync_makes_the_next_beat_beat_one():
    tap = TapTempo()
    times = tap_series(tap, 0.0, 6)  # last tap is beat 2
    now = times[-1] + 0.3 * P128
    assert tap.snapshot(now).beat_in_bar == 2
    tap.resync(now)
    assert tap.snapshot(now).beat_in_bar == 4  # this beat is now the one before 1
    nxt = times[-1] + P128 + 0.01
    assert tap.snapshot(nxt).beat_in_bar == 1
    # Taps that carry on in the same series keep the new bar line.
    tap.tap(times[-1] + P128)
    assert tap.snapshot(nxt).beat_in_bar == 1


def test_clear_forgets_the_tempo():
    tap = TapTempo()
    tap_series(tap, 0.0, 4)
    tap.clear()
    assert not tap.running and tap.bpm is None
    assert not tap.snapshot(3.0).active


def test_set_bpm_runs_from_beat_one():
    tap = TapTempo()
    tap.set_bpm(126.0, 100.0)
    snap = tap.snapshot(100.0)
    assert snap.active and snap.beat_in_bar == 1 and snap.bpm == pytest.approx(126.0)
    with pytest.raises(TapError):
        tap.set_bpm(250.0, 1.0)


# --- browser timestamps ------------------------------------------------------


def test_network_delay_does_not_skew_the_tempo():
    rng = random.Random(4)
    clock, tap = ClientClock(), TapTempo()
    page_origin = 1234.5  # backend monotonic at the page's performance.now() = 0
    delays = []
    for k in range(8):
        tapped_ms = 2000.0 + k * P128 * 1000.0
        delay = rng.uniform(0.002, 0.120)  # Wi-Fi: up to 120 ms, all over the place
        delays.append(delay)
        recv = page_origin + tapped_ms / 1000.0 + delay
        t, offset, domain = clock.map_tap("page-1", tapped_ms, tapped_ms + 0.5, recv)
        assert domain == "client:page-1"
        tap.tap(t, offset, domain)
    assert tap.bpm == pytest.approx(128.0, abs=0.01)
    # The grid's beats are late by the quickest trip, not the average one.
    true_beat = page_origin + 2.0 + 7 * P128
    snap = tap.snapshot(true_beat)
    late_s = -wrap(snap.phase_position) * P128
    # (Less the half millisecond between the press and the send.)
    assert late_s == pytest.approx(min(delays) - 0.0005, abs=1e-6)
    # Receive times instead would have scattered the taps by the delays.
    assert max(delays) - min(delays) > 0.05


def test_a_stamp_from_another_clock_falls_back_to_receive_time():
    clock = ClientClock()
    assert clock.map_tap("p", None, None, 50.0) == (50.0, 0.0, None)
    assert clock.map_tap("p", "soon", None, 50.0) == (50.0, 0.0, None)
    clock.map_tap("q", 1000.0, 1000.0, 50.0)  # offset 49 s
    # The same page later claims a tap 10 s before it sent: no sense, use now.
    assert clock.map_tap("q", 1000.0, 11000.0, 60.0)[2] is None


# --- the selector ------------------------------------------------------------


def test_tap_mode_without_a_tempo_keeps_the_audio_beat():
    sel = BeatSelector(mode=TAP)
    out = sel.select({"is_beat": True, "beat_count": 6, "bpm": 124.0}, 1.0)
    assert out.source == AUDIO and out.is_beat and out.bpm == 124.0 and out.phase_ref is None


def test_tap_mode_hands_the_engine_the_tapped_grid():
    sel = BeatSelector(mode=TAP)
    times = tap_series(sel.tap, 0.0, 8)
    now = times[-1] + 0.1
    out = sel.select({"is_beat": False, "bpm": 90.0}, now)
    assert out.source == TAP and out.bpm == pytest.approx(128.0, abs=0.01)
    assert isinstance(out.phase_ref, PhaseRef)
    assert out.phase_ref.position == pytest.approx(7 + 0.1 / P128, abs=1e-6)
    assert out.phase_ref.bar_epoch is not None
    assert sel.phase_locked(now)


def test_auto_never_selects_tap():
    sel = BeatSelector(mode=AUTO)
    times = tap_series(sel.tap, 0.0, 8)
    for dt in (0.1, 5.0, 60.0):
        out = sel.select({"is_beat": True, "beat_count": 3, "bpm": 125.0}, times[-1] + dt)
        assert out.source == AUDIO and out.phase_ref is None and out.bpm == 125.0


# --- the engine following it --------------------------------------------------

BLOCK = 1.0 / 21.5
FRAME = 1.0 / 60.0


class Rig:
    """An engine at live cadence. `ref_at(t)` is the external grid at engine
    time t (or None); audio kicks land on `audio_offset + k * period`."""

    def __init__(self, audio_offset=0.0, period=P128):
        self.engine = EffectsEngine(EffectsConfig())
        self.audio_offset = audio_offset
        self.audio_period = period
        self._next_block = 0.0
        self.steps = []

    def energy(self, t):
        phase = ((t - self.audio_offset) / self.audio_period) % 1.0
        return 0.8 if phase < BLOCK / self.audio_period else 0.05

    def run(self, seconds, ref_at=None):
        e = self.engine
        end = e.time + seconds
        while e.time < end - 1e-9:
            before = e._clock_beats
            e.update(delta_time=FRAME)
            self.steps.append(e._clock_beats - before)
            if e.time >= self._next_block:
                self._next_block += BLOCK
                ref = ref_at(e.time) if ref_at else None
                if ref is not None:
                    ref = PhaseRef(ref.position, ref.period, at=e.last_update, bar_epoch=ref.bar_epoch)
                e.update_audio(
                    energy=self.energy(e.time), bpm=128.0, is_beat=False,
                    beat_number=0, beat_phase_ref=ref,
                )

    def audio_error(self):
        """Engine beat position minus the audio's kicks, in beats."""
        e = self.engine
        return wrap(e._clock_beats - (e.time - self.audio_offset) / self.audio_period)

    def no_jumps(self):
        nominal = FRAME / P128
        return min(self.steps) > 0.0 and max(self.steps) < nominal * 1.6


def tap_ref(tap):
    def ref_at(t):
        snap = tap.snapshot(t)
        if not snap.phase_locked:
            return None
        return PhaseRef(snap.phase_position, snap.phase_period, bar_epoch=snap.bar_epoch)
    return ref_at


def bar_error(engine, position):
    return wrap(engine.bar_phase - (position % 4.0) / 4.0)


def test_engine_follows_the_tap_and_its_beat_one():
    tap = TapTempo()
    tap.set_bpm(128.0, 0.0)
    rig = Rig()
    ref_at = tap_ref(tap)
    rig.run(4.0, ref_at)
    e = rig.engine
    assert e.clock_following_link
    assert abs(wrap(e._clock_beats - ref_at(e.time).position)) < 0.01
    assert abs(bar_error(e, ref_at(e.time).position)) < 0.01
    # A new series half a beat off the old grid: the bar line moves to the
    # tap straight away (not a bar later), and the phase glides over.
    assert 0.3 < ref_at(e.time).position % 1.0 < 0.7
    tap.tap(e.time)
    rig.steps.clear()
    rig.run(2 * P128, ref_at)
    pos = ref_at(e.time).position
    assert abs(wrap(e._clock_beats - pos)) < 0.01
    assert abs(bar_error(e, pos)) < 0.01
    assert rig.no_jumps()


def test_engine_slews_onto_a_tap_nudge():
    tap = TapTempo()
    tap.set_bpm(128.0, 0.0)
    rig = Rig()
    ref_at = tap_ref(tap)
    rig.run(4.0, ref_at)
    e = rig.engine
    assert abs(wrap(e._clock_beats - ref_at(e.time).position)) < 0.005
    tap.nudge(0.040)  # 0.085 beat earlier
    rig.steps.clear()
    rig.run(FRAME * 2, ref_at)
    # Not there in one go: two frames later the clock is still behind.
    assert wrap(e._clock_beats - ref_at(e.time).position) < -0.4 * 0.040 / P128
    rig.run(2.0, ref_at)
    assert abs(wrap(e._clock_beats - ref_at(e.time).position)) < 0.005
    assert rig.no_jumps()


def test_resync_on_the_tap_moves_beat_one_to_the_next_beat():
    tap = TapTempo()
    tap.set_bpm(128.0, 0.0)
    rig = Rig()
    ref_at = tap_ref(tap)
    rig.run(4.3, ref_at)
    e = rig.engine
    tap.resync(e.time)
    next_beat = math.floor(ref_at(e.time).position) + 1
    rig.run((next_beat - ref_at(e.time).position) * P128 + 0.02, ref_at)
    assert abs(wrap(e.bar_phase * 4.0)) < 0.1 and e.bar_phase < 0.1  # beat one
    assert rig.no_jumps()


class _FrozenMonotonic:
    """The engine module's `time` with a clock that stands still, so two rigs
    run bit-identical and only the nudge tells them apart."""

    def __init__(self, real):
        self._real = real

    def monotonic(self):
        return 1000.0

    def __getattr__(self, name):
        return getattr(self._real, name)


def test_nudge_on_audio_holds_after_the_loop_settles(monkeypatch):
    # The audio loop must not pull a nudge back: the offset is in its phase
    # reference. A twin rig without the nudge is the yardstick, since the
    # lock to block-quantised kicks wanders a few hundredths of a beat itself.
    from app.services.effects import effects_engine as engine_mod

    monkeypatch.setattr(engine_mod, "time", _FrozenMonotonic(engine_mod.time))
    plain, nudged = Rig(audio_offset=0.05), Rig(audio_offset=0.05)
    plain.run(10.0)
    nudged.run(10.0)
    e = nudged.engine
    assert e._clock_locked and not e.clock_following_link
    assert e._clock_beats == plain.engine._clock_beats
    for _ in range(3):
        e.beat_nudge(0.010)
    assert e.beat_nudge_s == pytest.approx(0.030)
    nudged.steps.clear()
    gaps = []
    for _ in range(30):  # 15 s
        plain.run(0.5)
        nudged.run(0.5)
        gaps.append(wrap(e._clock_beats - plain.engine._clock_beats))
    want = 0.030 / P128
    assert all(g == pytest.approx(want, abs=0.006) for g in gaps[4:])
    assert gaps[-1] == pytest.approx(want, abs=0.006)  # still there at the end
    assert nudged.no_jumps()
    # And back again.
    e.beat_nudge_reset()
    for _ in range(20):
        plain.run(0.5)
        nudged.run(0.5)
    assert abs(wrap(e._clock_beats - plain.engine._clock_beats)) < 0.006


def test_nudge_on_an_external_grid_offsets_the_engine_clock():
    rig = Rig()
    grid = lambda t: PhaseRef(position=t / P128, period=P128)  # noqa: E731
    rig.run(4.0, grid)
    e = rig.engine
    e.beat_nudge(-0.020)  # later
    rig.steps.clear()
    rig.run(2.0, grid)
    assert wrap(e._clock_beats - grid(e.time).position) == pytest.approx(-0.020 / P128, abs=0.003)
    assert rig.no_jumps()
    e.beat_adjust_reset()  # a new source
    rig.run(2.0, grid)
    assert abs(wrap(e._clock_beats - grid(e.time).position)) < 0.003


def test_resync_on_audio_makes_the_next_beat_beat_one():
    rig = Rig()
    rig.run(10.0)
    e = rig.engine
    landed = e._clock_beats + e._clock_pending
    nxt = math.floor(landed) + 1
    e.beat_resync()
    rig.run(BLOCK * 1.5)
    assert e._clock_bar_offset == nxt % 4
    rig.run(8.0)  # the audio's count (none here) does not move it back
    assert e._clock_bar_offset == nxt % 4


def test_resync_on_an_external_grid_makes_the_next_beat_beat_one():
    rig = Rig()
    grid = lambda t: PhaseRef(position=t / P128 + 1, period=P128)  # noqa: E731
    rig.run(4.3, grid)
    e = rig.engine
    e.beat_resync()
    pos = grid(e.time).position
    rig.run((math.floor(pos) + 1 - pos) * P128 + 0.02, grid)
    assert e.bar_phase < 0.1
    assert rig.no_jumps()


def test_nudge_is_held_under_half_a_beat():
    e = EffectsEngine(EffectsConfig())
    for _ in range(40):
        e.beat_nudge(0.010)
    assert e.beat_nudge_s == pytest.approx(0.15)
    e.beat_nudge(float("nan"))
    assert e.beat_nudge_s == pytest.approx(0.15)
