"""Backlog #61: energy tiers that do not depend on the input gain.

The same club arc (calm intro, build with a riser and a snare roll, drop,
breakdown) is played through the real analyser and the venue engine at 0, -6,
-12 and -18 dB, and the show has to make the same choices at every gain: the
same sections, the same energy tiers, the same D5 dimmer looks, D11's drop hit
on the downbeat. Silence and noise at the noise floor are no music, and a cut
from a quiet record to a loud one (and back) re-settles within 8 s.

Synthetic numpy audio only (tests/musical), nothing downloaded.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import pytest

from app.services.audio.energy_reference import GainFreeEnergy
from app.services.effects import busking
from app.services.effects import dimmer_hits as H
from tests.musical import metrics as M
from tests.musical import synthetic_audio as SA

GAINS_DB = (0.0, -6.0, -12.0, -18.0)
BOUNDARY_TOLERANCE_S = 1.0
SETTLE_S = 8.0


# ---------------------------------------------------------------------------
# Playing a track and keeping what the show decided on every frame
# ---------------------------------------------------------------------------


@dataclass
class Trace:
    t: List[float] = field(default_factory=list)
    section: List[str] = field(default_factory=list)
    tier: List[str] = field(default_factory=list)
    d5: List[Optional[Tuple[str, str, str]]] = field(default_factory=list)
    strobe_open: List[bool] = field(default_factory=list)
    show_energy: List[float] = field(default_factory=list)
    reference_db: List[Optional[float]] = field(default_factory=list)
    dimmers: List[Dict[str, float]] = field(default_factory=list)
    hits: Dict[str, int] = field(default_factory=dict)
    last_drop: Optional[H.HitRecord] = None
    result: Optional[M.RunResult] = None
    energy_status: Dict = field(default_factory=dict)

    def at(self, start: float, end: float) -> np.ndarray:
        times = np.asarray(self.t)
        return np.nonzero((times >= start) & (times < end))[0]


def _play(track: SA.SyntheticTrack) -> Trace:
    engine = M.build_venue_engine()
    trace = Trace()
    inner = engine.update

    def update(*args, **kwargs):
        out = inner(*args, **kwargs)
        current = engine.auto_dimmer.director.current
        trace.t.append(float(engine.time))
        trace.section.append(M._engine_section(engine))
        trace.tier.append(engine.busk_energy.name)
        trace.d5.append((current.family, current.situation, current.effect) if current is not None else None)
        trace.strobe_open.append(bool(engine.restraint.allows(busking.STROBE)))
        trace.show_energy.append(float(engine.show_energy()))
        trace.reference_db.append(engine.show_energy_status()["reference_db"])
        trace.dimmers.append({str(fid): float(f.dimmer) for fid, f in engine.fixtures.fixtures.items()})
        return out

    engine.update = update
    analyzer = M.AudioAnalyzer()
    trace.result = asyncio.run(M.run_track(track, engine=engine, analyzer=analyzer))
    trace.energy_status = analyzer.show_energy.status()
    trace.hits = dict(engine.smart_hits.counts)
    trace.last_drop = engine.smart_hits.last_drop
    return trace


def _changes(trace: Trace, values: Sequence) -> List[Tuple[float, object]]:
    """(time, new value) at every change, the opening value first at its time."""
    out: List[Tuple[float, object]] = []
    last = object()
    for t, value in zip(trace.t, values):
        if value != last:
            out.append((t, value))
            last = value
    return out


def _assert_same_timeline(name: str, reference: List[Tuple[float, object]],
                          other: List[Tuple[float, object]], gain: float) -> None:
    ref_values = [v for _, v in reference]
    other_values = [v for _, v in other]
    assert other_values == ref_values, (
        f"{name} at {gain:+g} dB: {other} differs from 0 dB: {reference}")
    for (t0, v), (t1, _) in zip(reference, other):
        assert abs(t1 - t0) <= BOUNDARY_TOLERANCE_S, (
            f"{name} '{v}' at {gain:+g} dB lands at {t1:.2f} s, at 0 dB at {t0:.2f} s")


@pytest.fixture(scope="module")
def arc() -> SA.SyntheticTrack:
    return SA.club_arc_track()


@pytest.fixture(scope="module")
def runs(arc) -> Dict[float, Trace]:
    """The arc at every gain, played once for the whole module."""
    return {gain: _play(arc if gain == 0.0 else arc.with_gain_db(gain)) for gain in GAINS_DB}


def _bounds(track: SA.SyntheticTrack) -> Dict[str, Tuple[float, float]]:
    sr = float(track.sample_rate)
    build = SA.LEAD_IN_S + 8 * 4 * 60.0 / track.bpm
    drop = track.drop_time
    breakdown = track.tempo_change_sample / sr
    return {"intro": (2.0, build), "build": (build, drop), "drop": (drop, breakdown),
            "breakdown": (breakdown, track.duration_s)}


# ---------------------------------------------------------------------------
# The same show at every gain
# ---------------------------------------------------------------------------


def test_the_same_sections_at_every_gain(runs):
    reference = _changes(runs[0.0], runs[0.0].section)
    assert [v for _, v in reference] == ["verse", "buildup", "drop", "chorus", "verse"], reference
    for gain in GAINS_DB[1:]:
        _assert_same_timeline("section", reference, _changes(runs[gain], runs[gain].section), gain)


def test_the_same_energy_tiers_at_every_gain(runs):
    reference = _changes(runs[0.0], runs[0.0].tier)
    for gain in GAINS_DB[1:]:
        _assert_same_timeline("energy tier", reference, _changes(runs[gain], runs[gain].tier), gain)


def test_the_same_d5_dimmer_looks_at_every_gain(runs):
    def looks(trace: Trace):
        return _changes(trace, [None if d is None else (d[0], d[2]) for d in trace.d5])

    reference = looks(runs[0.0])
    families = [v[0] for _, v in reference if v is not None]
    assert families[:2] == ["verse", "build"] and "drop" in families, reference
    for gain in GAINS_DB[1:]:
        _assert_same_timeline("D5 look", reference, looks(runs[gain]), gain)


def test_the_tier_energy_does_not_move_with_the_fader(runs):
    reference = np.asarray(runs[0.0].show_energy)
    for gain in GAINS_DB[1:]:
        other = np.asarray(runs[gain].show_energy)
        n = min(len(reference), len(other))
        assert np.max(np.abs(other[:n] - reference[:n])) < 0.02, gain


def test_the_reference_follows_the_fader_exactly(runs):
    """The reference moves dB for dB with the input; that is what cancels it."""
    end = {gain: runs[gain].reference_db[-1] for gain in GAINS_DB}
    for gain in GAINS_DB[1:]:
        assert end[gain] == pytest.approx(end[0.0] + gain, abs=0.05), end


@pytest.mark.parametrize("gain", GAINS_DB)
def test_the_drop_is_hit_on_its_downbeat_and_opens_the_top_tiers(runs, arc, gain):
    trace = runs[gain]
    bounds = _bounds(arc)
    beat_s = 60.0 / arc.bpm
    assert trace.hits.get(H.DROP, 0) == 1, trace.hits
    assert trace.last_drop is not None
    assert abs(trace.last_drop.t - arc.drop_time) <= 0.25 * beat_s, (trace.last_drop.t, arc.drop_time)
    # The build reaches the top tier before the drop, and the drop holds it.
    build = trace.at(*bounds["build"])
    assert "high" in {trace.tier[i] for i in build}
    drop = trace.at(bounds["drop"][0] + 2.0, bounds["drop"][1])
    assert {trace.tier[i] for i in drop} == {"high"}
    # The strobe tier is open for the drop (the restraint budget's reserve).
    assert all(trace.strobe_open[i] for i in trace.at(bounds["drop"][0] + 1.0, bounds["drop"][0] + 6.0))


def test_at_full_level_the_calm_intro_is_not_the_top_tier(runs, arc):
    trace = runs[0.0]
    intro = trace.at(*_bounds(arc)["intro"])
    assert {trace.tier[i] for i in intro} == {"calm"}
    looks = {trace.d5[i] for i in intro if trace.d5[i] is not None}
    assert looks and all(look[1] == "calm" for look in looks), looks
    assert not any(trace.strobe_open[i] for i in intro)


def test_the_breakdown_comes_back_down(runs, arc):
    for gain in GAINS_DB:
        trace = runs[gain]
        start, end = _bounds(arc)["breakdown"]
        late = trace.at(start + 6.0, end)
        assert {trace.tier[i] for i in late} == {"calm"}, gain


def test_effects_black_is_still_exactly_zero_on_the_wire(runs):
    """Off fixtures read exactly 0: a dimmer the show set to 0.0 sends DMX 0."""
    trace = runs[-18.0]
    result = trace.result
    assert result is not None and result.frame_count == len(trace.dimmers)
    checked = 0
    for row, dimmers in zip(result.intensity, trace.dimmers):
        for column, fid in enumerate(result.fixture_ids):
            if dimmers.get(fid) == 0.0:
                checked += 1
                assert row[column] == 0.0, fid
    assert checked > 1000


# ---------------------------------------------------------------------------
# No music
# ---------------------------------------------------------------------------


def _noise(seconds: float, dbfs: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    x = rng.standard_normal(int(seconds * SA.SAMPLE_RATE))
    return (x / np.sqrt(np.mean(x ** 2)) * 10.0 ** (dbfs / 20.0)).astype(np.float32)


def test_silence_and_noise_at_the_floor_are_no_music():
    floor = GainFreeEnergy.NOISE_FLOOR_DBFS
    samples = np.concatenate([
        np.zeros(int(6.0 * SA.SAMPLE_RATE), dtype=np.float32),
        _noise(12.0, floor, 1),          # at the floor
        _noise(12.0, floor - 5.0, 2),    # room tone under it
    ])
    track = SA.SyntheticTrack(name="silence_and_noise", samples=samples,
                              sample_rate=SA.SAMPLE_RATE, bpm=0.0, beat_samples=())
    trace = _play(track)
    assert sum(trace.hits.values()) == 0, trace.hits
    assert set(trace.tier) == {"calm"}
    assert not any(trace.strobe_open)
    assert "drop" not in set(trace.section)
    assert max(trace.show_energy) < 0.02  # under the engine's silence line


def test_a_steady_noise_over_the_floor_never_escalates():
    """A hum or an open mic 8 dB over the floor is measured against itself and
    reads bright, but it has no onsets: it stays calm, opens no strobe reserve
    and is never hit."""
    floor = GainFreeEnergy.NOISE_FLOOR_DBFS
    track = SA.SyntheticTrack(name="steady_noise", samples=_noise(60.0, floor + 8.0, 3),
                              sample_rate=SA.SAMPLE_RATE, bpm=0.0, beat_samples=())
    trace = _play(track)
    assert sum(trace.hits.values()) == 0, trace.hits
    assert set(trace.tier) == {"calm"}, _changes(trace, trace.tier)
    assert not any(trace.strobe_open)
    assert all(d is None or d[1] == "calm" for d in trace.d5), set(trace.d5)


# ---------------------------------------------------------------------------
# Track changes
# ---------------------------------------------------------------------------


def _join(parts: Sequence[SA.SyntheticTrack]) -> Tuple[SA.SyntheticTrack, List[float]]:
    chunks, cuts, n = [], [], 0
    for part in parts:
        usable = (len(part.samples) // SA.CHUNK_SIZE) * SA.CHUNK_SIZE
        if n:
            cuts.append(n / float(SA.SAMPLE_RATE))
        chunks.append(np.asarray(part.samples[:usable], dtype=np.float32))
        n += usable
    return SA.SyntheticTrack(name="+".join(p.name for p in parts), samples=np.concatenate(chunks),
                             sample_rate=SA.SAMPLE_RATE, bpm=parts[0].bpm, beat_samples=()), cuts


@pytest.fixture(scope="module")
def quiet_loud_quiet():
    quiet = SA.sparse_quiet_track(duration_s=30.0)                 # about -30 dBFS
    loud = SA.dense_loud_track(bpm=128.0, duration_s=30.0).with_gain_db(8.0)   # about -11 dBFS
    track, cuts = _join([quiet, loud, SA.sparse_quiet_track(duration_s=30.0)])
    return _play(track), cuts, track.duration_s


def test_a_cut_between_records_resettles_within_eight_seconds(quiet_loud_quiet):
    trace, cuts, duration = quiet_loud_quiet
    ends = cuts[1:] + [duration]
    for cut, end in zip(cuts, ends):
        settled = trace.at(end - 4.0, end)
        after = trace.at(cut + SETTLE_S, cut + SETTLE_S + 2.0)
        ref_settled = np.mean([trace.reference_db[i] for i in settled])
        ref_after = np.mean([trace.reference_db[i] for i in after])
        assert abs(ref_after - ref_settled) <= 3.0, (cut, ref_after, ref_settled)
        energy_settled = np.mean([trace.show_energy[i] for i in settled])
        energy_after = np.mean([trace.show_energy[i] for i in after])
        assert abs(energy_after - energy_settled) <= 0.15, (cut, energy_after, energy_settled)


def test_a_jump_in_level_alone_is_no_drop(quiet_loud_quiet):
    trace, _, _ = quiet_loud_quiet
    assert trace.hits.get(H.DROP, 0) == 0, trace.hits
    assert "drop" not in set(trace.section), _changes(trace, trace.section)


# Fader moves on the same music: (time, gain in dB from then on).
FADER_MOVES = ((0.0, -18.0), (10.0, 0.0), (45.0, -12.0), (50.0, 0.0))


def _with_fader(track: SA.SyntheticTrack, moves=FADER_MOVES) -> SA.SyntheticTrack:
    gain = np.ones(len(track.samples), dtype=np.float32)
    for t, db in moves:
        gain[int(t * track.sample_rate):] = 10.0 ** (db / 20.0)
    return SA.SyntheticTrack(name=f"{track.name}+fader", samples=(track.samples * gain).astype(np.float32),
                             sample_rate=track.sample_rate, bpm=track.bpm, beat_samples=track.beat_samples,
                             downbeat_samples=track.downbeat_samples, drop_sample=track.drop_sample,
                             tempo_change_sample=track.tempo_change_sample)


@pytest.fixture(scope="module")
def fader_run(arc) -> Trace:
    return _play(_with_fader(arc))


def test_a_fader_move_alone_moves_no_tier_and_fires_no_drop(runs, arc, fader_run):
    """Same music, only the input level jumps: the show does what it did at 0 dB."""
    reference = runs[0.0]
    _assert_same_timeline("section", _changes(reference, reference.section),
                          _changes(fader_run, fader_run.section), 0.0)
    _assert_same_timeline("energy tier", _changes(reference, reference.tier),
                          _changes(fader_run, fader_run.tier), 0.0)
    # The real drop is still hit, once, on its downbeat; the fader is not hit.
    assert fader_run.hits.get(H.DROP, 0) == 1, fader_run.hits
    assert abs(fader_run.last_drop.t - arc.drop_time) <= 0.25 * 60.0 / arc.bpm


def test_the_music_itself_is_never_taken_for_a_fader_move(runs):
    """The arc's own steps (build, drop, breakdown) change the spectrum too."""
    for gain in GAINS_DB:
        status = runs[gain].energy_status
        assert status["gain_steps"] == 0, (gain, status)


# ---------------------------------------------------------------------------
# The reference on its own (fast)
# ---------------------------------------------------------------------------


def _feed(meter: GainFreeEnergy, levels_db: Sequence[float], dt: float = 0.05, centroid: float = 4000.0):
    out = []
    for db in levels_db:
        out.append(meter.update(10.0 ** (db / 20.0), dt, centroid=centroid))
    return np.asarray(out)


def test_scaling_the_input_scales_nothing():
    rng = np.random.default_rng(61)
    # Both copies stay above the noise floor (-48 dBFS): the quietest scaled
    # level is about -16 - 18 - 8 = -42 dBFS.
    levels = np.concatenate([rng.normal(-16, 2, 400), rng.normal(-4, 2, 600), rng.normal(-12, 2, 300)])
    a = _feed(GainFreeEnergy(), levels)
    b = _feed(GainFreeEnergy(), levels - 18.0)
    assert np.max(np.abs(a - b)) < 1e-9


def test_under_the_noise_floor_is_exactly_zero():
    meter = GainFreeEnergy()
    out = _feed(meter, [GainFreeEnergy.NOISE_FLOOR_DBFS - 1.0] * 200)
    assert np.all(out == 0.0)
    assert meter.relative == 0.0 and not meter.music and meter.reference_db is None


def test_silence_releases_the_reference():
    meter = GainFreeEnergy()
    _feed(meter, [-12.0] * 400)
    assert meter.reference_db is not None
    _feed(meter, [-120.0] * int(GainFreeEnergy.SILENCE_RESET_S / 0.05 + 2))
    assert meter.reference_db is None and meter.last_release == "silence"


def test_status_is_read_only_numbers():
    meter = GainFreeEnergy()
    _feed(meter, [-20.0] * 100)
    status = meter.status()
    assert set(status) >= {"tier_energy", "relative", "reference_db", "music", "noise_floor_db"}
    assert 0.0 <= status["tier_energy"] <= 1.0
