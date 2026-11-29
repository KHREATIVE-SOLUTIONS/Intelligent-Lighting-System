"""
MIDI clock as a beat source: the selector's priority order, and the engine
phase-locking to the clock and handing back to audio on stop or timeout.

Ticks are fed straight into the source with explicit times; no MIDI port.
"""

import pytest

from app.services.audio.beat_source import (
    AUDIO,
    AUTO,
    MIDICLOCK,
    PRODJLINK,
    BeatSelector,
    PhaseRef,
    normalise_mode,
)
from app.services.audio.midi_clock import CLOCK, START, STOP
from tests.unit.test_prodjlink_phase_lock import BLOCK, FRAME, P128, Rig, play

TICK128 = P128 / 24.0


def clock(src, start, count, period=TICK128):
    for k in range(count):
        src.feed(CLOCK, start + k * period)
    return start + count * period


def test_midi_clock_is_a_mode():
    assert normalise_mode("midiclock") == MIDICLOCK
    assert normalise_mode("MIDI_clock") == MIDICLOCK
    assert normalise_mode("midi clock") == MIDICLOCK


def test_midi_clock_mode_hands_over_beats_tempo_and_phase():
    sel = BeatSelector(mode=MIDICLOCK)
    sel.midi.feed(START, 0.0)
    end = clock(sel.midi, 0.0, 24 * 8 + 1)  # last tick is a downbeat
    out = sel.select({"is_beat": True, "bpm": 100.0}, end)
    assert out.source == MIDICLOCK
    assert out.bpm == pytest.approx(128.0, abs=0.2)
    assert out.tempo_confidence == 1.0
    assert isinstance(out.phase_ref, PhaseRef)
    assert out.phase_ref.period == pytest.approx(P128, rel=1e-3)
    assert out.is_beat  # the downbeat just landed
    assert out.beat_number % 4 == 0
    # The next block, before the next beat: no beat.
    assert not sel.select({}, end + BLOCK).is_beat


def test_midi_clock_with_nothing_heard_sends_no_beats():
    sel = BeatSelector(mode=MIDICLOCK)
    out = sel.select({"is_beat": True, "bpm": 125.0}, 10.0)
    assert out.source == MIDICLOCK and not out.is_beat
    assert out.bpm == 0.0 and out.phase_ref is None


def test_auto_prefers_pro_dj_link_then_midi_clock_then_audio():
    sel = BeatSelector(mode=AUTO)
    audio = {"is_beat": True, "beat_count": 2, "bpm": 125.0}

    # Nothing external: the audio.
    assert sel.select(audio, 0.5).source == AUDIO

    # MIDI clock ticking: MIDI clock.
    t = clock(sel.midi, 1.0, 24 * 8)
    assert sel.select(audio, t).source == MIDICLOCK

    # A deck beating too: Pro DJ Link wins, the clock keeps ticking.
    times = play(sel.source, t, 4)
    t = clock(sel.midi, t, 24 * 4)
    out = sel.select(audio, times[-1] + 0.01)
    assert out.source == PRODJLINK

    # The deck stops (2 s stale drop): back to the still-ticking MIDI clock.
    t = clock(sel.midi, t, int(2.5 / TICK128))
    assert sel.select(audio, t).source == MIDICLOCK

    # The clock stops too: the audio.
    sel.midi.feed(STOP, t)
    assert sel.select(audio, t + 0.01).source == AUDIO


def test_auto_switching_source_is_not_read_as_a_beat():
    sel = BeatSelector(mode=AUTO)
    t = clock(sel.midi, 0.0, 24 * 8 + 12)  # half way between beats
    sel.select({}, t)
    times = play(sel.source, t - 1.0, 3)  # booth beats, the last 0.06 s ago
    out = sel.select({}, times[-1] + 0.2)
    assert out.source == PRODJLINK
    assert not out.is_beat  # that beat was before the switch


def test_stop_drops_the_phase_at_once():
    sel = BeatSelector(mode=MIDICLOCK)
    t = clock(sel.midi, 0.0, 24 * 8)
    assert sel.select({}, t).phase_ref is not None
    sel.midi.feed(STOP, t)
    out = sel.select({}, t + BLOCK)
    assert out.phase_ref is None and not out.is_beat
    assert not sel.phase_locked(t + BLOCK)


# --- the engine follows the clock and hands back -------------------------


class ClockRig(Rig):
    """The engine at live cadence, with MIDI clock ticks fed as time passes
    and the selector run once per analysis block."""

    def __init__(self, mode=MIDICLOCK, offset=0.0):
        super().__init__(audio_offset=offset)
        self.sel = BeatSelector(mode=mode)
        self.next_tick = offset  # ticks on the same grid as the audio
        self.ticking = True

    def run_clock(self, seconds):
        e = self.engine
        end = e.time + seconds
        while e.time < end - 1e-9:
            before = e._clock_beats
            e.update(delta_time=FRAME)
            self.steps.append(e._clock_beats - before)
            while self.ticking and self.next_tick <= e.time:
                self.sel.midi.feed(CLOCK, self.next_tick)
                self.next_tick += TICK128
            if e.time >= self._next_block:
                self._next_block += BLOCK
                out = self.sel.select({"is_beat": False, "bpm": 128.0}, e.time)
                ref = out.phase_ref
                if ref is not None:
                    ref = PhaseRef(ref.position, ref.period, at=e.last_update)
                e.update_audio(
                    energy=self.energy(e.time), bpm=out.bpm or 128.0,
                    is_beat=out.is_beat, beat_number=out.beat_number,
                    beat_phase_ref=ref,
                )


@pytest.mark.parametrize("how", ["stop", "timeout"])
def test_engine_follows_midi_clock_and_hands_back_without_a_jump(how):
    rig = ClockRig()
    rig.sel.midi.feed(START, 0.0)
    rig.run_clock(6.0)
    e = rig.engine
    assert e.clock_following_link and e._clock_locked
    assert e._clock_period == pytest.approx(P128, rel=2e-3)

    if how == "stop":
        rig.sel.midi.feed(STOP, e.time)  # the clock keeps ticking after Stop
    else:
        rig.ticking = False  # cable pulled
    rig.steps.clear()
    rig.run_clock(6.0)
    assert not e.clock_following_link and e._clock_locked
    nominal = FRAME / P128
    assert min(rig.steps) > 0.0  # never backwards: no beat played twice
    assert max(rig.steps) < nominal * 1.6  # slewed, never a jump
    assert sum(rig.steps) == pytest.approx(6.0 / P128, abs=0.6)  # none doubled


def test_auto_hands_midi_clock_back_to_audio_on_timeout():
    rig = ClockRig(mode=AUTO)
    rig.run_clock(5.0)
    assert rig.sel.last_source == MIDICLOCK and rig.engine.clock_following_link
    rig.ticking = False
    rig.run_clock(3.0)
    assert rig.sel.last_source == AUDIO
    assert not rig.engine.clock_following_link
