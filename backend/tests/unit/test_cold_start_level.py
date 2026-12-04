"""Backlog #69: a quiet send renders like the normal one within 30 s of music.

Before #69 the send (#63) was learned only once the prior headroom had faded
(PRIOR_HOLD_S + PRIOR_FADE_S, 60 s on a record that never shows 9 dB of
contrast) and a quieter send waited SEND_DOWN_HOLD_S more: a -18 dB line-in
rendered the first 60-130 s of a real record dim (docs/REAL_RECORD_BENCH.md).
Now the send is taken from the window once, on a cold start, after
SEED_MUSIC_S of real music over a flat window (`GainFreeEnergy._seed_send`).

Synthetic numpy audio through the real analyser (and, for the rig, the venue
engine), nothing downloaded:

- a loud master: the club arc's drop, looped (wall to wall, peaks near full scale);
- a dynamic record: the house drum pattern, looped (peaks at -9 dBFS);
- a quiet record: the sparse trio;
- silence and room tone before the music.
"""

from __future__ import annotations

import asyncio
from typing import Dict, List

import numpy as np
import pytest

from app.services.audio.energy_reference import GainFreeEnergy
from tests.musical import metrics as M
from tests.musical import synthetic_audio as SA

LOOK_SEED = 69
MUSIC_S = 50.0
MATCH_BY_S = 30.0
DT = SA.CHUNK_SIZE / SA.SAMPLE_RATE


def _usable(x: np.ndarray) -> np.ndarray:
    return np.asarray(x[:(len(x) // SA.CHUNK_SIZE) * SA.CHUNK_SIZE], dtype=np.float32)


def _loop(x: np.ndarray, seconds: float) -> np.ndarray:
    x = _usable(x)
    n = int(seconds * SA.SAMPLE_RATE)
    return _usable(np.tile(x, int(np.ceil(n / len(x))))[:n])


def _noise(seconds: float, dbfs: float, seed: int = 5) -> np.ndarray:
    rng = np.random.default_rng(seed)
    x = rng.standard_normal(int(seconds * SA.SAMPLE_RATE))
    return _usable(x / np.sqrt(np.mean(x ** 2)) * 10.0 ** (dbfs / 20.0))


def _gain(x: np.ndarray, db: float) -> np.ndarray:
    return x if db == 0.0 else np.asarray(x * np.float32(10.0 ** (db / 20.0)), dtype=np.float32)


def _loud_master(seconds: float = MUSIC_S) -> np.ndarray:
    """Eight whole bars from inside the club arc's drop, looped: a steady loud
    master with no impact at the seam (no drop for D11 to anticipate), like the
    five real records' first 150 s."""
    arc = SA.club_arc_track()
    bar = int(round(4 * 60.0 / arc.bpm * arc.sample_rate))
    start = int(arc.drop_sample) + 2 * bar
    return _loop(arc.samples[start:start + 8 * bar], seconds)


def _dynamic(seconds: float = MUSIC_S) -> np.ndarray:
    return _loop(SA.drum_pattern_track("house").samples, seconds)


def _meter(x: np.ndarray) -> List[Dict]:
    """The meter's status on every block, through the real analyser."""
    analyzer = M.AudioAnalyzer()

    async def run() -> List[Dict]:
        out = []
        for start in range(0, len(x), SA.CHUNK_SIZE):
            await analyzer.process_chunk(x[start:start + SA.CHUNK_SIZE])
            meter = analyzer.show_energy
            status = meter.status()
            status["_t"] = (start + SA.CHUNK_SIZE) / SA.SAMPLE_RATE
            status["_rms"] = float(analyzer.rms_energy)
            status["_raw"] = min(1.0, 2.0 * status["_rms"])
            status["_level"] = meter.level_energy
            status["_correction"] = meter.send_correction_db
            status["_correction_63"] = meter.NOMINAL_REF_DBFS - meter.send_ref_db
            out.append(status)
        return out

    return asyncio.run(run())


def _seeded_at(statuses: List[Dict]) -> float:
    return next((s["_t"] for s in statuses if s["send_seeded"]), float("inf"))


# ---------------------------------------------------------------------------
# (1) The rig: -18 dB renders as 0 dB from 30 s after the music starts
# ---------------------------------------------------------------------------

# The rig is compared from music at 0 s. Measured: after any lead-in (digital
# zeros or -70 dB noise) the beat clock settles a few ms apart between the two
# gains, so pulsing looks differ by about 0.002 frame by frame (over #63's
# 0.001 median) with the level identical; with the music from 0 s the median is
# 0.000. That is the clock's history, not the level (docs/REAL_RECORD_BENCH.md,
# #69 limits). Silence before the music is covered on the meter below.
LEAD_IN_S = 0.0
TAIL_S = 4.0


def _play(x: np.ndarray) -> Dict[str, list]:
    """One cold boot. D11 (smart hits) is off: its build watch reads the
    analyser's raw bass, mid and high, which follow the fader, so its drop plans
    differ by gain whatever the send (measured on this loop: two pre-drop
    blackouts at 40 and 56 s at 0 dB only, identical from 60 s; with D11 off the
    rig agrees to 0.0001 per fixture from 30 s). That is a #61 limit of D11, not
    the level this test is about (docs/REAL_RECORD_BENCH.md, #69 limits)."""
    engine = M.build_venue_engine(look_seed=LOOK_SEED)
    engine.smart_hits.configure(enabled=False)
    trace: Dict[str, list] = {"t": [], "dimmers": [], "level": [], "steps": [], "auto": []}
    inner_update, inner_render, inner_steps = engine.update, engine.auto_dimmer.render, engine.auto_dimmer.fx.render
    frame_auto: Dict[str, float] = {}
    frame_steps: Dict[str, float] = {}

    def steps(*args, **kwargs):
        levels = inner_steps(*args, **kwargs)
        frame_steps.update({str(f): float(v) for f, v in levels.items()})
        return levels

    def render(*args, **kwargs):
        levels = inner_render(*args, **kwargs)
        frame_auto.update({str(f): float(v) for f, v in levels.items()})
        return levels

    def update(*args, **kwargs):
        frame_auto.clear()
        frame_steps.clear()
        out = inner_update(*args, **kwargs)
        trace["t"].append(float(engine.time))
        trace["dimmers"].append({str(f): float(x.dimmer) for f, x in engine.fixtures.fixtures.items()})
        trace["level"].append(float(engine.level_energy()))
        trace["auto"].append(dict(frame_auto))
        trace["steps"].append(dict(frame_steps))
        return out

    engine.auto_dimmer.render, engine.auto_dimmer.fx.render, engine.update = render, steps, update
    track = SA.SyntheticTrack(name="cold_start", samples=x, sample_rate=SA.SAMPLE_RATE, bpm=128.0, beat_samples=())
    asyncio.run(M.run_track(track, engine=engine))
    return trace


@pytest.fixture(scope="module")
def plays() -> Dict[float, Dict[str, list]]:
    """The loud master from a cold start, then silence, at 0 and -18 dB."""
    music = np.concatenate([_loud_master(), np.zeros(int(TAIL_S * SA.SAMPLE_RATE) // SA.CHUNK_SIZE * SA.CHUNK_SIZE,
                                                     dtype=np.float32)])
    return {gain: _play(_gain(music, gain)) for gain in (0.0, -18.0)}


def test_minus_18_db_renders_the_same_per_fixture_intensities_by_30_s(plays):
    """#63's per-fixture checks (tests/test_gain_free_brightness.py), from 30 s
    after the music starts instead of on a second pass."""
    ref, other = plays[0.0], plays[-18.0]
    fids = sorted(ref["dimmers"][0])
    times = np.asarray(ref["t"])
    idx = np.nonzero((times >= LEAD_IN_S + MATCH_BY_S) & (times < LEAD_IN_S + MUSIC_S - 1.0))[0]
    assert idx.size > 600
    a = np.asarray([[d.get(f, 0.0) for f in fids] for d in ref["dimmers"]])[idx]
    b = np.asarray([[d.get(f, 0.0) for f in fids] for d in other["dimmers"]])[idx]
    assert a.mean() > 0.05, a.mean()                       # the rig really is lit
    diff = np.abs(b - a)
    means = np.abs(b.mean(axis=0) - a.mean(axis=0))
    assert means.max() <= 0.02, dict(zip(fids, np.round(means, 4)))
    assert np.median(diff) <= 0.001
    assert diff.mean() <= 0.025
    assert b.mean() == pytest.approx(a.mean(), rel=0.03, abs=0.002)
    level_a, level_b = np.asarray(ref["level"])[idx], np.asarray(other["level"])[idx]
    assert np.max(np.abs(level_b - level_a)) <= 0.005


def test_before_the_seed_minus_18_db_was_still_dim(plays):
    """The control: in the first seconds the send is not known, and -18 dB
    renders at the raw level, as before (so the match above is the seed's)."""
    ref, other = plays[0.0], plays[-18.0]
    times = np.asarray(ref["t"])
    early = np.nonzero((times >= LEAD_IN_S + 5.0) & (times < LEAD_IN_S + 15.0))[0]
    a, b = np.asarray(ref["level"])[early].mean(), np.asarray(other["level"])[early].mean()
    assert b < 0.2 * a, (a, b)


def test_silence_after_the_seed_is_dark_and_off_fixtures_read_zero(plays):
    """A seeded send never lights silence, and an effect step's off fixture is exactly 0.0."""
    for gain, trace in plays.items():
        times = np.asarray(trace["t"])
        lead = np.nonzero(times >= MUSIC_S + 1.5)[0]
        assert lead.size > 100
        assert max(np.asarray(trace["level"])[lead]) == 0.0, gain
        assert all(v == 0.0 for i in lead for v in trace["dimmers"][i].values()), gain
        off = 0
        for steps, out in zip(trace["steps"], trace["auto"]):
            for fid, step in steps.items():
                if fid in out and step == 0.0:
                    off += 1
                    assert out[fid] == 0.0, (gain, fid, out[fid])
        assert off > 100, (gain, off)


# ---------------------------------------------------------------------------
# (2) The meter: when and what the seed takes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("record", ["loud master", "dynamic"])
def test_both_gains_take_the_send_the_faders_step_apart_within_30_s(record):
    x = _loud_master() if record == "loud master" else _dynamic()
    at0, at18 = _meter(x), _meter(_gain(x, -18.0))
    seed0, seed18 = _seeded_at(at0), _seeded_at(at18)
    assert GainFreeEnergy.SEED_MUSIC_S <= seed0 <= MATCH_BY_S - 5.0, seed0
    assert seed18 <= MATCH_BY_S - 5.0, seed18
    late = [i for i, s in enumerate(at0) if s["_t"] >= MATCH_BY_S]
    gaps = [at18[i]["_correction"] - at0[i]["_correction"] for i in late]
    assert min(gaps) == pytest.approx(18.0, abs=0.1) and max(gaps) == pytest.approx(18.0, abs=0.1), (min(gaps), max(gaps))
    if record == "loud master":
        # Both copies seed on the same block: exactly the step apart from then on.
        assert seed0 == seed18
        assert max(abs(g - 18.0) for g in gaps) <= 0.01


def test_silence_before_the_music_does_not_seed_or_count():
    """The seed counts music only: 15 s of near silence first moves it by 15 s,
    the level reads 0 through it, and the send is not taken from it."""
    music = _loud_master(40.0)
    plain = _meter(music)
    lead = _meter(np.concatenate([_noise(15.0, -70.0), music]))
    quiet = [s for s in lead if s["_t"] < 15.0]
    assert all(not s["music"] and s["_level"] == 0.0 and not s["send_learned"] for s in quiet)
    assert _seeded_at(lead) - 15.0 == pytest.approx(_seeded_at(plain), abs=2 * DT)
    # The same send, to within the short-term level's warm-up from the lead-in
    # (it starts from -70 dB rather than from nothing): 0.25 dB, about #63's 3%.
    seeded = next(s for s in lead if s["send_seeded"])
    first = next(s for s in plain if s["send_seeded"])
    assert seeded["send_ref_db"] == pytest.approx(first["send_ref_db"], abs=0.25)


def test_room_tone_over_the_floor_never_seeds():
    """A steady noise just over the floor has no onsets: it is not real music,
    is never taken for the send, and renders exactly the raw level (#63's cold start)."""
    statuses = _meter(_noise(40.0, GainFreeEnergy.NOISE_FLOOR_DBFS + 5.0))
    assert any(s["music"] for s in statuses)
    assert not any(s["send_learned"] for s in statuses)
    for s in statuses:
        if s["music"]:
            assert s["_level"] == pytest.approx(s["_raw"], rel=1e-6, abs=1e-6)


def test_a_record_that_shows_its_contrast_is_learned_as_before():
    """An intro under a louder build and drop (the club arc) is not seeded: its
    window is not flat by SEED_MUSIC_S, and #63's heard-loud path, with its
    brightening hold, learns it as it did."""
    statuses = _meter(_usable(SA.club_arc_track().samples))
    assert not any(s["send_seeded"] for s in statuses)
    assert statuses[-1]["send_learned"]


# ---------------------------------------------------------------------------
# (3) #64: loud and quiet masters
# ---------------------------------------------------------------------------


def test_a_loud_master_renders_near_its_raw_level_at_0_db_once_seeded():
    """#64: a released loud master at the normal level is as bright as before
    #63. The seed takes the mastering too, so it is not dimmed until the
    weight wakes (#64's 10% bound on the drop, on the level)."""
    statuses = _meter(_loud_master())
    seeded = [s for s in statuses if s["send_seeded"] and s["music"]]
    assert seeded
    assert seeded[0]["master_weight"] == pytest.approx(1.0, abs=0.01)
    level = np.mean([s["_level"] for s in seeded])
    raw = np.mean([s["_raw"] for s in seeded])
    assert level == pytest.approx(raw, rel=0.10), (level, raw)


@pytest.mark.parametrize("gain", [0.0, -18.0])
def test_a_dynamic_record_is_seeded_exactly_as_63_would_render_it(gain):
    """Weight 0 throughout: the correction is #63's own, from the seeded send."""
    statuses = _meter(_gain(_dynamic(), gain))
    assert any(s["send_seeded"] for s in statuses)
    assert max(s["master_weight"] for s in statuses) == 0.0
    for s in statuses:
        assert s["_correction"] == pytest.approx(s["_correction_63"], abs=1e-9)


def test_a_quiet_record_is_not_brightened_past_its_own_settled_level():
    """Gain free, a quiet record is measured against itself (#63 did so once
    trusted, 80 s in). The seed only gets there sooner: never past the level it
    settles at, and with no mastering lift."""
    statuses = _meter(np.tile(_usable(SA.sparse_quiet_track().samples), 4))
    assert any(s["send_seeded"] for s in statuses)
    assert max(s["master_weight"] for s in statuses) == 0.0
    settled = statuses[-1]["_correction"]
    seeded = [s["_correction"] for s in statuses if s["send_seeded"]]
    assert max(seeded) <= settled + 0.25, (max(seeded), settled)


# ---------------------------------------------------------------------------
# (4) The music still moves the rig, on the same block
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("gain", [0.0, -18.0])
def test_a_quiet_to_loud_section_change_after_the_seed_still_brightens_at_once(gain):
    """After the seed the correction is a slow scale: the dynamic record's
    drums into the loud master's drop (about 9 dB louder, another timbre) steps
    `level_energy` on the very block the music steps (0 ms added), by the raw
    step (up to full scale), and the loud section reads brighter."""
    quiet, loud = _dynamic(30.0), _loud_master(10.0)
    statuses = _meter(_gain(np.concatenate([quiet, loud]), gain))
    first = len(quiet) // SA.CHUNK_SIZE
    assert statuses[first - 1]["send_seeded"]
    before, at = statuses[first - 1], statuses[first]
    assert at["_correction"] == pytest.approx(before["_correction"], abs=0.05)
    expected = min(1.0, before["_level"] * at["_rms"] / before["_rms"])
    assert at["_level"] == pytest.approx(expected, rel=0.02)
    assert at["_level"] >= 2.0 * before["_level"]
    q = np.mean([s["_level"] for s in statuses[first - int(8 / DT):first]])
    lo = np.mean([s["_level"] for s in statuses[first + int(1 / DT):]])
    assert lo >= 2.0 * q, (q, lo)
