"""Backlog #64: a loud club record's drop is not dimmer than before #63.

#63 made the rig's brightness independent of the input gain by rendering every
record's loud part at the send the reference renders reach (`NOMINAL_REF_DBFS`,
-18.4 dBFS). Those renders peak at -9 dBFS, so a released club master at the
normal input level rendered its drop at 0.18 rig mean, against 0.44 before.

#64 lifts a loud master by how it is mastered, not by the input level: the
meter reads the loud part's peaks over its loudness (`plr_db`, gain free),
learns where those peaks sit (`peak_send_db`, #63's rules) and how far the
record reads as a loud master (`master_weight`), and renders a loud master as
if its peaks sat at full scale. A dynamic or quiet record keeps weight 0, which
is exactly #63.

"Before #63" is the raw level put back in place of `level_energy()` (the same
substitution #63's own latency test uses). Synthetic numpy audio only.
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

LOOK_SEED = 64
SILENCE_TAIL_S = 4.0
# The goal: at the normal input level a loud master's drop renders at least as
# bright as before #63, within about 10 percent.
WITHIN = 0.10


# ---------------------------------------------------------------------------
# Material
# ---------------------------------------------------------------------------


def _usable(samples: np.ndarray) -> np.ndarray:
    return np.asarray(samples[:(len(samples) // SA.CHUNK_SIZE) * SA.CHUNK_SIZE], dtype=np.float32)


def _sections(track: SA.SyntheticTrack) -> Dict[str, Tuple[float, float]]:
    build = SA.LEAD_IN_S + 8 * 4 * 60.0 / track.bpm
    drop, breakdown = track.drop_time, track.tempo_change_sample / track.sample_rate
    return {"intro": (2.0, build), "build": (build, drop), "drop": (drop, breakdown),
            "breakdown": (breakdown, len(_usable(track.samples)) / track.sample_rate)}


@dataclass(frozen=True)
class Set:
    """A record played twice (by the second pass the send is learned), then silence."""

    track: SA.SyntheticTrack
    pass_s: float
    sections: Dict[str, Tuple[float, float]]
    music_end: float

    def second(self, name: str, trim: float = 1.0) -> Tuple[float, float]:
        start, end = self.sections[name]
        return self.pass_s + start + trim, self.pass_s + end - trim

    def first(self, name: str, trim: float = 1.0) -> Tuple[float, float]:
        start, end = self.sections[name]
        return start + trim, end - trim


def _set(record: SA.SyntheticTrack) -> Set:
    one = _usable(record.samples)
    tail = np.zeros(int(SILENCE_TAIL_S * record.sample_rate) // SA.CHUNK_SIZE * SA.CHUNK_SIZE, dtype=np.float32)
    pass_s = len(one) / record.sample_rate
    track = SA.SyntheticTrack(name=f"{record.name}_x2", samples=np.concatenate([one, one, tail]),
                              sample_rate=record.sample_rate, bpm=record.bpm, beat_samples=())
    return Set(track=track, pass_s=pass_s, sections=_sections(record), music_end=2 * pass_s)


def _loud_master() -> SA.SyntheticTrack:
    """A released club master: peaks just under full scale, a hard drive (little crest factor)."""
    return SA.club_arc_track()


def _harder_master() -> SA.SyntheticTrack:
    return SA.club_arc_track(drive=8.0, name="club_arc_limited")


def _dynamic_record(ride_db: float = 9.0) -> SA.SyntheticTrack:
    """The same arc unlimited (its loud part keeps its crest), peaks at the same
    ceiling. Its intro and breakdown are ridden up `ride_db`, so even at -18 dB it
    stays over the noise floor and its send is really learned: a "not lifted"
    check on a record that is never measured would pass on nothing."""
    arc = SA.club_arc_track(drive=0.0, name="dynamic_arc")
    sr = arc.sample_rate
    build = int(round((SA.LEAD_IN_S + 8 * 4 * 60.0 / arc.bpm) * sr))
    drop, breakdown = int(arc.drop_sample), int(arc.tempo_change_sample)
    lift = 10.0 ** (ride_db / 20.0)
    gain = np.full(len(arc.samples), lift, dtype=np.float64)
    gain[build:drop] = np.linspace(lift, 1.0, drop - build)
    gain[drop:breakdown] = 1.0
    x = arc.samples * gain
    x = (x / np.max(np.abs(x)) * SA.CLUB_MASTER_PEAK).astype(np.float32)
    return SA.SyntheticTrack(name="dynamic_arc", samples=x, sample_rate=sr, bpm=arc.bpm,
                             beat_samples=arc.beat_samples, downbeat_samples=arc.downbeat_samples,
                             drop_sample=arc.drop_sample, tempo_change_sample=arc.tempo_change_sample)


# ---------------------------------------------------------------------------
# Playing it
# ---------------------------------------------------------------------------


@dataclass
class Trace:
    t: List[float] = field(default_factory=list)
    rig: List[float] = field(default_factory=list)
    dimmers: List[Dict[str, float]] = field(default_factory=list)
    level: List[float] = field(default_factory=list)
    auto: List[Dict[str, float]] = field(default_factory=list)
    steps: List[Dict[str, float]] = field(default_factory=list)
    status: List[Dict] = field(default_factory=list)

    def at(self, start: float, end: float) -> np.ndarray:
        times = np.asarray(self.t)
        return np.nonzero((times >= start) & (times < end))[0]

    def mean(self, span: Tuple[float, float]) -> float:
        return float(np.asarray(self.rig)[self.at(*span)].mean())


def _play(track: SA.SyntheticTrack, before_63: bool = False) -> Trace:
    """Through the real analyser and the venue engine. `before_63` renders on the raw level."""
    engine = M.build_venue_engine(look_seed=LOOK_SEED)
    if before_63:
        engine.level_energy = lambda: max(0.0, min(1.0, float(engine.audio_features.energy)))
    trace = Trace()
    inner_update, inner_render, inner_steps = engine.update, engine.auto_dimmer.render, engine.auto_dimmer.fx.render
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
        dimmers = {str(fid): float(f.dimmer) for fid, f in engine.fixtures.fixtures.items()}
        trace.t.append(float(engine.time))
        trace.dimmers.append(dimmers)
        trace.rig.append(float(np.mean(list(dimmers.values()))) if dimmers else 0.0)
        trace.level.append(float(engine.level_energy()))
        trace.auto.append(dict(frame_auto))
        trace.steps.append(dict(frame_steps))
        return out

    engine.auto_dimmer.render, engine.auto_dimmer.fx.render, engine.update = render, steps, update
    analyzer = M.AudioAnalyzer()
    inner_process = analyzer.process_chunk

    async def process(chunk):
        out = await inner_process(chunk)
        trace.status.append(analyzer.show_energy.status())
        return out

    analyzer.process_chunk = process
    asyncio.run(M.run_track(track, engine=engine, analyzer=analyzer))
    return trace


def _meter(samples: np.ndarray) -> List[Dict]:
    """Through the real analyser only: the meter's status on every block."""
    analyzer = M.AudioAnalyzer()
    x = _usable(samples)

    async def run() -> List[Dict]:
        out = []
        for start in range(0, len(x), SA.CHUNK_SIZE):
            await analyzer.process_chunk(x[start:start + SA.CHUNK_SIZE])
            meter = analyzer.show_energy
            status = meter.status()
            status["_t"] = (start + SA.CHUNK_SIZE) / SA.SAMPLE_RATE
            status["_send_correction_63"] = meter.NOMINAL_REF_DBFS - meter.send_ref_db
            status["_weight"] = meter.master_weight
            status["_correction"] = meter.send_correction_db
            out.append(status)
        return out

    return asyncio.run(run())


@pytest.fixture(scope="module")
def loud() -> Dict[str, object]:
    plan = _set(_loud_master())
    return {"plan": plan,
            "before": _play(plan.track, before_63=True),
            0.0: _play(plan.track),
            -18.0: _play(plan.track.with_gain_db(-18.0))}


@pytest.fixture(scope="module")
def harder() -> Dict[str, object]:
    plan = _set(_harder_master())
    return {"plan": plan, "before": _play(plan.track, before_63=True), 0.0: _play(plan.track)}


# ---------------------------------------------------------------------------
# (1) A loud master's drop is as bright as before #63
# ---------------------------------------------------------------------------


def test_a_loud_master_drop_is_as_bright_as_before_63_at_the_normal_level(loud):
    plan, before, now = loud["plan"], loud["before"], loud[0.0]
    for span in (plan.first("drop"), plan.second("drop")):
        was, rig = before.mean(span), now.mean(span)
        assert was > 0.35, was                       # the record really is a bright one
        assert rig >= (1.0 - WITHIN) * was, (span, was, rig)
        assert rig <= (1.0 + WITHIN) * was, (span, was, rig)   # lifted to it, not past it


def test_a_harder_master_is_as_bright_as_before_63_too(harder):
    plan, before, now = harder["plan"], harder["before"], harder[0.0]
    span = plan.second("drop")
    was, rig = before.mean(span), now.mean(span)
    assert rig >= (1.0 - WITHIN) * was and rig <= (1.0 + WITHIN) * was, (was, rig)


def test_at_minus_18_dB_the_learned_drop_is_as_bright_as_at_the_normal_level(loud):
    """Gain free: once the send is learned, -18 dB renders what 0 dB renders,
    and that is as bright as 0 dB was before #63."""
    plan = loud["plan"]
    span = plan.second("drop")
    was, at_0, at_18 = loud["before"].mean(span), loud[0.0].mean(span), loud[-18.0].mean(span)
    assert at_18 >= (1.0 - WITHIN) * was, (was, at_18)
    assert at_18 == pytest.approx(at_0, abs=0.01), (at_0, at_18)


def test_the_rest_of_a_loud_master_is_back_to_its_old_level_not_past_it(loud):
    """Intro, build and breakdown: no section brighter than before #63."""
    plan, before, now = loud["plan"], loud["before"], loud[0.0]
    for name in ("intro", "build", "breakdown"):
        span = plan.second(name)
        assert now.mean(span) <= (1.0 + WITHIN) * before.mean(span) + 0.005, (name, before.mean(span), now.mean(span))


def test_a_loud_master_is_not_a_flat_full_on_rig(loud):
    plan, now = loud["plan"], loud[0.0]
    drop = now.mean(plan.second("drop"))
    assert drop <= 0.6, drop
    for name in ("intro", "breakdown"):
        assert now.mean(plan.second(name)) <= 0.35 * drop, name
    rig = np.asarray(now.rig)[now.at(*plan.second("drop"))]
    assert np.percentile(rig, 95) - np.percentile(rig, 5) >= 0.3


def test_the_meter_reads_the_mastering_not_the_gain(loud):
    """The loud part's peaks over its loudness, and the weight, are the same at 0 and -18 dB."""
    plan = loud["plan"]
    mid = int((plan.second("drop")[0] + 5.0) / (SA.CHUNK_SIZE / SA.SAMPLE_RATE))
    end = int(plan.music_end / (SA.CHUNK_SIZE / SA.SAMPLE_RATE)) - 2
    for gain in (0.0, -18.0):
        status = loud[gain].status
        assert status[end]["master_weight"] == pytest.approx(1.0, abs=0.01), gain
        assert 6.0 < status[mid]["plr_db"] < GainFreeEnergy.MASTER_PLR_LOUD_DB, gain
    a, b = loud[0.0].status[mid]["plr_db"], loud[-18.0].status[mid]["plr_db"]
    assert a is not None and b is not None
    assert a == pytest.approx(b, abs=0.05)
    pa = loud[0.0].status[-1]["peak_send_db"]
    pb = loud[-18.0].status[-1]["peak_send_db"]
    assert pa - pb == pytest.approx(18.0, abs=0.1)


# ---------------------------------------------------------------------------
# (2) Dynamic and quiet records are not lifted
# ---------------------------------------------------------------------------


def _twice(track: SA.SyntheticTrack) -> np.ndarray:
    one = _usable(track.samples)
    return np.concatenate([one, one])


@pytest.mark.parametrize("gain", [0.0, -18.0])
def test_a_dynamic_record_is_rendered_exactly_as_63_renders_it(gain):
    statuses = _meter(_twice(_dynamic_record()) * np.float32(10.0 ** (gain / 20.0)))
    assert statuses[-1]["send_learned"], gain                    # the learning really ran
    assert any(s["plr_db"] is not None and s["plr_db"] > GainFreeEnergy.MASTER_PLR_DYNAMIC_DB
               for s in statuses), gain
    assert max(s["_weight"] for s in statuses) == 0.0, gain
    for s in statuses:
        assert s["_correction"] == max(-GainFreeEnergy.SEND_CORRECTION_MAX_DB,
                                       min(GainFreeEnergy.SEND_CORRECTION_MAX_DB, s["_send_correction_63"]))


def test_the_drop_contract_track_is_rendered_exactly_as_63_renders_it():
    """The musical contracts' intro/build/drop track (one pass, as they play it)."""
    statuses = _meter(SA.intro_build_drop_track().samples)
    assert statuses[-1]["send_learned"]
    assert max(s["_weight"] for s in statuses) == 0.0
    assert all(s["_correction"] == s["_send_correction_63"] for s in statuses)


def test_a_quiet_record_is_not_lifted():
    statuses = _meter(np.tile(SA.sparse_quiet_track().samples, 3))
    assert max(s["_weight"] for s in statuses) == 0.0


def test_a_dynamic_record_after_a_loud_master_is_handed_back_to_63():
    """The weight holds across records (like the send), so a dynamic record
    straight after a loud master starts on the loud master's rendering, never
    brighter than it was before #63 by more than the master's own peak
    headroom, and is measured against itself once its loud part is heard."""
    loud = _usable(_loud_master().samples)
    statuses = _meter(np.concatenate([loud, _usable(_dynamic_record().samples)]))
    start = len(loud) / SA.SAMPLE_RATE
    after = [s for s in statuses if s["_t"] >= start and s["music"]]
    over = max(s["_correction"] - max(s["_send_correction_63"], 0.0) for s in after)
    assert over <= 2.0, over
    assert after[-1]["_weight"] < 0.05
    assert after[-1]["_correction"] == pytest.approx(after[-1]["_send_correction_63"], abs=0.2)


# ---------------------------------------------------------------------------
# (3) #63's properties hold on the lifted record
# ---------------------------------------------------------------------------


def test_silence_after_a_loud_master_is_no_music_and_dark(loud):
    plan = loud["plan"]
    for gain in (0.0, -18.0):
        trace = loud[gain]
        tail = trace.at(plan.music_end + 1.5, float("inf"))
        assert tail.size > 60, gain
        assert max(np.asarray(trace.level)[tail]) == 0.0, gain
        assert all(v == 0.0 for i in tail for v in trace.dimmers[i].values()), gain
        assert trace.status[-1]["master_weight"] == pytest.approx(1.0, abs=0.01)   # held, not reset


def test_a_real_quiet_to_loud_change_still_changes_brightness(loud):
    plan = loud["plan"]
    for gain in (0.0, -18.0):
        trace = loud[gain]
        breakdown, drop = trace.mean(plan.second("breakdown")), trace.mean(plan.second("drop"))
        build = trace.mean(plan.second("build"))
        assert drop >= 3.0 * breakdown and drop - build >= 0.1, (gain, breakdown, build, drop)


def test_a_build_cannot_brighten_its_own_drop(loud):
    """The correction the drop renders at is the record's steady one: whatever
    the build did to the learned peaks, the drop is never lit above it by more
    than #63's own bound for this property (its drop-contract track's
    correction stays under +0.25 dB). Measured: the build holds the correction
    exactly (the peak send's last dB brightens only while the window holds the
    loud part); inside the drop the window still mixes in the build's peaks,
    and the correction drifts up to +0.11 dB over the steady value before the
    drop's own peaks fill it."""
    plan = loud["plan"]
    status = loud[0.0].status
    dt = SA.CHUNK_SIZE / SA.SAMPLE_RATE
    steady = status[int((plan.pass_s - 1.0) / dt)]["send_correction_db"]
    lo, hi = plan.second("drop", trim=0.0)
    drop = [s["send_correction_db"] for s in status[int(lo / dt):int(hi / dt)]]
    assert max(drop) <= steady + 0.25, (steady, max(drop))
    lo_b, hi_b = plan.second("build", trim=0.0)
    build = [s["send_correction_db"] for s in status[int(lo_b / dt):int(hi_b / dt)]]
    assert max(build) <= steady + 0.01, (steady, max(build))


def test_fixtures_off_in_an_effect_step_read_exactly_zero(loud):
    for gain in (0.0, -18.0):
        trace = loud[gain]
        off = 0
        for steps, out in zip(trace.steps, trace.auto):
            for fid, step in steps.items():
                if fid in out and step == 0.0:
                    off += 1
                    assert out[fid] == 0.0, (gain, fid, out[fid])
        assert off > 1000, gain


def test_the_lift_adds_no_latency_at_the_meter():
    """The correction is a slow scale on the block's own level: a step in the
    music is a step in `level_energy` on that same block (0 ms added)."""
    meter = GainFreeEnergy()
    meter.send_ref_db, meter.peak_send_db, meter.master_weight = -7.3, -0.45, 1.0
    meter.send_learned = True
    rng = np.random.default_rng(64)
    quiet = rng.standard_normal(4 * SA.SAMPLE_RATE) * 10.0 ** (-30.0 / 20.0)
    loud = rng.standard_normal(SA.SAMPLE_RATE) * 10.0 ** (-18.0 / 20.0)
    x = np.concatenate([quiet, loud])
    levels = []
    for start in range(0, len(x) - SA.CHUNK_SIZE + 1, SA.CHUNK_SIZE):
        block = x[start:start + SA.CHUNK_SIZE]
        meter.update(float(np.sqrt(np.mean(block ** 2))), SA.CHUNK_SIZE / SA.SAMPLE_RATE,
                     peak=float(np.max(np.abs(block))))
        levels.append(meter.level_energy)
    first = len(quiet) // SA.CHUNK_SIZE
    assert levels[first] / levels[first - 1] == pytest.approx(10.0 ** (12.0 / 20.0), rel=0.25)


def _landing_s(trace: Trace, plan: Set) -> float:
    """When the rig crosses halfway from the second build's end to the second drop."""
    start = plan.pass_s + plan.sections["drop"][0]
    rig, times = np.asarray(trace.rig), np.asarray(trace.t)
    low = rig[trace.at(start - 4.0, start)].mean()
    high = rig[trace.at(start + 0.5, start + 8.0)].mean()
    after = np.nonzero((times >= start - 0.5) & (rig >= 0.5 * (low + high)))[0]
    assert after.size, (low, high)
    return float(times[after[0]])


def test_the_drop_lands_when_it_did_before_63(loud):
    plan = loud["plan"]
    before = _landing_s(loud["before"], plan)
    for gain in (0.0, -18.0):
        assert abs(_landing_s(loud[gain], plan) - before) <= 0.05, gain
