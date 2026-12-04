"""The engine's beat clock on a steady and a changing pulse train (D6).

A steady 128 BPM input used to settle on 126.74 or 129.03 BPM, the comb bins
either side of it, or wander between 127 and 129.6 while the period loop
followed the drift of onsets inside the 21.5 Hz analysis blocks. A block
stamped at or before the last one wiped the lock, and the relock snapped the
phase by up to half a beat.
"""

import math

import pytest

from app.services.effects import effects_engine as ee
from app.services.effects.effects_engine import EffectsConfig, EffectsEngine

FPS = 60.0
DT = 1.0 / FPS
HOP = 1.0 / 21.5


class _Clock:
    """Stands in for `time` inside the engine module, so `now` is the simulated time."""

    def __init__(self):
        self.t = 1000.0

    def monotonic(self):
        return self.t

    def __getattr__(self, name):
        import time
        return getattr(time, name)


class PulseFeed:
    """A kick on every beat of a tempo schedule, delivered as analysis blocks at 21.5 Hz."""

    def __init__(self, monkeypatch, schedule, start_shift=0.0):
        self.clock = _Clock()
        monkeypatch.setattr(ee, "time", self.clock)
        self.engine = EffectsEngine(EffectsConfig(fps=60.0, auto_mode=True, strobe_enabled=False))
        self.engine.last_update = self.clock.t
        self.schedule = schedule
        self.shift = start_shift
        self.sim = 0.0
        self.true_beats = -start_shift
        self.beat_index = -1
        self.last_kick = -10.0
        self.next_block = 0.0

    def frame(self):
        bpm = self.schedule(self.sim)
        self.true_beats += DT * bpm / 60.0
        if self.true_beats >= self.beat_index + 1:
            self.beat_index += 1
            self.last_kick = self.sim
        while self.next_block <= self.sim:
            since = self.next_block - self.last_kick
            energy = 0.15 + 0.7 * math.exp(-max(0.0, since) / 0.09)
            self.clock.t = 1000.0 + self.next_block
            self.engine.update_audio(energy=energy, bass=energy, mid=0.4, high=0.3, bpm=bpm,
                                     is_beat=0.0 <= since < HOP, beat_number=max(0, self.beat_index))
            self.next_block += HOP
        self.sim += DT
        self.clock.t = 1000.0 + self.sim
        self.engine.update(DT)
        return bpm


@pytest.mark.parametrize("bpm", [128.0, 122.0, 140.0])
@pytest.mark.parametrize("shift", [0.0, 0.13, 0.31])
def test_steady_input_settles_within_half_a_bpm(monkeypatch, bpm, shift):
    feed = PulseFeed(monkeypatch, lambda t: bpm, start_shift=shift)
    worst = 0.0
    for _ in range(int(40 * FPS)):
        feed.frame()
        if feed.sim > 15.0:
            assert feed.engine._clock_locked
            worst = max(worst, abs(60.0 / feed.engine._clock_period - bpm))
    assert worst < 0.5, f"{bpm} BPM read up to {worst:.2f} off after 15 s"


class LooseFeed(PulseFeed):
    """The same kicks with an off-beat hit, level noise and jittered block times: a loose phase."""

    def __init__(self, monkeypatch, schedule, seed=1, offbeat=0.3, noise=0.2, jitter=0.01):
        super().__init__(monkeypatch, schedule)
        import random
        self.rng = random.Random(seed)
        self.offbeat, self.noise, self.jitter = offbeat, noise, jitter
        self.last_off = -10.0

    def frame(self):
        bpm = self.schedule(self.sim)
        prev = self.true_beats
        self.true_beats += DT * bpm / 60.0
        if math.floor(self.true_beats) > math.floor(prev):
            self.beat_index += 1
            self.last_kick = self.sim
        if math.floor(self.true_beats + 0.5) > math.floor(prev + 0.5):
            self.last_off = self.sim
        while self.next_block <= self.sim:
            since = self.next_block - self.last_kick
            energy = (0.2 + 0.5 * math.exp(-max(0.0, since) / 0.09)
                      + self.offbeat * math.exp(-max(0.0, self.next_block - self.last_off) / 0.07)
                      + self.noise * self.rng.random())
            self.clock.t = 1000.0 + self.next_block + self.rng.uniform(-self.jitter, self.jitter)
            self.engine.update_audio(energy=energy, bass=energy, mid=0.4, high=0.3, bpm=bpm,
                                     is_beat=0.0 <= since < HOP, beat_number=max(0, self.beat_index))
            self.next_block += HOP
        self.sim += DT
        self.clock.t = 1000.0 + self.sim
        self.engine.update(DT)
        return bpm


@pytest.mark.parametrize("seed", [1, 2])
def test_a_loose_phase_neither_wanders_the_tempo_nor_keeps_moving_the_phase(monkeypatch, seed):
    """Phase confidence about 0.25: the loop barely trims, and neighbouring comb bins trade the lead.

    That used to re-adopt a neighbouring bin about twice a second, each time
    parking the tempo on a bin (126.74, 127.50...) and moving the phase.
    """
    feed = LooseFeed(monkeypatch, lambda t: 128.0, seed=seed)
    adopts = []
    original = feed.engine._beat_clock_adopt

    def counting(index, t, snap, score=None):
        adopts.append(feed.sim)
        original(index, t, snap, score=score)

    feed.engine._beat_clock_adopt = counting
    worst, confs = 0.0, []
    for _ in range(int(60 * FPS)):
        feed.frame()
        if feed.sim > 20.0:
            assert feed.engine._clock_locked
            worst = max(worst, abs(60.0 / feed.engine._clock_period - 128.0))
            confs.append(feed.engine._clock_conf)
    confs.sort()
    assert confs[len(confs) // 2] < 0.35  # the phase loop really is running weak here
    assert worst < 0.5, worst
    assert len([t for t in adopts if t > 10.0]) <= 1, adopts


def test_adopt_reads_the_comb_peak_between_bins():
    # A parabola through three bins: its vertex lies between them, not on one.
    score = [0.0] * 5
    score[1], score[2], score[3] = 0.6, 1.0, 0.9
    f = EffectsEngine._beat_clock_peak_f(2, score)
    assert float(ee._CLOCK_CAND_F[2]) < f < float(ee._CLOCK_CAND_F[3])
    # Not a peak: the bin itself.
    assert EffectsEngine._beat_clock_peak_f(2, [0.0, 1.2, 1.0, 0.9, 0.0]) == float(ee._CLOCK_CAND_F[2])


def test_tempo_change_keeps_the_phase_continuous(monkeypatch):
    """128 -> 140 -> 128: the clock never steps back and never runs a whole frame ahead."""
    feed = PulseFeed(monkeypatch, lambda t: 128.0 if t < 25 else (140.0 if t < 50 else 128.0))
    last = None
    locked_once = False
    for _ in range(int(75 * FPS)):
        bpm = feed.frame()
        beats = feed.engine._clock_beats
        if feed.engine._clock_locked and locked_once and last is not None:
            step = beats - last
            nominal = DT / feed.engine._clock_period
            assert step >= 0.0
            # At most half a frame's worth over the frame, the slew cap: never a jump.
            assert step <= nominal * 1.5 + 1e-9
        locked_once = locked_once or feed.engine._clock_locked
        last = beats
    assert abs(60.0 / feed.engine._clock_period - 128.0) < 0.5
    assert bpm == 128.0


def test_a_block_stamped_no_later_than_the_last_keeps_the_lock(monkeypatch):
    feed = PulseFeed(monkeypatch, lambda t: 128.0)
    for _ in range(int(12 * FPS)):
        feed.frame()
    engine = feed.engine
    assert engine._clock_locked
    before = engine._clock_beats
    period = engine._clock_period
    # The audio thread read the frame time a moment before the render thread
    # moved it: this block's `now` is behind the last one.
    feed.clock.t -= 0.03
    engine.update_audio(energy=0.2, bass=0.2, mid=0.4, high=0.3, bpm=128.0)
    feed.clock.t += 0.03
    assert engine._clock_locked
    # The phase is not moved (only a render frame advances it), and the
    # tempo is only trimmed by the loop as for any block.
    assert engine._clock_beats == before
    assert abs(engine._clock_period / period - 1.0) < 1e-3
    # And it carries on locked, with no snap.
    for _ in range(int(4 * FPS)):
        feed.frame()
        assert engine._clock_locked
