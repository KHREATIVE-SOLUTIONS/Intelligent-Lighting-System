"""Backlog #63: the rig's brightness does not follow the input gain.

#61 made the decisions gain free; the levels they were rendered at still
followed the booth's send. Now every level the rig renders (the look, D5's
envelope, the drop bed, the gates that light or flash a fixture) scales on the
analyser's send-corrected level (`GainFreeEnergy.level_energy`): the raw level
as it would arrive at the send the look was tuned on, the send being learned
from the track's reference.

The set: the club arc played twice (a record played again: by the second pass
the send is learned), then its drop straight after the breakdown (a real
quiet-to-loud change inside the music), then silence. Played through the real
analyser and the venue engine at 0, -6, -12 and -18 dB.

Synthetic numpy audio only (tests/musical), nothing downloaded.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np
import pytest

from app.services.audio.energy_reference import GainFreeEnergy
from tests.musical import metrics as M
from tests.musical import synthetic_audio as SA

GAINS_DB = (0.0, -6.0, -12.0, -18.0)
SILENCE_TAIL_S = 4.0
# The look library picks its looks at random (a night should not open the same
# way every time), from OS entropy unless the engine is given a seed. These
# tests compare four plays frame by frame, so every play gets the same seed, as
# the unit tests that compare renders do (test_busking_parity, test_live_strobe).
# Unseeded, two plays of the same input in one process drew different first
# looks: the drop after the breakdown measured 0.10503 or 0.09473 by draw, and
# the gain comparison failed whenever the draws differed.
LOOK_SEED = 63


# ---------------------------------------------------------------------------
# The set
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SetPlan:
    track: SA.SyntheticTrack
    pass_s: float                              # one pass of the arc
    sections: Dict[str, Tuple[float, float]]   # of the first pass
    redrop: Tuple[float, float]                # the drop after the second breakdown
    music_end: float


def _usable(samples: np.ndarray) -> np.ndarray:
    return np.asarray(samples[:(len(samples) // SA.CHUNK_SIZE) * SA.CHUNK_SIZE], dtype=np.float32)


def _plan() -> SetPlan:
    arc = SA.club_arc_track()
    sr = float(arc.sample_rate)
    one = _usable(arc.samples)
    build = SA.LEAD_IN_S + 8 * 4 * 60.0 / arc.bpm
    drop, breakdown = arc.drop_time, arc.tempo_change_sample / sr
    # Eight bars of the drop, from its downbeat: the breakdown runs straight into it.
    bar = int(round(4 * 60.0 / arc.bpm * sr))
    redrop = _usable(arc.samples[int(arc.drop_sample):int(arc.drop_sample) + 8 * bar])
    tail = np.zeros(int(SILENCE_TAIL_S * sr) // SA.CHUNK_SIZE * SA.CHUNK_SIZE, dtype=np.float32)
    samples = np.concatenate([one, one, redrop, tail])
    pass_s = len(one) / sr
    redrop_at = 2 * pass_s
    track = SA.SyntheticTrack(name="club_arc_x2_redrop", samples=samples, sample_rate=arc.sample_rate,
                              bpm=arc.bpm, beat_samples=())
    return SetPlan(
        track=track, pass_s=pass_s,
        sections={"intro": (2.0, build), "build": (build, drop), "drop": (drop, breakdown),
                  "breakdown": (breakdown, pass_s)},
        redrop=(redrop_at, redrop_at + len(redrop) / sr),
        music_end=redrop_at + len(redrop) / sr,
    )


@dataclass
class Trace:
    t: List[float] = field(default_factory=list)
    dimmers: List[Dict[str, float]] = field(default_factory=list)
    level: List[float] = field(default_factory=list)
    raw: List[float] = field(default_factory=list)
    music: List[bool] = field(default_factory=list)
    auto: List[Dict[str, float]] = field(default_factory=list)
    steps: List[Dict[str, float]] = field(default_factory=list)   # the effect's own step levels
    status: List[Dict] = field(default_factory=list)
    result: Optional[M.RunResult] = None

    def at(self, start: float, end: float) -> np.ndarray:
        times = np.asarray(self.t)
        return np.nonzero((times >= start) & (times < end))[0]

    def matrix(self, fids: List[str]) -> np.ndarray:
        return np.asarray([[d.get(f, 0.0) for f in fids] for d in self.dimmers])

    def rig(self) -> np.ndarray:
        return np.asarray([np.mean(list(d.values())) if d else 0.0 for d in self.dimmers])


def _play(track: SA.SyntheticTrack, raw_levels: bool = False) -> Trace:
    """Play `track`; `raw_levels` renders on the raw level, as before #63 (for the latency comparison)."""
    engine = M.build_venue_engine(look_seed=LOOK_SEED)
    if raw_levels:
        engine.level_energy = lambda: max(0.0, min(1.0, float(engine.audio_features.energy)))
    trace = Trace()
    inner_update = engine.update
    inner_render = engine.auto_dimmer.render
    inner_steps = engine.auto_dimmer.fx.render
    frame_auto: Dict[str, float] = {}
    frame_steps: Dict[str, float] = {}

    def steps(*args, **kwargs):
        levels = inner_steps(*args, **kwargs)
        frame_steps.update({str(fid): float(v) for fid, v in levels.items()})
        return levels

    def render(*args, **kwargs):
        levels = inner_render(*args, **kwargs)
        frame_auto.update({str(fid): float(v) for fid, v in levels.items()})
        return levels

    def update(*args, **kwargs):
        frame_auto.clear()
        frame_steps.clear()
        out = inner_update(*args, **kwargs)
        trace.t.append(float(engine.time))
        trace.dimmers.append({str(fid): float(f.dimmer) for fid, f in engine.fixtures.fixtures.items()})
        trace.level.append(float(engine.level_energy()))
        trace.raw.append(float(engine.audio_features.energy))
        trace.music.append(not engine._show_quiet())
        trace.auto.append(dict(frame_auto))
        trace.steps.append(dict(frame_steps))
        return out

    engine.auto_dimmer.render = render
    engine.auto_dimmer.fx.render = steps
    engine.update = update
    analyzer = M.AudioAnalyzer()
    inner_process = analyzer.process_chunk

    async def process(chunk):
        out = await inner_process(chunk)
        trace.status.append(analyzer.show_energy.status())
        return out

    analyzer.process_chunk = process
    trace.result = asyncio.run(M.run_track(track, engine=engine, analyzer=analyzer))
    return trace


@pytest.fixture(scope="module")
def plan() -> SetPlan:
    return _plan()


@pytest.fixture(scope="module")
def runs(plan) -> Dict[float, Trace]:
    """The set at every gain, played once for the whole module."""
    return {gain: _play(plan.track if gain == 0.0 else plan.track.with_gain_db(gain)) for gain in GAINS_DB}


# ---------------------------------------------------------------------------
# (1) The same rig at every gain, once the send is learned
# ---------------------------------------------------------------------------


def _second_pass(plan: SetPlan, name: str, trim: float = 1.0) -> Tuple[float, float]:
    start, end = plan.sections[name]
    return plan.pass_s + start + trim, plan.pass_s + end - trim


def test_the_input_really_is_quieter(runs, plan):
    """The raw level the rig used to render on follows the fader dB for dB."""
    ref = runs[0.0]
    idx = ref.at(*_second_pass(plan, "breakdown"))
    for gain in GAINS_DB[1:]:
        ratio = np.mean(np.asarray(runs[gain].raw)[idx]) / np.mean(np.asarray(ref.raw)[idx])
        assert ratio == pytest.approx(10.0 ** (gain / 20.0), rel=0.05), gain


def test_the_send_is_learned_dB_for_dB(runs):
    """By the second pass every gain has learned its send, exactly the fader's step apart."""
    base = runs[0.0].status[-1]
    assert base["send_learned"]
    for gain in GAINS_DB[1:]:
        status = runs[gain].status[-1]
        assert status["send_learned"], gain
        assert status["send_correction_db"] - base["send_correction_db"] == pytest.approx(-gain, abs=0.1)


@pytest.mark.parametrize("name", ["intro", "build", "drop", "breakdown"])
def test_the_level_the_rig_scales_on_is_the_same_at_every_gain(runs, plan, name):
    ref = runs[0.0]
    idx = ref.at(*_second_pass(plan, name))
    reference = np.asarray(ref.level)[idx]
    assert reference.max() > 0.02, name
    for gain in GAINS_DB[1:]:
        level = np.asarray(runs[gain].level)[idx]
        assert np.max(np.abs(level - reference)) <= 0.005, (name, gain)


@pytest.mark.parametrize("name", ["intro", "build", "drop", "breakdown"])
def test_the_same_per_fixture_intensities_at_every_gain(runs, plan, name):
    """Per fixture: the section's mean level, and frame by frame.

    Frame by frame the typical fixture is equal; the rest is a chase step or
    a strobe flash landing a frame apart (the clock's lock jitter, as in #61),
    which moves where the light is for that frame, not how bright the rig is.
    """
    ref = runs[0.0]
    fids = sorted(ref.dimmers[0])
    reference = ref.matrix(fids)
    idx = ref.at(*_second_pass(plan, name))
    for gain in GAINS_DB[1:]:
        other = runs[gain].matrix(fids)
        assert len(other) >= idx.max() + 1, gain
        diff = np.abs(other[idx] - reference[idx])
        means = np.abs(other[idx].mean(axis=0) - reference[idx].mean(axis=0))
        assert means.max() <= 0.02, (name, gain, dict(zip(fids, np.round(means, 4))))
        assert np.median(diff) <= 0.001, (name, gain)
        assert diff.mean() <= 0.025, (name, gain)
        rig, rig_ref = other[idx].mean(), reference[idx].mean()
        assert rig == pytest.approx(rig_ref, rel=0.03, abs=0.002), (name, gain)


# ---------------------------------------------------------------------------
# (2) Silence is no music
# ---------------------------------------------------------------------------


def test_silence_after_the_set_is_no_music_and_dark(runs, plan):
    """A learned send never lights silence: under the floor the level is exactly 0."""
    for gain, trace in runs.items():
        tail = trace.at(plan.music_end + 1.5, float("inf"))
        assert tail.size > 60, gain
        assert not any(np.asarray(trace.music)[tail]), gain
        assert max(np.asarray(trace.level)[tail]) == 0.0, gain
        assert all(v == 0.0 for i in tail for v in trace.dimmers[i].values()), gain


def _noise(seconds: float, dbfs: float, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    x = rng.standard_normal(int(seconds * SA.SAMPLE_RATE))
    return x / np.sqrt(np.mean(x ** 2)) * 10.0 ** (dbfs / 20.0)


def _feed(meter: GainFreeEnergy, samples: np.ndarray, block: int = SA.CHUNK_SIZE) -> List[float]:
    out = []
    dt = block / float(SA.SAMPLE_RATE)
    for start in range(0, len(samples) - block + 1, block):
        rms = float(np.sqrt(np.mean(np.square(samples[start:start + block]))))
        meter.update(rms, dt)
        out.append(meter.level_energy)
    return out


def test_until_the_send_is_known_the_level_is_exactly_the_raw_level():
    """A cold start renders as before #63 (so a room tone over the floor stays as dark as it was)."""
    meter = GainFreeEnergy()
    samples = _noise(6.0, GainFreeEnergy.NOISE_FLOOR_DBFS + 8.0)
    block = SA.CHUNK_SIZE
    for start in range(0, len(samples) - block + 1, block):
        rms = float(np.sqrt(np.mean(np.square(samples[start:start + block]))))
        meter.update(rms, block / float(SA.SAMPLE_RATE))
        if meter.music:
            assert meter.level_energy == pytest.approx(min(1.0, 2.0 * rms), rel=1e-9)
    assert not meter.send_learned


def test_under_the_floor_is_exactly_zero_whatever_the_send():
    meter = GainFreeEnergy()
    meter.send_ref_db = GainFreeEnergy.NOMINAL_REF_DBFS - 18.0   # a -18 dB send, learned
    meter.send_learned = True
    levels = _feed(meter, _noise(5.0, GainFreeEnergy.NOISE_FLOOR_DBFS - 2.0))
    assert max(levels) == 0.0
    assert not meter.music


# ---------------------------------------------------------------------------
# (3) A real change inside the music still moves the rig
# ---------------------------------------------------------------------------


def test_a_drop_after_the_breakdown_still_raises_brightness_at_every_gain(runs, plan):
    start, end = plan.redrop
    reference = None
    for gain, trace in runs.items():
        rig = trace.rig()
        breakdown = rig[trace.at(start - 4.0, start)].mean()
        drop = rig[trace.at(start + 0.5, end - 0.5)].mean()
        assert drop >= 3.0 * breakdown and drop - breakdown >= 0.05, (gain, breakdown, drop)
        if reference is None:
            reference = (breakdown, drop)
        else:
            assert breakdown == pytest.approx(reference[0], abs=0.005), gain
            assert drop == pytest.approx(reference[1], abs=0.01), gain


# ---------------------------------------------------------------------------
# (4) Off is exactly off
# ---------------------------------------------------------------------------


def test_fixtures_off_in_an_effect_step_read_exactly_zero(runs):
    """D5's effect steps: a fixture its step has off is exactly 0.0 after the
    send correction (never a remainder), and a dimmer at 0.0 is DMX 0 on the wire."""
    for gain, trace in runs.items():
        off = lit = 0
        for steps, out in zip(trace.steps, trace.auto):
            for fid, step in steps.items():
                if fid not in out:
                    continue          # an operator's fixture: not the layer's
                if step == 0.0:
                    off += 1
                    assert out[fid] == 0.0, (gain, fid, out[fid])
                elif out[fid] > 0.0:
                    lit += 1
        assert off > 1000 and lit > 1000, (gain, off, lit)
        result = trace.result
        assert result is not None and result.frame_count == len(trace.dimmers)
        checked = 0
        for row, dimmers in zip(result.intensity, trace.dimmers):
            for column, fid in enumerate(result.fixture_ids):
                if dimmers.get(fid) == 0.0:
                    checked += 1
                    assert row[column] == 0.0, (gain, fid)
        assert checked > 1000, gain


# ---------------------------------------------------------------------------
# (5) No added latency
# ---------------------------------------------------------------------------


def test_the_level_answers_on_the_same_block_as_the_raw_level():
    """The correction is a slow scale on the block's own level: a step in the
    music is a step in `level_energy` on that same block (0 ms added)."""
    meter = GainFreeEnergy()
    meter.send_ref_db = GainFreeEnergy.NOMINAL_REF_DBFS - 12.0
    meter.send_learned = True
    quiet, loud = _noise(4.0, -36.0, seed=1), _noise(1.0, -24.0, seed=2)
    levels = _feed(meter, np.concatenate([quiet, loud]))
    first_loud = len(quiet) // SA.CHUNK_SIZE
    before, at = levels[first_loud - 1], levels[first_loud]
    assert at / before == pytest.approx(10.0 ** (12.0 / 20.0), rel=0.25)


def _landing_s(trace: Trace, start: float, end: float) -> float:
    """When the rig crosses halfway from the breakdown to the drop."""
    rig = trace.rig()
    times = np.asarray(trace.t)
    low = rig[trace.at(start - 4.0, start)].mean()
    high = rig[trace.at(start + 0.5, end - 0.5)].mean()
    after = np.nonzero((times >= start - 0.5) & (rig >= 0.5 * (low + high)))[0]
    assert after.size, (low, high)
    return float(times[after[0]])


def test_no_latency_added_to_the_drop(runs, plan):
    """The breakdown-to-drop step lands when it did on the raw level (before #63),
    and at the same time at every gain: within 50 ms."""
    start, end = plan.redrop
    before = _play(plan.track.with_gain_db(-18.0), raw_levels=True)
    landed_before = _landing_s(before, start, end)
    landed = {gain: _landing_s(trace, start, end) for gain, trace in runs.items()}
    assert landed[-18.0] - landed_before <= 0.05, (landed, landed_before)
    for gain, t in landed.items():
        assert abs(t - landed[0.0]) <= 0.05, landed
