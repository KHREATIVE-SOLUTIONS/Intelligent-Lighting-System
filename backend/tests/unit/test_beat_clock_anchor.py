"""#68: the beat clock follows a trusted analyser's tempo, not the loudness comb's best guess.

On real records the comb (one loudness value per analysis block) often peaks
off the beat: 120 on an 80 BPM record, 160 (5:4) and 107 on a 128 BPM one, and
the clock re-took those 55-83 times in 150 s while the drum-aware analyser
named the right tempo. And the analyser itself first published two records at
half tempo, which the clock then followed for 8 s.

- the clock holds the analyser's 80 against a comb that hears 120 louder, even
  once the analyser's confidence has decayed to 0 (it still names 80);
- a 128 BPM drum-and-bass pattern is never re-taken at 160 through the real
  analyser;
- the analyser's first tempo is the level most of its reads agree on, and a
  wrong first level is corrected in about a second;
- a real 128 <-> 174 change is still followed, with the phase continuous (D6).
"""

import asyncio
import math
from collections import deque

import numpy as np
import pytest

from app.schemas.audio import engine_energy
from app.services.audio.audio_analyzer import AudioAnalyzer
from app.services.audio.tempo_tracker import TempoTracker
from app.services.effects import effects_engine as ee
from app.services.effects.effects_engine import EffectsConfig, EffectsEngine
from tests.unit.test_tempo_stability import BLOCK, SR, _Clock, render

FPS = 60.0
DT = 1.0 / FPS
HOP = 1.0 / 21.5


# ------------------------------------------------- the engine, fed directly


def run_feed(monkeypatch, onsets, seconds, reported, confidence):
    """Onsets [(time, strength)] as analysis blocks at 21.5 Hz into the engine.

    `reported(t)` and `confidence(t)` are what the analyser says with each
    block. Returns per-frame (time, clock bpm or None) and the adopt times.
    """
    clock = _Clock()
    monkeypatch.setattr(ee, "time", clock)
    engine = EffectsEngine(EffectsConfig(fps=FPS, auto_mode=True, strobe_enabled=False))
    engine.last_update = clock.t
    adopts = []
    original = engine._beat_clock_adopt

    def counting(index, t, snap, score=None, **kw):
        adopts.append(sim)
        original(index, t, snap, score=score, **kw)

    engine._beat_clock_adopt = counting
    onsets = sorted(onsets)
    frames, sim, next_block, k, last, last_strength = [], 0.0, 0.0, 0, -10.0, 0.0
    while sim < seconds:
        while next_block <= sim:
            while k < len(onsets) and onsets[k][0] <= next_block:
                last, last_strength = onsets[k]
                k += 1
            since = next_block - last
            energy = 0.15 + last_strength * math.exp(-max(0.0, since) / 0.09)
            clock.t = 1000.0 + next_block
            engine.update_audio(energy=energy, bass=energy, mid=0.4, high=0.3,
                                bpm=reported(next_block), tempo_confidence=confidence(next_block))
            next_block += HOP
        sim += DT
        clock.t = 1000.0 + sim
        engine.update(DT)
        frames.append((sim, 60.0 / engine._clock_period if engine._clock_locked else None))
    return frames, adopts


def polyrhythm_80_with_louder_120(seconds):
    """A soft hit on every beat at 80 BPM under a louder one every 0.5 s (120)."""
    beats = [(i * 0.75, 0.35) for i in range(int(seconds / 0.75) + 1)]
    grid = [(i * 0.5 + 0.004, 0.7) for i in range(int(seconds / 0.5) + 1) if i % 3]
    return beats + grid


def _analyser_80(t):
    # Not published (the beat detector's guess, untrusted) until 4 s, trusted
    # for two seconds, then its confidence decays to 0 while it still names 80:
    # what the tracker did for 20 s at a time on the real 80 BPM record.
    return 120.0 if t < 4.0 else 80.0


def _confidence_80(t):
    return 0.0 if t < 4.0 or t >= 6.0 else 0.6


def test_the_comb_alone_reads_this_80_bpm_feed_at_120(monkeypatch):
    # The trap is real: without a drum-aware analyser the comb takes 120.
    frames, _ = run_feed(monkeypatch, polyrhythm_80_with_louder_120(30.0), 30.0,
                         lambda t: 80.0, lambda t: None)
    late = [b for t, b in frames if t > 10.0 and b is not None]
    assert abs(float(np.median(late)) / 120.0 - 1.0) < 0.04, np.median(late)


def test_80_bpm_is_not_read_as_120_once_the_analyser_is_trusted(monkeypatch):
    frames, adopts = run_feed(monkeypatch, polyrhythm_80_with_louder_120(30.0), 30.0,
                              _analyser_80, _confidence_80)
    late = [(t, b) for t, b in frames if t > 8.0]
    assert all(b is not None and abs(b / 80.0 - 1.0) <= 0.02 for t, b in late), \
        [(round(t, 2), b and round(b, 1)) for t, b in late if b is None or abs(b / 80.0 - 1.0) > 0.02][:5]
    # Taken once (from the comb's 120 to the analyser's 80), then held.
    assert [t for t in adopts if t > 8.0] == []


def test_an_untrusted_analyser_does_not_anchor_the_clock(monkeypatch):
    # An analyser that has not trusted its tempo sends confidence 0 with it:
    # that says nothing about the tempo, and the clock is the comb's, as
    # before #68.
    frames, _ = run_feed(monkeypatch, polyrhythm_80_with_louder_120(30.0), 30.0,
                         lambda t: 80.0, lambda t: 0.0)
    late = [b for t, b in frames if t > 10.0 and b is not None]
    assert abs(float(np.median(late)) / 120.0 - 1.0) < 0.04, np.median(late)


def test_a_brief_confident_read_the_comb_does_not_hear_moves_nothing(monkeypatch):
    # In a breakdown at -6 dB the analyser published 60.3 on a 128 BPM set at
    # full confidence, decayed to 0 within 1.5 s, and kept naming it. The comb
    # still heard 128, so the clock stays there.
    kicks = [(i * 60.0 / 128.0, 0.7) for i in range(int(30.0 * 128.0 / 60.0) + 1)]
    frames, adopts = run_feed(
        monkeypatch, kicks, 30.0,
        lambda t: 128.0 if t < 20.0 else 60.3,
        lambda t: 1.0 if t < 21.0 else (0.5 if t < 21.5 else 0.0))
    late = [(t, b) for t, b in frames if t > 10.0]
    assert all(b is not None and abs(b / 128.0 - 1.0) <= 0.02 for t, b in late), \
        [(round(t, 2), b and round(b, 1)) for t, b in late if b is None or abs(b / 128.0 - 1.0) > 0.02][:5]
    assert [t for t in adopts if t > 10.0] == []


# ------------------------------------- the engine, fed by the real analyser


def analyser_run(monkeypatch, audio):
    """`audio` through the real analyser into the engine, as `main.py` does, every frame.

    Returns per-frame (time, clock bpm or None, beats elapsed, period) and the
    adopt times.
    """
    clock = _Clock()
    monkeypatch.setattr(ee, "time", clock)
    engine = EffectsEngine(EffectsConfig(fps=FPS, auto_mode=True, strobe_enabled=False))
    engine.last_update = clock.t
    analyzer = AudioAnalyzer()
    adopts, frames = [], []
    original = engine._beat_clock_adopt
    hop = BLOCK / SR

    async def run():
        sim, next_block, i = 0.0, 0.0, 0

        def counting(index, t, snap, score=None, **kw):
            adopts.append(sim)
            original(index, t, snap, score=score, **kw)

        engine._beat_clock_adopt = counting
        while i + BLOCK <= audio.size:
            while next_block <= sim and i + BLOCK <= audio.size:
                result = await analyzer.process_chunk(audio[i:i + BLOCK])
                beat, freq = result["beat"], result["frequency"]
                clock.t = 1000.0 + next_block
                engine.update_audio(
                    energy=engine_energy(freq.get("rms_energy", 0.0)),
                    is_beat=bool(beat.get("is_beat", False)),
                    beat_number=int(beat.get("beat_count", beat.get("beat_position", 1))),
                    bpm=float(beat.get("bpm", 128.0)),
                    tempo_confidence=beat.get("tempo_confidence"),
                )
                i += BLOCK
                next_block += hop
            sim += DT
            clock.t = 1000.0 + sim
            engine.update(DT)
            locked = engine._clock_locked
            frames.append((sim, 60.0 / engine._clock_period if locked else None,
                           engine._clock_beats, engine._clock_period))

    asyncio.run(run())
    return frames, adopts


def assert_phase_continuous(frames):
    """Once locked, the clock never steps back and never runs over half a frame ahead (D6)."""
    locked_once = False
    for (t0, b0, beats0, _), (t1, b1, beats1, period1) in zip(frames, frames[1:]):
        if locked_once and b1 is not None:
            step = beats1 - beats0
            assert step >= 0.0, (t1, step)
            assert step <= (DT / period1) * 1.5 + 1e-9, (t1, step)
        locked_once = locked_once or b0 is not None


def test_128_drum_and_bass_is_never_retaken_at_160(monkeypatch):
    # Through the real analyser this pattern's comb peaks at 159-160 (5:4)
    # often enough that the clock took it twice in the first 8 s, while the
    # analyser said 128 at full confidence.
    frames, adopts = analyser_run(monkeypatch, render([(128.0, 30.0)], "dnb", bed=0.03))
    late = [(t, b) for t, b, _, _ in frames if t > 6.0]
    off = [(round(t, 2), b and round(b, 1)) for t, b in late if b is None or abs(b / 128.0 - 1.0) > 0.04]
    assert off == [], off[:5]
    assert [t for t in adopts if t > 6.0] == [], adopts
    assert_phase_continuous(frames)


@pytest.mark.parametrize("style", ["kick_hat", "dnb"])
@pytest.mark.parametrize("a, b", [(128.0, 174.0), (174.0, 128.0)])
def test_a_real_change_of_tempo_is_still_followed_with_the_phase_continuous(monkeypatch, style, a, b):
    change = 16.0
    frames, _ = analyser_run(monkeypatch, render([(a, change), (b, 20.0)], style, bed=0.03))
    before = [bpm for t, bpm, _, _ in frames if 8.0 < t <= change]
    assert all(v is not None and abs(v / a - 1.0) <= 0.02 for v in before), (min(before), max(before))
    followed = next(t for t, bpm, _, _ in frames if t > change and bpm is not None and abs(bpm / b - 1.0) <= 0.02)
    # The analyser publishes the change in about 4 s (test_tempo_stability);
    # the clock takes it from there. Measured before and after #68: 4.0-4.5 s.
    assert followed - change <= 5.0, followed - change
    after = [bpm for t, bpm, _, _ in frames if t >= followed]
    assert all(v is not None and abs(v / b - 1.0) <= 0.02 for v in after)
    assert_phase_continuous(frames)


# ----------------------------------------- the analyser's first level


def _scripted(reads):
    """A tracker whose estimates are scripted: `reads[window_s]` -> (bpm, confidence).

    Its history holds 8 s of a click at 122 BPM, so it is long enough to
    publish from and has no hole in it.
    """
    tracker = TempoTracker(SR)
    size = int(round(tracker.WINDOW_S * tracker.fps))
    period = tracker.fps * 60.0 / 122.0
    clicks = [1.0 if (i % period) < 1.0 else 0.01 for i in range(size)]
    tracker._env = {name: deque(clicks, maxlen=size) for name in tracker.BANDS}
    tracker.estimate = lambda window_s=None: reads[window_s]
    return tracker


def test_the_first_tempo_is_the_level_most_reads_agree_on():
    # Raving Energy, as the tracker read it: 121.8 first (unsure), then the
    # long window alone at half tempo while the short one says 121.9.
    reads = {None: (121.8, 0.27), TempoTracker.RECENT_S: (121.8, 0.27), TempoTracker.MIN_HISTORY_S: (121.8, 0.27)}
    tracker = _scripted(reads)
    tracker._update()
    assert tracker.bpm is None
    reads.update({None: (60.9, 1.0), TempoTracker.MIN_HISTORY_S: (121.9, 1.0)})
    tracker._update()
    assert tracker.bpm == pytest.approx(121.9)


def test_a_half_tempo_first_level_is_corrected_in_about_a_second():
    reads = {None: (61.0, 1.0), TempoTracker.RECENT_S: (61.0, 1.0), TempoTracker.MIN_HISTORY_S: (61.0, 1.0)}
    tracker = _scripted(reads)
    tracker._update()
    tracker._update()
    assert tracker.bpm == pytest.approx(61.0)
    # Both windows now hear 122, confidently.
    reads.update({None: (122.0, 1.0), TempoTracker.RECENT_S: (122.0, 1.0)})
    updates = 0
    while tracker.bpm < 100.0 and updates < 20:
        tracker._update()
        updates += 1
    assert tracker.bpm == pytest.approx(122.0)
    assert updates <= TempoTracker.CHANGE_UPDATES, updates   # 1 s; was 16 updates (8 s)


def test_an_ambiguous_level_is_not_moved_early():
    # Half-time drum and bass scores both levels near 0.4: the first level
    # is kept, early or not.
    reads = {None: (87.0, 0.5), TempoTracker.RECENT_S: (87.0, 0.5), TempoTracker.MIN_HISTORY_S: (87.0, 0.5)}
    tracker = _scripted(reads)
    tracker._update()
    tracker._update()
    assert tracker.bpm == pytest.approx(87.0)
    reads.update({None: (174.0, 0.45), TempoTracker.RECENT_S: (174.0, 0.45)})
    for _ in range(TempoTracker.PROVISIONAL_UPDATES):
        tracker._update()
    assert tracker.bpm == pytest.approx(87.0)
