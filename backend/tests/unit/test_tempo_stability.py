"""Task #59: one steady tempo at every tempo a show plays, 60-200 BPM.

A steady 174 BPM feed used to drop to about 124 BPM two seconds in. The beat
clock took a tempo from a comb that had heard nothing periodic (every bin
scores the same, so the tempo prior's peak at 124 won), and beat-division
dimmer effects changed step length under it. These tests hold the whole chain
to the show's needs on synthetic audio made here with numpy:

- the tempo the analyser publishes (`TempoTracker`), steady at 70-200 BPM on
  clicks and on drum patterns, through noise and dropped beats;
- a real change of tempo (128 to 174 and back) followed within 4 s, with no
  jump before or after it;
- the engine's beat clock, fed by the real analyser, just as steady;
- and the clock never takes a tempo from a comb with no peak in it.
"""

import asyncio
import math
import time

import numpy as np
import pytest

from app.schemas.audio import engine_energy
from app.services.audio.audio_analyzer import AudioAnalyzer
from app.services.audio.tempo_tracker import TempoTracker
from app.services.effects import effects_engine as ee
from app.services.effects.effects_engine import EffectsConfig, EffectsEngine

SR = 44100
BLOCK = 2048
SETTLE_S = 4.0
TOLERANCE = 1.5  # BPM

# ---------------------------------------------------------------- synthesis


def _kick():
    t = np.arange(int(0.12 * SR)) / SR
    freq = 50.0 + 100.0 * np.exp(-t * 30.0)
    return np.sin(2.0 * np.pi * np.cumsum(freq) / SR) * np.exp(-t * 25.0)


def _snare(rng):
    t = np.arange(int(0.10 * SR)) / SR
    return (0.6 * rng.standard_normal(t.size) + 0.4 * np.sin(2.0 * np.pi * 200.0 * t)) * np.exp(-t * 35.0)


def _hat(rng):
    t = np.arange(int(0.03 * SR)) / SR
    return 0.3 * np.diff(rng.standard_normal(t.size), prepend=0.0) * np.exp(-t * 150.0)


def _click():
    t = np.arange(int(0.01 * SR)) / SR
    return np.sin(2.0 * np.pi * 1000.0 * t) * np.exp(-t * 400.0)


def _place(out, sound, at, gain=1.0):
    i = int(round(at * SR))
    if i >= out.size:
        return
    n = min(sound.size, out.size - i)
    out[i:i + n] += gain * sound[:n]


def render(segments, style, seed=0, noise=0.0, dropped=(), bed=0.0):
    """Audio for `segments` [(bpm, seconds), ...] in one of four styles.

    - click: an accented click on every beat;
    - kick_hat: four-on-the-floor kick, snare on 2 and 4, off-beat hats;
    - dnb: kick on 1 and the "and" of 3, snare on 2 and 4, sixteenth hats;
    - halftime: kick on 1, snare on 3, eighth hats (140 felt at 70).

    `dropped` lists beat numbers that play nothing at all. `bed` adds a held
    bass and pad tone at that level, as a record has under its drums: the
    engine's beat clock only counts evidence while the level is above zero,
    and drums alone fall to digital silence between hits.
    """
    rng = np.random.default_rng(seed)
    total = sum(seconds for _, seconds in segments)
    out = np.zeros(int(total * SR) + SR)
    kick, click = _kick(), _click()
    start, k = 0.0, 0
    for bpm, seconds in segments:
        beat = 60.0 / bpm
        t = start
        while t < start + seconds - 1e-9:
            pos = k % 4
            if k not in dropped:
                if style == "click":
                    _place(out, click, t, 1.0 if pos == 0 else 0.6)
                elif style == "kick_hat":
                    _place(out, kick, t)
                    if pos in (1, 3):
                        _place(out, _snare(rng), t, 0.7)
                    _place(out, _hat(rng), t + beat / 2)
                elif style == "dnb":
                    if pos == 0:
                        _place(out, kick, t)
                    if pos == 2:
                        _place(out, kick, t + beat / 2)
                    if pos in (1, 3):
                        _place(out, _snare(rng), t, 0.8)
                    for q in range(4):
                        _place(out, _hat(rng), t + q * beat / 4, 0.6 if q % 2 else 1.0)
                elif style == "halftime":
                    if pos == 0:
                        _place(out, kick, t)
                    if pos == 2:
                        _place(out, _snare(rng), t, 0.9)
                    for q in range(2):
                        _place(out, _hat(rng), t + q * beat / 2)
                else:
                    raise ValueError(style)
            t += beat
            k += 1
        start += seconds
    out = out[:int(total * SR)]
    out = 0.5 * out / np.max(np.abs(out))
    if bed:
        t = np.arange(out.size) / SR
        out = out + bed * (np.sin(2.0 * np.pi * 55.0 * t) + 0.5 * np.sin(2.0 * np.pi * 220.0 * t))
    if noise:
        out = out + noise * rng.standard_normal(out.size)
    return out.astype(np.float32)


# ------------------------------------------------------------------ helpers


def published(audio):
    """[(seconds, published bpm)] after every tracker update."""
    tracker = TempoTracker(SR)
    out = []
    for i in range(0, audio.size - BLOCK + 1, BLOCK):
        if tracker.push(audio[i:i + BLOCK]):
            out.append(((i + BLOCK) / SR, tracker.bpm))
    return out


def jumps(values):
    return [(a, b) for a, b in zip(values, values[1:]) if abs(a - b) > TOLERANCE]


def level_of(values, true_bpm):
    """The one metrical level (1, 2 or 1/2 of the true tempo) every value sits on, or None."""
    for factor in (1.0, 2.0, 0.5):
        if all(v is not None and abs(v - true_bpm * factor) <= TOLERANCE * factor for v in values):
            return factor
    return None


def assert_steady(trace, true_bpm, after=SETTLE_S, until=None):
    values = [bpm for t, bpm in trace if t > after and (until is None or t <= until)]
    assert values, "nothing published"
    assert None not in values, f"{true_bpm}: no tempo published after {after} s"
    assert level_of(values, true_bpm) is not None, \
        f"{true_bpm}: published {min(values):.1f}..{max(values):.1f}"
    assert jumps(values) == []


# ------------------------------------------- the published tempo: steady


STEADY = (70.0, 90.0, 120.0, 128.0, 140.0, 150.0, 160.0, 170.0, 174.0, 180.0, 200.0)


@pytest.mark.parametrize("style", ["click", "kick_hat", "dnb"])
@pytest.mark.parametrize("bpm", STEADY)
def test_a_steady_track_publishes_one_steady_tempo(style, bpm):
    # 4 s to settle, then 30 s that never leave one level of the true tempo.
    trace = published(render([(bpm, SETTLE_S + 30.0)], style))
    # The first estimate is due on the first update after the 4 s of history
    # the tracker needs; from there every update is held to it.
    assert_steady(trace, bpm, after=SETTLE_S + TempoTracker.UPDATE_S)


def test_dubstep_at_140_holds_one_level():
    # Kick on 1, snare on 3: felt at 70 or counted at 140, but never both.
    trace = published(render([(140.0, 34.0)], "halftime"))
    assert_steady(trace, 140.0)


def test_drum_and_bass_at_174_never_drops_to_124():
    trace = published(render([(174.0, 40.0)], "dnb", seed=3))
    values = [bpm for t, bpm in trace if t > SETTLE_S]
    assert all(abs(v - 174.0) <= TOLERANCE for v in values), (min(values), max(values))


# ------------------------------------------- the published tempo: robust


@pytest.mark.parametrize("style, bpm", [("kick_hat", 128.0), ("dnb", 174.0), ("click", 150.0)])
def test_noise_and_dropped_beats_do_not_move_the_tempo(style, bpm):
    dropped = {21, 22, 47, 70, 71, 72, 73, 99}  # single beats and a whole bar
    trace = published(render([(bpm, 34.0)], style, seed=5, noise=0.03, dropped=dropped))
    assert_steady(trace, bpm)


# ------------------------------------------- the published tempo: change


@pytest.mark.parametrize("style", ["kick_hat", "dnb"])
@pytest.mark.parametrize("a, b", [(128.0, 174.0), (174.0, 128.0)])
def test_a_real_change_of_tempo_is_followed_within_4_s(style, a, b):
    change = 16.0
    trace = published(render([(a, change), (b, 20.0)], style))
    assert_steady(trace, a, until=change)
    followed = next(t for t, bpm in trace if t > change and bpm is not None and abs(bpm - b) <= TOLERANCE)
    assert followed - change <= 4.0, f"{a}->{b} followed after {followed - change:.1f} s"
    # And from there it holds the new tempo: nothing in between, no flip back.
    after = [bpm for t, bpm in trace if t >= followed]
    assert all(abs(v - b) <= TOLERANCE for v in after)
    assert jumps([bpm for t, bpm in trace if t > SETTLE_S]) == [(pytest.approx(a, abs=TOLERANCE),
                                                                  pytest.approx(b, abs=TOLERANCE))]


def test_the_tempo_estimate_adds_no_audible_latency():
    # The tracker is not on the beat path at all (beats come from the onset
    # detector), and the update it runs every 0.5 s costs about a millisecond.
    tracker = TempoTracker(SR)
    audio = render([(174.0, 20.0)], "dnb")
    worst = 0.0
    for i in range(0, audio.size - BLOCK + 1, BLOCK):
        t0 = time.perf_counter()
        tracker.push(audio[i:i + BLOCK])
        worst = max(worst, time.perf_counter() - t0)
    assert worst < 0.050, f"worst push {worst * 1000:.1f} ms"


# ------------------------------------------- the engine's beat clock


class _Clock:
    """Stands in for `time` inside the engine module, so `now` is the simulated time."""

    def __init__(self):
        self.t = 1000.0

    def monotonic(self):
        return self.t

    def __getattr__(self, name):
        return getattr(time, name)


def clock_trace(monkeypatch, audio, fps=60.0):
    """Run `audio` through the real analyser into the engine, as `main.py` does.

    Returns [(seconds, the clock's bpm)] twice a second.
    """
    clock = _Clock()
    monkeypatch.setattr(ee, "time", clock)
    engine = EffectsEngine(EffectsConfig(fps=fps, auto_mode=True, strobe_enabled=False))
    engine.last_update = clock.t
    analyzer = AudioAnalyzer()
    hop = BLOCK / SR
    dt = 1.0 / fps
    trace = []

    async def run():
        sim, next_block, i = 0.0, 0.0, 0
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
            sim += dt
            clock.t = 1000.0 + sim
            engine.update(dt)
            if int(sim * 2) != int((sim - dt) * 2):
                trace.append((sim, 60.0 / engine._clock_period))

    asyncio.run(run())
    return trace


@pytest.mark.parametrize("style, bpm", [("dnb", 174.0), ("kick_hat", 128.0), ("dnb", 200.0),
                                        ("halftime", 140.0), ("kick_hat", 160.0)])
def test_the_beat_clock_holds_the_tempo_end_to_end(monkeypatch, style, bpm):
    # The clock pulls in over its first few seconds (its comb and phase loop
    # need beats to lock to), then holds.
    trace = clock_trace(monkeypatch, render([(bpm, 30.0)], style, bed=0.03))
    assert_steady(trace, bpm, after=8.0)


@pytest.mark.parametrize("confidence", [None, 0.0, 0.9])
def test_the_clock_takes_no_tempo_from_a_comb_with_no_peak(monkeypatch, confidence):
    # The root cause: a feed with no onsets in it (a flat level, as the dimmer
    # tests feed it; a pad; a held chord) left every comb bin at the same
    # score, and two seconds in the clock "acquired" the prior's peak, 124.9.
    clock = _Clock()
    monkeypatch.setattr(ee, "time", clock)
    engine = EffectsEngine(EffectsConfig(fps=60.0, auto_mode=True, strobe_enabled=False))
    engine.last_update = clock.t
    engine._clock_period = 60.0 / 174.0
    for i in range(10 * 60):
        if i % 3 == 0:
            clock.t = 1000.0 + i / 60.0
            engine.update_audio(energy=0.6 + 0.02 * math.sin(i / 40.0), bass=0.5, bpm=174.0,
                                tempo_confidence=confidence)
        clock.t = 1000.0 + i / 60.0
        engine.update(1.0 / 60.0)
        assert 60.0 / engine._clock_period == pytest.approx(174.0)
    assert not engine._clock_locked


def test_a_locked_clock_rides_a_breakdown_with_no_beats_in_it(monkeypatch):
    # Drums, then an 8 s breakdown of the bed alone, then the drums again (on
    # the same grid): the comb has all but emptied when they return, and the
    # first kicks once made it challenge at 130 and 116. The clock holds.
    bar = 4 * 60.0 / 174.0
    audio = render([(174.0, 20 * bar)], "dnb", bed=0.03)       # 27.6 s
    breakdown = render([(174.0, 20 * bar)], "dnb", bed=0.03) - render([(174.0, 20 * bar)], "dnb")
    start, end = int(round(8 * bar * SR)), int(round(14 * bar * SR))  # 11.0 s to 19.3 s
    audio[start:end] = breakdown[start:end]                    # the bed alone
    trace = clock_trace(monkeypatch, audio)
    assert_steady(trace, 174.0, after=8.0)
