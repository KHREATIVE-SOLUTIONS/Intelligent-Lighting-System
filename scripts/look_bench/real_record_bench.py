"""
Real-record bench: the look on released music, at the normal level and 18 dB down.

The look bench and the drop bench play synthetic tracks. This one plays real
records from a folder (mp3, wav, flac) through the same machinery: the real
analyser and the real venue engine on the look bench's virtual clock, with a
fixed look seed, one fresh boot per record and gain. Each record is played at
0 dB and at -18 dB input gain. Nothing is downloaded and nothing is sent.

Per record and gain it reports:

  * the beat clock: when it locked, its tempo over time and how steady that is,
    and how often it lost the lock or re-took a tempo
  * the sections the engine called, with times, and every entry into `drop`
  * D5 (the automatic dimmer effect): which looks it picked and how often it switched
  * D11 (smart automatic hits): how many hits of each kind fired
  * rig intensity read off the wire: mean and p95 per section
  * whether fixtures a chase step has off read exactly 0 (in D5's layer and on the wire)
  * whether beats drive per-fixture changes (against an off-beat control)

and per record, how far the -18 dB play's brightness sits from the 0 dB play's
after the first 30 s, against the tolerance #63's acceptance tests use.

Usage (from the repository root, with the backend's Python):

    backend/venv/Scripts/python scripts/look_bench/real_record_bench.py [folder]
        [--seconds 150] [--rig club_night] [--seed 1] [--json out.json]

The folder defaults to $LIS_REAL_TRACKS, else the nearest `.grok-team/tracks`
above this script. The records are never copied anywhere.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import look_bench as LB  # noqa: E402  (sets up sys.path and the environment)
import drop_bench as DB  # noqa: E402

from tests.musical import synthetic_audio as sa  # noqa: E402

AUDIO_EXTENSIONS = (".mp3", ".wav", ".flac")
GAINS_DB = (0.0, -18.0)
COMPARE_AFTER_S = 30.0
# The tolerance #63's acceptance test holds the rig mean to between gains
# (tests/test_gain_free_brightness.py, `rig == approx(rig_ref, rel=0.03, abs=0.002)`).
GAIN_REL_TOL = 0.03
GAIN_ABS_TOL = 0.002
# A fixture "changes" on a beat when it moves this much across the beat line.
CHANGE_STEP = 0.1
# The control: the same measure at this beat phase. 0.375 is an eighth of a beat
# from every quarter-beat line, so a sixteenth-note chase does not land in it.
CONTROL_PHASE = 0.375
TEMPO_STEADY_SHARE = 0.02         # within 2% of the locked median counts as steady
TEMPO_JUMP = 0.015                # a frame-to-frame tempo change this big is a re-take
SAMPLE_EVERY_S = 10.0


def default_folder() -> Optional[Path]:
    env = os.environ.get("LIS_REAL_TRACKS")
    # A folder path names the records; any other value (`LIS_REAL_TRACKS=1`) only
    # opts in, and the records are looked for in the usual place (#77).
    if env and Path(env).is_dir():
        return Path(env)
    for parent in [LB.ROOT, *LB.ROOT.parents]:
        candidate = parent / ".grok-team" / "tracks"
        if candidate.is_dir():
            return candidate
    return None


def find_records(folder: Path) -> List[Path]:
    return sorted(p for p in Path(folder).iterdir() if p.suffix.lower() in AUDIO_EXTENSIONS)


def decode(path: Path, seconds: Optional[float]) -> np.ndarray:
    """Mono at the analyser's rate, the first `seconds` only."""
    import librosa
    samples, _ = librosa.load(str(path), sr=sa.SAMPLE_RATE, mono=True, duration=seconds)
    return np.asarray(samples, dtype=np.float32)


def reference_tempo(samples: np.ndarray) -> Optional[float]:
    """librosa's offline tempo for the same audio: a second opinion, not ground truth."""
    try:
        import librosa
        tempo, _ = librosa.beat.beat_track(y=samples, sr=sa.SAMPLE_RATE)
        return round(float(np.atleast_1d(tempo)[0]), 1)
    except Exception:  # noqa: BLE001 - a reference that cannot be had is reported as missing
        return None


def as_track(name: str, samples: np.ndarray, gain_db: float) -> LB.Track:
    scaled = samples if gain_db == 0.0 else samples * np.float32(10.0 ** (gain_db / 20.0))
    return LB.Track(name, np.asarray(scaled, dtype=np.float32), sa.SAMPLE_RATE, {})


# --------------------------------------------------------------------------
# One play: what the run produced, as arrays over time
# --------------------------------------------------------------------------
@dataclass
class Play:
    track: str
    gain_db: float
    t: np.ndarray                         # frame times
    level: np.ndarray                     # (frames, fixtures), read off the wire
    fids: List[str]                       # fixture id per level column
    sections: List[str]
    locked: np.ndarray                    # beat clock locked, per frame
    clock_bpm: np.ndarray                 # the clock's tempo, per frame
    clock_beats: np.ndarray               # beats elapsed on the clock, per frame
    d5: List[str]                         # D5's current look ("" when none)
    d5_effect: List[str]                  # its main layer's effect ("" when none)
    hits: List[Tuple[float, str]]         # D11 hits: (time, kind)
    # Per frame of a D5 chase: frame index, fixtures its step has off, those the layer
    # output as exactly 0, and the layer's mix over the look (1.0 once faded in).
    chase_off: List[Tuple[int, Tuple[str, ...], Tuple[str, ...], float]] = field(default_factory=list)
    chunk_t: np.ndarray = field(default_factory=lambda: np.zeros(0))
    analyser_bpm: np.ndarray = field(default_factory=lambda: np.zeros(0))
    send_learned: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=bool))
    send_correction_db: np.ndarray = field(default_factory=lambda: np.zeros(0))
    level_energy: np.ndarray = field(default_factory=lambda: np.zeros(0))   # the send-corrected level, per block
    song_changes: List[float] = field(default_factory=list)                 # when the engine called a new song
    # #70: D11's pre-drop blackouts: (time the rig went black, the planned drop's beat). A
    # blackout whose drop never confirms is no hit, so `hits` alone does not show it.
    blackouts: List[Tuple[float, float]] = field(default_factory=list)

    @property
    def learned_at(self) -> Optional[float]:
        """When the analyser first trusted the send (#63), or None."""
        return float(self.chunk_t[np.argmax(self.send_learned)]) if self.send_learned.any() else None

    @property
    def rig(self) -> np.ndarray:
        return self.level.mean(axis=1) if self.level.size else np.zeros(len(self.t))


async def play(track: LB.Track, gain_db: float, rig: str = "club_night", seed: int = 1) -> Play:
    """One fresh boot: this record through the analyser and the venue engine."""
    frame = {"steps": {}, "auto": {}}
    rec = {k: [] for k in ("locked", "bpm", "beats", "d5", "eff", "chase_off",
                           "ct", "abpm", "learned", "corr", "lvl")}
    hits: List[Tuple[float, str]] = []
    songs: List[float] = []
    blackouts: List[Tuple[float, float]] = []
    state = {"engine": None, "analyzer": None, "last_hit": None, "n": 0, "black": False}

    def on_start(engine, analyzer):
        state["engine"], state["analyzer"] = engine, analyzer
        ad = engine.auto_dimmer
        inner_render, inner_steps = ad.render, ad.fx.render

        def steps(*a, **kw):
            out = inner_steps(*a, **kw)
            frame["steps"].update({str(f): float(v) for f, v in out.items()})
            return out

        def render(*a, **kw):
            out = inner_render(*a, **kw)
            frame["auto"].update({str(f): float(v) for f, v in out.items()})
            return out

        ad.render = render
        ad.fx.render = steps
        inner_update = engine.update

        def update(*a, **kw):
            frame["steps"].clear()
            frame["auto"].clear()
            return inner_update(*a, **kw)

        engine.update = update
        inner_song = engine._on_song_change

        def song_change(*a, **kw):
            songs.append(round(float(engine.time), 2))
            return inner_song(*a, **kw)

        engine._on_song_change = song_change

    def on_chunk(analysis, kwargs, t):
        meter = state["analyzer"].show_energy
        rec["ct"].append(t)
        rec["abpm"].append(float(kwargs.get("bpm") or 0.0))
        rec["learned"].append(bool(meter.send_learned))
        rec["corr"].append(float(meter.send_correction_db))
        rec["lvl"].append(float(meter.level_energy))

    def on_frame(engine, t, captured):
        locked = bool(engine._clock_locked)
        rec["locked"].append(locked)
        rec["bpm"].append(60.0 / float(engine._clock_period) if locked else float("nan"))
        rec["beats"].append(float(engine._clock_beats))
        current = engine.auto_dimmer.director.current
        rec["d5"].append(current.describe() if current is not None else "")
        effect = current.effect if current is not None else ""
        rec["eff"].append(effect)
        if effect == "chase":
            off = tuple(f for f, s in frame["steps"].items() if s == 0.0 and f in frame["auto"])
            if off:
                zero = tuple(f for f in off if frame["auto"][f] == 0.0)
                # How far the layer is faded in over the look (1: the chase owns its fixtures).
                rec["chase_off"].append((state["n"], off, zero, float(engine._auto_mix)))
        last = engine.smart_hits.last_hit
        if last is not None and last is not state["last_hit"]:
            hits.append((round(float(t), 2), str(last.kind)))
        state["last_hit"] = last
        plan = engine.smart_hits.plan
        black = plan is not None and plan.phase == "black"
        if black and not state["black"]:
            blackouts.append((round(float(t), 2), round(float(plan.target_beat), 2)))
        state["black"] = black
        state["n"] += 1

    res = await LB.run(rig, [track], armed=False, seed=seed,
                       on_start=on_start, on_chunk=on_chunk, on_frame=on_frame)
    return Play(
        track=track.name, gain_db=gain_db, t=res["t"], level=res["level"],
        fids=[tp.fid for tp in res["taps"]], sections=res["sections"],
        locked=np.asarray(rec["locked"], dtype=bool), clock_bpm=np.asarray(rec["bpm"], dtype=float),
        clock_beats=np.asarray(rec["beats"], dtype=float), d5=rec["d5"], d5_effect=rec["eff"],
        hits=hits, chase_off=rec["chase_off"], chunk_t=np.asarray(rec["ct"], dtype=float),
        analyser_bpm=np.asarray(rec["abpm"], dtype=float),
        send_learned=np.asarray(rec["learned"], dtype=bool),
        send_correction_db=np.asarray(rec["corr"], dtype=float),
        level_energy=np.asarray(rec["lvl"], dtype=float), song_changes=songs, blackouts=blackouts,
    )


# --------------------------------------------------------------------------
# Report: pure functions over a Play
# --------------------------------------------------------------------------
def _r(x: Optional[float], nd: int = 3) -> Optional[float]:
    return None if x is None or not math.isfinite(float(x)) else round(float(x), nd)


def tempo_report(p: Play) -> dict:
    locked_idx = np.flatnonzero(p.locked)
    lock_s = float(p.t[locked_idx[0]]) if locked_idx.size else None
    losses = int(np.sum(p.locked[:-1] & ~p.locked[1:])) if len(p.locked) > 1 else 0
    out = {"lock_s": _r(lock_s, 2), "lock_losses": losses,
           "locked_share": _r(p.locked.mean() if len(p.locked) else 0.0)}
    bpm = p.clock_bpm[locked_idx]
    if bpm.size:
        median = float(np.median(bpm))
        steady = np.abs(bpm / median - 1.0) <= TEMPO_STEADY_SHARE
        both = p.locked[1:] & p.locked[:-1]
        jumps = np.abs(np.diff(p.clock_bpm)) / np.maximum(1e-6, p.clock_bpm[:-1])
        out.update({
            "bpm_median": _r(median, 1),
            "bpm_p10": _r(np.percentile(bpm, 10), 1), "bpm_p90": _r(np.percentile(bpm, 90), 1),
            "bpm_steady_share": _r(steady.mean()),
            "tempo_retakes": int(np.sum(both & (np.nan_to_num(jumps) > TEMPO_JUMP))),
        })
    else:
        out.update({"bpm_median": None, "bpm_p10": None, "bpm_p90": None,
                    "bpm_steady_share": None, "tempo_retakes": 0})
    series = []
    for at in np.arange(SAMPLE_EVERY_S, float(p.t[-1]) + 1e-9 if len(p.t) else 0.0, SAMPLE_EVERY_S):
        i = min(len(p.t) - 1, int(np.searchsorted(p.t, at)))
        series.append([round(float(at)), _r(p.clock_bpm[i], 1)])
    out["bpm_every_10s"] = series
    out.update(settled_report(p))
    if p.analyser_bpm.size:
        out["analyser_bpm_median"] = _r(np.median(p.analyser_bpm[p.chunk_t >= 10.0]) if np.any(p.chunk_t >= 10.0)
                                        else np.median(p.analyser_bpm), 1)
    return out


def settled_report(p: Play, hold_s: float = 15.0) -> dict:
    """When the clock first held one tempo, rather than merely raised its lock flag.

    `steady_15s_from_s`: the first frame from which the clock stays locked and
    within 2% of the tempo it has on that frame for `hold_s`. `held_from_s`:
    the first frame from which it does so to the end of the play.
    """
    n = len(p.t)
    bpm = np.where(p.locked, p.clock_bpm, np.nan)
    if n == 0 or not np.isfinite(bpm).any():
        return {"steady_15s_from_s": None, "held_from_s": None}
    hi_b, lo_b = np.where(np.isfinite(bpm), bpm, np.inf), np.where(np.isfinite(bpm), bpm, -np.inf)
    # Suffix extremes: an unlocked frame poisons every suffix that holds it.
    suf_max = np.maximum.accumulate(hi_b[::-1])[::-1]
    suf_min = np.minimum.accumulate(lo_b[::-1])[::-1]
    ok_end = (suf_max <= bpm * (1 + TEMPO_STEADY_SHARE)) & (suf_min >= bpm * (1 - TEMPO_STEADY_SHARE))
    held = np.flatnonzero(np.nan_to_num(ok_end, nan=0).astype(bool))
    w = int(round(hold_s * LB.FPS))
    steady = None
    if n > w:
        from numpy.lib.stride_tricks import sliding_window_view
        win_max = sliding_window_view(hi_b, w).max(axis=1)
        win_min = sliding_window_view(lo_b, w).min(axis=1)
        start = bpm[: len(win_max)]
        ok = (win_max <= start * (1 + TEMPO_STEADY_SHARE)) & (win_min >= start * (1 - TEMPO_STEADY_SHARE))
        idx = np.flatnonzero(np.nan_to_num(ok, nan=0).astype(bool))
        steady = float(p.t[idx[0]]) if idx.size else None
    return {"steady_15s_from_s": _r(steady, 2), "held_from_s": _r(float(p.t[held[0]]), 2) if held.size else None}


def section_report(p: Play) -> dict:
    line = LB.timeline(p.t, p.sections)
    drops = DB.score({"t": p.t, "sections": p.sections, "drops": []})["false_drops_at_s"]
    rig = p.rig
    per = {}
    for name in sorted(set(p.sections)):
        m = np.array([s == name for s in p.sections])
        per[name] = {"seconds": _r(m.sum() / 60.0, 1), "mean": _r(rig[m].mean()),
                     "p95": _r(np.percentile(rig[m], 95))}
    return {"timeline": [[s, n] for s, n in line], "drops_at_s": drops, "intensity_by_section": per,
            "rig_mean": _r(rig.mean()) if rig.size else None,
            "rig_p95": _r(np.percentile(rig, 95)) if rig.size else None}


def d5_report(p: Play) -> dict:
    line = LB.timeline(p.t, p.d5)
    picks = [n for _, n in line if n]
    counts: Dict[str, int] = {}
    for n in picks:
        counts[n] = counts.get(n, 0) + 1
    engaged = np.array([bool(x) for x in p.d5])
    return {"first_pick_s": next((s for s, n in line if n), None), "picks": len(picks),
            "switches": max(0, len(picks) - 1), "distinct": len(counts), "by_look": counts,
            "engaged_share": _r(engaged.mean() if engaged.size else 0.0),
            "chase_share": _r(np.mean([e == "chase" for e in p.d5_effect]) if p.d5_effect else 0.0),
            "timeline": [[s, n] for s, n in line]}


def d11_report(p: Play) -> dict:
    kinds: Dict[str, int] = {}
    for _, k in p.hits:
        kinds[k] = kinds.get(k, 0) + 1
    return {"count": len(p.hits), "by_kind": kinds, "times": [[t, k] for t, k in p.hits],
            "blackouts": [[t, b] for t, b in p.blackouts]}


# #70: two hits are "the same" when they are the same kind within this many beats.
# The two plays' beat clocks settle a few ms apart (#69 limits), far under it.
HIT_MATCH_BEATS = 0.25


def compare_hits(ref: Play, other: Play, after_s: float = 30.0, tol_beats: float = HIT_MATCH_BEATS) -> dict:
    """D11 at two gains from `after_s`: hits by kind, and which ones land on the same beat.

    Events are the hits and the pre-drop blackouts (kind "blackout"). Each is
    matched to an unused event of the same kind in the other play within
    `tol_beats` at the reference play's tempo there, nearest first.
    """
    def events(p: Play) -> List[Tuple[float, str]]:
        out = [(t, k) for t, k in p.hits if t >= after_s]
        out += [(t, "blackout") for t, _ in p.blackouts if t >= after_s]
        return sorted(out)

    def beat_s(t: float) -> float:
        i = min(len(ref.t) - 1, int(np.searchsorted(ref.t, t)))
        bpm = ref.clock_bpm[i] if ref.clock_bpm.size and math.isfinite(ref.clock_bpm[i]) else 120.0
        return 60.0 / bpm

    a, b = events(ref), events(other)
    used = [False] * len(b)
    unmatched_ref: List[Tuple[float, str]] = []
    worst = 0.0
    for t, k in a:
        tol = tol_beats * beat_s(t)
        best = None
        for j, (u, kk) in enumerate(b):
            if not used[j] and kk == k and abs(u - t) <= tol + 1e-9 and (best is None or abs(u - t) < abs(b[best][0] - t)):
                best = j
        if best is None:
            unmatched_ref.append((t, k))
        else:
            used[best] = True
            worst = max(worst, abs(b[best][0] - t) / beat_s(t))
    unmatched_other = [e for e, u in zip(b, used) if not u]

    def by_kind(ev):
        kinds: Dict[str, int] = {}
        for _, k in ev:
            kinds[k] = kinds.get(k, 0) + 1
        return kinds

    return {"after_s": after_s, "ref": by_kind(a), "other": by_kind(b),
            "matched": len(a) - len(unmatched_ref), "ref_count": len(a), "other_count": len(b),
            "only_ref": unmatched_ref, "only_other": unmatched_other, "worst_beats": round(worst, 3)}


def off_report(p: Play) -> dict:
    """Frames of a D5 chase with a fixture its step has off: is it exactly 0?

    On the wire only frames where the layer is fully faded in count: while it
    hands over to or from the look (`_auto_mix` under 1) the look's own level
    shows through by design. Those frames are counted, and how many of them
    lit an off fixture, separately.
    """
    col = {f: i for i, f in enumerate(p.fids)}
    frames = len(p.chase_off)
    layer_ok = wire_ok = wire_checked = handover = handover_lit = 0
    for n, off, zero, mix in p.chase_off:
        layer_ok += len(zero) == len(off)
        cols = [col[f] for f in off if f in col]
        if not cols or n >= len(p.level):
            continue
        dark = bool(np.all(p.level[n, cols] == 0.0))
        if mix < 1.0:
            handover += 1
            handover_lit += not dark
            continue
        wire_checked += 1
        wire_ok += dark
    return {"chase_frames_with_off": frames,
            "layer_zero_share": _r(layer_ok / frames) if frames else None,
            "wire_frames": wire_checked,
            "wire_zero_share": _r(wire_ok / wire_checked) if wire_checked else None,
            "handover_frames": handover, "handover_frames_lit": handover_lit,
            # Every chase frame, handovers included: the plain "do off fixtures read 0" figure.
            "wire_zero_share_all_frames": (_r((wire_ok + handover - handover_lit) / (wire_checked + handover))
                                           if wire_checked + handover else None)}


def beat_report(p: Play, after_s: float = 0.0) -> dict:
    """Do fixtures change on the clock's beat lines more than between them?

    Uses the engine's own clock, so it shows the render follows the clock;
    whether the clock follows the music is the tempo report's job. Only beats
    from `after_s` on count.
    """
    def crossings(offset: float) -> np.ndarray:
        b = np.floor(p.clock_beats - offset)
        i = np.flatnonzero(np.diff(b) == 1) + 1
        return i[p.locked[i] & (i >= 2) & (i + 1 < len(p.t)) & (p.t[i] >= after_s)]

    def share(idx: np.ndarray) -> Tuple[Optional[float], Optional[float]]:
        if not idx.size:
            return None, None
        moved = np.abs(p.level[idx + 1] - p.level[idx - 2]) >= CHANGE_STEP
        return _r(np.mean(moved.any(axis=1))), _r(moved.sum(axis=1).mean(), 2)

    on, off = crossings(0.0), crossings(CONTROL_PHASE)
    on_share, on_fix = share(on)
    off_share, off_fix = share(off)
    return {"beats": int(on.size), "beats_with_change_share": on_share, "fixtures_changing_per_beat": on_fix,
            "control_share": off_share, "control_fixtures": off_fix}


def report(p: Play) -> dict:
    return {"track": p.track, "gain_db": p.gain_db, "seconds": _r(p.t[-1] if len(p.t) else 0.0, 1),
            "tempo": tempo_report(p), "sections": section_report(p), "d5": d5_report(p),
            "d11": d11_report(p), "off_fixtures": off_report(p), "beats": beat_report(p),
            "beats_after_send_learned": beat_report(p, p.learned_at) if p.learned_at is not None else None,
            "song_changes_at_s": list(p.song_changes),
            "send": {"learned_at_s": _r(p.learned_at, 1),
                     "final_correction_db": _r(p.send_correction_db[-1], 2) if p.send_correction_db.size else None}}


def within_tolerance(a: float, b: float) -> bool:
    """pytest.approx(b, rel=GAIN_REL_TOL, abs=GAIN_ABS_TOL) == a, as the #63 test asks."""
    return abs(a - b) <= max(GAIN_REL_TOL * abs(b), GAIN_ABS_TOL)


def compare_gains(ref: Play, other: Play, after_s: float = COMPARE_AFTER_S) -> dict:
    """The quieter play's rig brightness against the reference's, after `after_s`, by time window."""
    n = min(len(ref.t), len(other.t))
    t = ref.t[:n]
    a, b = ref.rig[:n], other.rig[:n]
    m = t >= after_s
    out = {"after_s": after_s, "frames": int(m.sum())}
    if not m.any():
        return out
    ra, rb = float(a[m].mean()), float(b[m].mean())
    windows = []
    k = min(len(ref.chunk_t), len(other.chunk_t))

    def chunk_mean(x: np.ndarray, cm: np.ndarray) -> Optional[float]:
        return _r(float(x[:k][cm].mean()), 4) if x.size >= k and cm.any() else None

    for lo in np.arange(after_s, float(t[-1]), SAMPLE_EVERY_S):
        w = (t >= lo) & (t < lo + SAMPLE_EVERY_S)
        if w.sum() > 30:
            wa, wb = float(a[w].mean()), float(b[w].mean())
            cm = (ref.chunk_t[:k] >= lo) & (ref.chunk_t[:k] < lo + SAMPLE_EVERY_S)
            gap = (other.send_correction_db[:k] - ref.send_correction_db[:k]) if ref.send_correction_db.size >= k \
                and other.send_correction_db.size >= k else np.zeros(0)
            # [start s, rig ref, rig other, within #63, level_energy ref, level_energy other, correction gap dB]
            windows.append([round(float(lo)), _r(wa), _r(wb), within_tolerance(wb, wa),
                            chunk_mean(ref.level_energy, cm), chunk_mean(other.level_energy, cm),
                            _r(float(gap[cm].mean()), 2) if gap.size and cm.any() else None])
    learned = [x for x in (ref.learned_at, other.learned_at) if x is not None]
    both_learned = max(learned) if len(learned) == 2 else None
    if both_learned is not None:
        ml = t >= max(after_s, both_learned)
        if ml.any():
            la, lb = float(a[ml].mean()), float(b[ml].mean())
            out["after_both_learned"] = {"from_s": _r(both_learned, 1), "ref_mean": _r(la, 4), "other_mean": _r(lb, 4),
                                         "rel_diff": _r((lb - la) / la, 3) if la > 0 else None,
                                         "within_63_tolerance": within_tolerance(lb, la)}
    out.update({
        "ref_gain_db": ref.gain_db, "other_gain_db": other.gain_db,
        "ref_mean": _r(ra, 4), "other_mean": _r(rb, 4), "diff": _r(rb - ra, 4),
        "rel_diff": _r((rb - ra) / ra, 3) if ra > 0 else None,
        "within_63_tolerance": within_tolerance(rb, ra),
        "windows": windows,
        "first_window_within": next((w[0] for w in windows if w[3]), None),
        "within_from_s": next((windows[i][0] for i in range(len(windows)) if all(w[3] for w in windows[i:])), None),
    })
    return out


# --------------------------------------------------------------------------
# Running and printing
# --------------------------------------------------------------------------
async def bench(paths: Sequence[Path], seconds: Optional[float], rig: str, seed: int,
                gains: Sequence[float] = GAINS_DB, verbose: bool = True) -> dict:
    out = {"rig": rig, "seed": seed, "seconds": seconds, "gains_db": list(gains), "records": []}
    for path in paths:
        samples = decode(path, seconds)
        plays = {}
        for g in gains:
            started = time.perf_counter()
            plays[g] = await play(as_track(path.stem, samples, g), g, rig, seed)
            if verbose:
                print(f"  played {path.stem} at {g:+.0f} dB ({len(samples) / sa.SAMPLE_RATE:.0f} s of audio "
                      f"in {time.perf_counter() - started:.0f} s)", flush=True)
        entry = {"record": path.stem, "file": path.name, "reference_bpm_librosa": reference_tempo(samples),
                 "plays": [report(plays[g]) for g in gains]}
        if len(gains) > 1:
            entry["gain_comparison"] = compare_gains(plays[gains[0]], plays[gains[-1]])
            entry["d11_comparison"] = compare_hits(plays[gains[0]], plays[gains[-1]])
        out["records"].append(entry)
    return out


def _sections_brief(per: dict) -> str:
    order = ("verse", "buildup", "drop", "chorus", "breakdown")
    names = [n for n in order if n in per] + [n for n in per if n not in order]
    return " ".join(f"{n[:5]} {per[n]['mean']:.2f}/{per[n]['p95']:.2f}" for n in names)


def show(result: dict) -> None:
    head = (f"{'record':<18} {'gain':>5} {'lock':>5} {'held15':>6} {'bpm':>6} {'p10-p90':>11} {'steady':>6} {'retk':>4} "
            f"{'drops at (s)':<18} {'D5 pk/sw':>8} {'D11':>4} {'off=0 L/W':>10} {'beat/ctl':>9}  rig mean/p95 by section")
    print("\n" + head)
    print("-" * len(head))
    for rec in result["records"]:
        for r in rec["plays"]:
            tm, s, d5, off, bt = r["tempo"], r["sections"], r["d5"], r["off_fixtures"], r["beats"]
            lock = f"{tm['lock_s']:.1f}" if tm["lock_s"] is not None else "never"
            held = f"{tm['steady_15s_from_s']:.1f}" if tm["steady_15s_from_s"] is not None else "never"
            bpm = f"{tm['bpm_median']:.1f}" if tm["bpm_median"] else "-"
            spread = f"{tm['bpm_p10']:.0f}-{tm['bpm_p90']:.0f}" if tm["bpm_median"] else "-"
            steady = f"{tm['bpm_steady_share'] * 100:.0f}%" if tm["bpm_steady_share"] is not None else "-"
            drops = ",".join(f"{d:.0f}" for d in s["drops_at_s"]) or "none"

            def pct(x):
                return "-" if x is None else f"{x * 100:.0f}%"
            print(f"{rec['record'][:18]:<18} {r['gain_db']:>+5.0f} {lock:>5} {held:>6} {bpm:>6} {spread:>11} {steady:>6} "
                  f"{tm['tempo_retakes']:>4} {drops[:18]:<18} {d5['picks']:>3}/{d5['switches']:<4} "
                  f"{r['d11']['count']:>4} {pct(off['layer_zero_share']):>4}/{pct(off['wire_zero_share']):<5} "
                  f"{pct(bt['beats_with_change_share']):>4}/{pct(bt['control_share']):<4}  "
                  f"{_sections_brief(s['intensity_by_section'])}")
        print(f"{'':<18} librosa's offline tempo for comparison: {rec.get('reference_bpm_librosa')}")
        gc = rec.get("gain_comparison")
        if gc and "ref_mean" in gc:
            print(f"{'':<18} after {gc['after_s']:.0f} s: rig {gc['ref_mean']:.4f} at {gc['ref_gain_db']:+.0f} dB, "
                  f"{gc['other_mean']:.4f} at {gc['other_gain_db']:+.0f} dB ({gc['rel_diff'] * 100:+.1f}%), "
                  f"#63 tolerance {'met' if gc['within_63_tolerance'] else 'MISSED'}; "
                  f"10 s windows all within from {gc['within_from_s']} s")
            al = gc.get("after_both_learned")
            if al:
                print(f"{'':<18} after both sends learned ({al['from_s']:.0f} s): rig {al['ref_mean']:.4f} / "
                      f"{al['other_mean']:.4f} ({al['rel_diff'] * 100:+.1f}%), "
                      f"#63 tolerance {'met' if al['within_63_tolerance'] else 'MISSED'}")
        hc = rec.get("d11_comparison")
        if hc:
            print(f"{'':<18} D11 after {hc['after_s']:.0f} s: {hc['ref']} against {hc['other']}; "
                  f"{hc['matched']} of {hc['ref_count']} / {hc['other_count']} on the same beat "
                  f"(worst {hc['worst_beats']} beat)")
        songs = [f"{r['gain_db']:+.0f} dB at {r['song_changes_at_s']}" for r in rec["plays"] if r["song_changes_at_s"]]
        if songs:
            print(f"{'':<18} engine called a new song: {'; '.join(songs)}")
    print("\nlock: seconds to the first beat clock lock.  held15: first time the clock then held one tempo "
          "(+-2%) for 15 s.  retk: tempo re-takes over 1.5% in a frame.  "
          "off=0 L/W: chase frames whose off fixtures are exactly 0 in D5's layer / on the wire.  "
          "beat/ctl: beats where a fixture moves >= 0.1, against the same at an off-beat phase.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", nargs="?", help="folder of records (default $LIS_REAL_TRACKS or .grok-team/tracks)")
    ap.add_argument("--seconds", type=float, default=150.0, help="play the first N seconds of each record (0: all)")
    ap.add_argument("--rig", default="club_night")
    ap.add_argument("--seed", type=int, default=1, help="seed for the look library's choices")
    ap.add_argument("--only", help="comma separated record names (file stems) to play")
    ap.add_argument("--json", help="also write the full report here")
    args = ap.parse_args()
    folder = Path(args.folder) if args.folder else default_folder()
    if folder is None or not folder.is_dir():
        raise SystemExit("no records folder: pass one, or set LIS_REAL_TRACKS")
    paths = find_records(folder)
    if args.only:
        wanted = {s.strip().lower() for s in args.only.split(",")}
        paths = [p for p in paths if p.stem.lower() in wanted]
    if not paths:
        raise SystemExit(f"no mp3/wav/flac records in {folder}")
    result = asyncio.run(bench(paths, args.seconds or None, args.rig, args.seed))
    show(result)
    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=1))
        print(f"\njson: {args.json}")


if __name__ == "__main__":
    main()
