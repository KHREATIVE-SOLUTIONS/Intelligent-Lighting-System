"""Backlog #70: D11's automatic hits do not depend on the input gain.

D11 (smart hits) reads the level against the track (#61), the bands as shares
of the spectrum and the programme level against its own reference: on the same
record at -18 dB and at 0 dB every one of those reaches D11 identical, block for
block. What still split the two plays was the build watch:

- it compared bars on the level against the track, whose reference moves on its
  own (on a flat record the #61 cold-start headroom fades and the level climbs
  8 dB over 40 s). That read as a build on a steady master: #69's pre-drop
  blackouts at 0 dB only. It now compares bars on the raw level with the fader
  moves taken out, whose ratios are the same at any gain and which nothing moves
  by itself;
- it put each block wholly in one bar, the bar of the frame that read it. The
  two gains' beat clocks settle a few ms apart, so a block on a bar line fell in
  different bars, and one kick's block moved a bar's mean by 2-5% against a 3%
  "rising" edge. A block is now placed where it was played and shared across a
  bar line by its overlap.

Synthetic numpy audio through the real analyser and the venue engine, from a
cold boot, nothing downloaded.
"""

from __future__ import annotations

import asyncio
from typing import Dict, List, Optional, Tuple

import numpy as np
import pytest

from app.services.effects import dimmer_hits as H
from tests.musical import metrics as M
from tests.musical import synthetic_audio as SA

BPM = 128.0
FROM_S = 30.0
# Two events are the same hit when they are the same kind this close, in beats
# of the engine's clock (the two plays' clocks settle a few ms apart).
SAME_BEAT = 0.25


def _gain(x: np.ndarray, db: float) -> np.ndarray:
    return x if db == 0.0 else np.asarray(x * np.float32(10.0 ** (db / 20.0)), dtype=np.float32)


def _usable(x: np.ndarray) -> np.ndarray:
    return np.asarray(x[:(len(x) // SA.CHUNK_SIZE) * SA.CHUNK_SIZE], dtype=np.float32)


def quiet_bed(seconds: float = 45.0) -> np.ndarray:
    """A steady pad, -24 dBFS at 0 dB (so -42 at -18 dB, still over the meter's
    -48 dBFS noise floor): music, with nothing in it to hit."""
    rng = SA._rng(71)
    n = int(seconds * SA.SAMPLE_RATE)
    x = SA._pad(n, SA.SAMPLE_RATE, rng, freqs=(110.0, 165.0, 220.0)).astype(np.float64)
    x *= 10.0 ** (-24.0 / 20.0) / max(1e-9, float(np.sqrt(np.mean(x ** 2))))
    return _usable(x)


def play(x: np.ndarray, name: str, levels: Optional[List[Optional[float]]] = None) -> Dict:
    """One cold boot with D11 on: every hit and pre-drop blackout, with its beat.

    `levels`: the send-corrected level (`level_energy`) to render the rig at,
    block by block, in place of this play's own (another play's, recorded in
    `out["levels"]`). Everything else, D11's inputs included, is this play's.
    """
    engine = M.build_venue_engine(look_seed=70)
    assert engine.smart_hits.settings.enabled
    analyzer = M.AudioAnalyzer()
    out: Dict = {"events": [], "drains": 0, "engaged": [], "levels": []}
    state = {"last": None, "black": False}
    inner_update, inner_audio = engine.update, engine.update_audio

    def update_audio(*a, **kw):
        if levels is not None:
            kw["level_energy"] = levels[len(out["levels"])]
        out["levels"].append(kw.get("level_energy"))
        return inner_audio(*a, **kw)

    def update(*a, **kw):
        result = inner_update(*a, **kw)
        hits = engine.smart_hits
        last = hits.last_hit
        if last is not None and last is not state["last"]:
            out["events"].append((float(last.t), last.kind, float(last.beat)))
        state["last"] = last
        plan = hits.plan
        if plan is not None and plan.phase in ("drain", "black"):
            out["drains"] += 1
        black = plan is not None and plan.phase == "black"
        if black and not state["black"]:
            out["events"].append((float(engine.time), "blackout", float(plan.target_beat)))
        state["black"] = black
        out["engaged"].append((float(engine.time), bool(hits.engaged), bool(engine._show_quiet())))
        return result

    engine.update, engine.update_audio = update, update_audio
    track = SA.SyntheticTrack(name=name, samples=x, sample_rate=SA.SAMPLE_RATE, bpm=BPM, beat_samples=())
    asyncio.run(M.run_track(track, engine=engine, analyzer=analyzer))
    out["counts"] = dict(engine.smart_hits.counts)
    return out


def after(events: List[Tuple[float, str, float]], from_s: float) -> List[Tuple[float, str, float]]:
    return sorted(e for e in events if e[0] >= from_s)


def unmatched(a, b) -> Tuple[list, list]:
    """Pair events of the same kind within SAME_BEAT beats; what is left on each side."""
    left, used = [], [False] * len(b)
    for t, kind, beat in a:
        best = None
        for j, (u, k2, beat2) in enumerate(b):
            if not used[j] and k2 == kind and abs(beat2 - beat) <= SAME_BEAT and (
                    best is None or abs(beat2 - beat) < abs(b[best][2] - beat)):
                best = j
        if best is None:
            left.append((round(t, 2), kind, round(beat, 2)))
        else:
            used[best] = True
    return left, [(round(e[0], 2), e[1], round(e[2], 2)) for e, u in zip(b, used) if not u]


# ---------------------------------------------------------------------------
# The build watch itself: ratios of the trend level, blocks shared by overlap
# ---------------------------------------------------------------------------


def _watch(levels: List[float], energies: List[float], scale: float, rolls: bool = True,
           shift: float = 0.0, share: bool = True) -> H.BuildWatch:
    """Feed a BuildWatch 40 blocks a bar: `levels` is each bar's trend level
    (times `scale`, the fader), `energies` each bar's level against the track.
    The last block of each bar is a kick's, three times the level, ending on the
    bar line. Blocks sit on fractional bar positions moved by `shift` bars (a bar
    line voted a little elsewhere); `share=False` gives no span, so each block
    falls wholly in one bar, as before #70."""
    watch = H.BuildWatch()
    t = 0.0
    span = 1.0 / 40.0
    for bar, (lv, en) in enumerate(zip(levels, energies)):
        for i in range(40):
            # A snare roll: the high band steps up on every 8th block.
            high = 0.30 if (rolls and i % 8 == 0) else 0.10
            kick = 3.0 if i == 39 else 0.9
            pos = bar + (i + 1) * span + shift
            watch.observe(H.AudioBlock(t=t, energy=en, high=high, level=lv * kick * scale), pos, "verse",
                          span if share else 0.0)
            t += 0.047
    return watch


def test_a_steady_record_whose_reference_drifts_is_no_build():
    """The meter's own drift (the level against the track climbing 3% a bar on
    a flat record) is not a build: the raw level is flat, so nothing anchors."""
    energies = [0.07 * 1.035 ** i for i in range(16)]
    for scale in (1.0, 10.0 ** (-18.0 / 20.0)):
        watch = _watch([0.3] * 16, energies, scale)
        assert watch.anchor is None and watch.confidence == 0.0, scale


def test_a_real_build_anchors_on_the_same_bar_with_the_same_confidence_at_any_gain():
    """A rising raw level over a snare roll anchors identically at 0, -18 and -30 dB."""
    levels = [0.2] * 4 + [0.2 * 1.08 ** i for i in range(1, 9)]
    energies = [0.2] * 12
    ref = _watch(levels, energies, 1.0)
    assert ref.anchor is not None and ref.confidence >= 0.4 and ref.rise > 0.5
    for db in (-18.0, -30.0):
        other = _watch(levels, energies, 10.0 ** (db / 20.0))
        assert (other.anchor, other.phrase_index) == (ref.anchor, ref.phrase_index), db
        assert other.confidence == pytest.approx(ref.confidence, abs=1e-9), db
        assert other.rise == pytest.approx(ref.rise, abs=1e-9), db


def test_a_bar_line_a_few_ms_elsewhere_moves_a_bar_by_a_sliver_not_a_kick():
    """A kick's block ends on the bar line, and the bar line moves 10 ms (about
    a fifth of a block at 128 BPM) between two plays. Shared by overlap, each
    bar's mean moves by about 1%; placed whole, as before #70, the kick's block
    changes bars and moves them by over 3%, the edge that reads as "rising"."""
    levels = [0.2, 0.32] * 3          # bars that differ, so their kicks do too
    early, late = -0.1 / 40.0, 0.1 / 40.0

    def moved(share: bool) -> float:
        a = _watch(levels, [0.2] * 6, 1.0, shift=early, share=share)
        b = _watch(levels, [0.2] * 6, 1.0, shift=late, share=share)
        pairs = [(sa, sb) for (ba, sa), (bb, sb) in zip(a.history, b.history) if ba == bb and ba >= 1]
        assert len(pairs) >= 3
        return max(abs(sb.mean_level() / sa.mean_level() - 1.0) for sa, sb in pairs)

    assert moved(share=True) < 0.015
    assert moved(share=False) > H.BUILD_RISING_STEP - 1.0


def test_quiet_material_is_still_no_build():
    """The quiet floor still reads the level against the track: a rising bed under it anchors nothing."""
    levels = [0.2 * 1.08 ** i for i in range(12)]
    watch = _watch(levels, [0.05] * 12, 1.0)
    assert watch.anchor is None


def test_without_a_trend_level_or_a_span_the_build_watch_reads_as_before():
    """A source with no gain-free meter (the demo, hand-driven tests) passes no
    `level`, and a whole bar number with no span puts the block in that bar:
    the bars are compared on `energy`, exactly as before #70."""
    a, b = H.BuildWatch(), H.BuildWatch()
    t = 0.0
    for bar in range(12):
        e = 0.2 * (1.08 ** max(0, bar - 3))
        for i in range(40):
            high = 0.30 if i % 8 == 0 else 0.10
            a.observe(H.AudioBlock(t=t, energy=e, high=high), bar, "verse")
            b.observe(H.AudioBlock(t=t, energy=e, high=high, level=e), bar, "verse")
            t += 0.047
    assert a.anchor is not None
    assert (a.anchor, a.confidence, a.rise) == (b.anchor, b.confidence, b.rise)
    assert all(s.blocks == 40 for _, s in a.history)


# ---------------------------------------------------------------------------
# Through the analyser and the engine: -18 dB fires what 0 dB fires
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def arc_plays():
    """The club arc (intro, a build with a riser and a snare roll, a drop with
    backbeat snares, a breakdown), mastered as a full-level booth feed, at 0 and
    -18 dB.

    The flash ledger grants hits against the rig's rendered levels, and those
    are #63's: the same at both gains once the send is learned (tested in
    tests/unit/test_cold_start_level.py and tests/test_gain_free_brightness.py),
    which on this arc's contrast-first intro is about 55 s in. So the -18 dB play
    renders the rig at the 0 dB play's send-corrected level, block for block, as
    #63 gives it once learned. Everything D11 reads is the -18 dB play's own."""
    arc = SA.club_arc_track(bpm=BPM)
    x = _usable(arc.samples)
    ref = play(x, "arc_+0")
    quiet = play(_gain(x, -18.0), "arc_-18", levels=ref["levels"])
    return {0.0: ref, -18.0: quiet}, arc.drop_sample / arc.sample_rate


def test_minus_18_db_fires_the_same_hits_on_the_same_beats_as_0_db(arc_plays):
    """The snare accents, the pre-drop blackout and the drop hit: each kind on
    the same beat at both gains, and nothing at one gain only."""
    plays, drop_s = arc_plays
    a, b = after(plays[0.0]["events"], 0.0), after(plays[-18.0]["events"], 0.0)
    kinds = [k for _, k, _ in a]
    # The signal exercises what it is for, at the reference gain.
    assert kinds.count("drop") == 1 and kinds.count("blackout") == 1, a
    assert kinds.count("accent") >= 2, a
    drop = next(e for e in a if e[1] == "drop")
    assert abs(drop[0] - drop_s) <= 0.1, (drop, drop_s)        # on the drop, not on a guess
    black = next(e for e in a if e[1] == "blackout")
    assert black[2] == drop[2] and 0.0 < drop[0] - black[0] <= 1.0   # the blackout is that drop's
    only_ref, only_quiet = unmatched(a, b)
    assert not only_ref and not only_quiet, {"only at 0 dB": only_ref, "only at -18 dB": only_quiet}


def test_an_unconfirmed_build_on_a_steady_master_plans_no_blackout_at_either_gain():
    """#69's loop: eight bars from inside the club arc's drop, looped. Before #70
    the meter's fading headroom read as a build there, and 0 dB alone blacked
    the rig out twice for a drop that never came. Each play at its own level."""
    arc = SA.club_arc_track()
    bar = int(round(4 * 60.0 / arc.bpm * arc.sample_rate))
    start = int(arc.drop_sample) + 2 * bar
    loop = _usable(arc.samples[start:start + 8 * bar])
    x = _usable(np.tile(loop, int(np.ceil(60.0 * SA.SAMPLE_RATE / len(loop))))[:int(60.0 * SA.SAMPLE_RATE)])
    for g in (0.0, -18.0):
        p = play(_gain(x, g), f"master_{g:+.0f}")
        assert p["drains"] == 0, g
        assert not [e for e in p["events"] if e[1] in ("blackout", "drop")], (g, p["events"])
        assert after(p["events"], FROM_S) == [], (g, p["events"])


@pytest.mark.parametrize("gain", [0.0, -18.0])
def test_silence_and_a_steady_quiet_bed_fire_nothing(gain):
    """Silence reads as no music and a steady quiet bed has nothing to hit: no
    hit, no drain and no blackout at either gain, and the hits are not even
    engaged in the silence before the music.

    (The section detector calls the bed's arrival after silence a buildup at
    both gains, so the build watch may watch it; on a pad there is no downbeat
    for the bar line to vote on, and at -18 dB it briefly watched a drop it
    never drained for. docs/REAL_RECORD_BENCH.md, #70 limits.)"""
    silence = np.zeros(int(8.0 * SA.SAMPLE_RATE) // SA.CHUNK_SIZE * SA.CHUNK_SIZE, dtype=np.float32)
    lead_s = len(silence) / SA.SAMPLE_RATE
    p = play(_gain(np.concatenate([silence, quiet_bed(), silence]), gain), f"quiet_{gain:+.0f}")
    assert p["events"] == [] and sum(p["counts"].values()) == 0, (p["events"], p["counts"])
    assert p["drains"] == 0
    lead = [(engaged, quiet) for t, engaged, quiet in p["engaged"] if t < lead_s]
    assert lead and all(quiet and not engaged for engaged, quiet in lead)
    # The bed itself is music at both gains (over the floor), so "nothing" above is D11's answer.
    bed = [quiet for t, _, quiet in p["engaged"] if lead_s + 5.0 <= t < lead_s + 40.0]
    assert bed and not any(bed)
