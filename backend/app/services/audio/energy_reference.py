"""
Gain-free show energy (backlog #61)
===================================

The tiers the show is built on (D5's calm / mid / high, D12's energy tier and
restraint budget, D11's quiet-material floor) used to read the raw input level,
`min(1, rms * 2)`. In a club the input level is whatever the booth sends, so a
-18 dB line-in never left the calm tier and a hot feed sat in the top tier (and
clipped at 1.0, which also stopped D11 confirming a drop as louder than its
build). This module measures the level against the track itself instead.

What it publishes, per analysis block:

- `relative`: the short-term loudness as an amplitude ratio to the track's
  reference, unclipped (1.0 = the reference). Zero means silence, and scaling
  the input scales nothing, so ratio tests (D11's "louder than the build")
  keep their meaning.
- `tier_energy`: 0..1, what the tiers read. A blend of the level against the
  reference (`LEVEL_WEIGHT`) and gain-free cues (`CUE_WEIGHT`): spectral flux
  and onset density, both ratios. The cues are what tells a calm intro from a
  wall-to-wall drop on a track's first seconds, when the reference knows
  nothing yet.
- `reference_db`: the reference, dBFS, for the read-only meter.

The reference
-------------
A rolling window (`WINDOW_S`) of short-term loudness, sampled every
`SAMPLE_S`, and its `PERCENTILE`th percentile: "the loud part of the recent
track". The reference follows that percentile with a slow attack
(`ATTACK_TAU_S`, on top of the percentile's own delay) and a slower release.

It is re-seeded (the window cleared) on a fast release:

- after `SILENCE_RESET_S` of input under the noise floor (a gap between
  records, a stop),
- when the analyser's track-change detector calls a new record,
- on a big downward jump: the short-term level more than `DROP_JUMP_DB` under
  the reference for `DROP_JUMP_HOLD_S`.

A re-seed puts the reference `PRIOR_HEADROOM_DB` above what is heard: "this is
the quiet part of the track". So a cold start on an intro reads calm, and a
breakdown that trips the jump rule still reads calm and its drop still reads
high; a false release costs nothing visible. The prior fades after
`PRIOR_HOLD_S` at `PRIOR_DECAY_DB_PER_S`, so a track that never gets louder is
eventually measured against itself.

The noise floor
---------------
`NOISE_FLOOR_DBFS` is the one absolute number. Below it nothing is music:
`tier_energy` and `relative` are exactly 0, nothing enters the window, and the
reference is never pulled down to amplify room tone. The gate opens over
`GATE_SPAN_DB` above it.

Cost: a few scalar operations per block and one percentile over at most
`WINDOW_S / SAMPLE_S` values every `SAMPLE_S`. It reads the block the analyser
already has, adds no buffering, and nothing on the beat path waits for it.
numpy only.
"""

from __future__ import annotations

import math
from collections import deque
from typing import Deque, Dict, Optional

import numpy as np


class GainFreeEnergy:
    """Energy relative to the recent track, not to the input level."""

    # -- the absolute floor ----------------------------------------------------
    NOISE_FLOOR_DBFS = -55.0     # below: no music (room tone is about -60)
    GATE_SPAN_DB = 6.0           # fully open this far above the floor

    # -- short-term loudness ---------------------------------------------------
    SHORT_TAU_S = 0.4            # power mean: rides over single kicks, not bars
    JUMP_TAU_S = 2.0             # for the jump rule: a couple of bars

    # -- the reference ---------------------------------------------------------
    WINDOW_S = 45.0
    SAMPLE_S = 0.25
    PERCENTILE = 90.0
    LOW_PERCENTILE = 20.0
    ATTACK_TAU_S = 1.5
    RELEASE_TAU_S = 6.0
    # The prior: until the track has been heard louder than it started, its
    # loud part is assumed PRIOR_HEADROOM_DB above the loud part heard so far.
    # "Heard louder" is the window's spread (PERCENTILE over LOW_PERCENTILE)
    # reaching SPREAD_KNOWN_DB; the headroom is full while the spread is under
    # SPREAD_FLAT_DB. With no such contrast it fades after PRIOR_HOLD_S over
    # PRIOR_FADE_S, so a track that never gets louder is measured against itself.
    # 8 dB puts a calm intro (about 14 dB under its drop) near 0.29, clear of
    # D5's calm exit (0.35); at 6 dB it sat on that line and the calm/mid call
    # came down to which bar a phrase line happened to compare.
    PRIOR_HEADROOM_DB = 8.0
    SPREAD_FLAT_DB = 4.0
    SPREAD_KNOWN_DB = 9.0
    PRIOR_HOLD_S = 20.0
    PRIOR_FADE_S = 40.0
    MIN_SAMPLES = 8

    # -- fast release ----------------------------------------------------------
    # Silence is judged per block (the short-term average takes seconds to fall
    # 40 dB): this long a run of blocks under the floor reads as no music at
    # once, and SILENCE_RESET_S of it releases the reference.
    SILENCE_BLOCKS_S = 0.25
    SILENCE_RESET_S = 1.5
    DROP_JUMP_DB = 10.0
    DROP_JUMP_HOLD_S = 3.0
    # A sustained jump up (a louder record cut in): the quieter history is
    # dropped from the window, so the percentile is the new record's own.
    UP_JUMP_DB = 6.0
    UP_JUMP_HOLD_S = 1.5
    # A track change releases the reference only if the level is this far from it.
    TRACK_CHANGE_KEEP_DB = 6.0
    # A level this far above the track's reference is a louder record cut in,
    # not a drop: the loud part of this track has never been near it. (A drop
    # reads about +4 dB over a reference its own build has raised.)
    JUMP_NOT_DROP_DB = 12.0

    # -- the reading -----------------------------------------------------------
    # The reference (the loud part of the track) reads as REF_LEVEL, so the loud
    # part clears D5's high line (0.70) with the cues and holds above its exit
    # (0.58) through a whole drop.
    REF_LEVEL = 0.85
    LEVEL_WEIGHT = 0.75
    CUE_WEIGHT = 0.25
    CUE_TAU_S = 2.0
    # The spectral cue is brightness: the centroid, a ratio of the spectrum to
    # itself. (The analyser's flux is min(1, ratio x 20) and sits at 1.0 on any
    # mastered music, so it says nothing.) Measured on the club arc: breakdown
    # about 2.2 kHz, intro 3.1, drop 4.4, a build's riser up to 9.8.
    CENTROID_DULL_HZ = 2000.0
    CENTROID_BRIGHT_HZ = 5000.0
    ONSET_JUMP_DB = 3.0          # a block this much over the short-term level
    ONSETS_FULL_PER_S = 3.0      # four on the floor with a backbeat and hats
    DENSITY_SHARE = 0.4          # of the cue; brightness is the rest

    def __init__(self) -> None:
        self.reset()

    # ------------------------------------------------------------------
    def reset(self) -> None:
        """Forget everything: a new rig, a restart."""
        self._short_pow: Optional[float] = None
        self._jump_pow: Optional[float] = None
        self._window: Deque[float] = deque(maxlen=int(round(self.WINDOW_S / self.SAMPLE_S)))
        self._sample_acc = 0.0
        self.reference_db: Optional[float] = None
        self._age = 0.0
        self._heard_loud = False
        self.headroom_db = 0.0
        self._silent_s = 0.0
        self._below_s = 0.0
        self._above_s = 0.0
        self._centroid: Optional[float] = None
        self._onset_rate = 0.0
        self.releases = 0
        self.last_release: Optional[str] = None
        self.relative = 0.0
        self.level = 0.0
        self.cue = 0.0
        self.tier_energy = 0.0
        self.music = False
        self.short_db = -120.0

    def release(self, reason: str) -> None:
        """Fast release: the next music re-seeds the reference with the prior."""
        self._window.clear()
        self._sample_acc = 0.0
        self.reference_db = None
        self._age = 0.0
        self._heard_loud = False
        self._below_s = 0.0
        self._above_s = 0.0
        self._jump_pow = None
        self.releases += 1
        self.last_release = reason

    # ------------------------------------------------------------------
    @staticmethod
    def _db(power: float) -> float:
        return 10.0 * math.log10(max(power, 1e-12))

    @staticmethod
    def _ema(old: Optional[float], new: float, dt: float, tau: float) -> float:
        if old is None:
            return new
        return old + (new - old) * (1.0 - math.exp(-dt / max(1e-3, tau)))

    def update(self, rms: float, dt: float, centroid: Optional[float] = None,
               track_changed: bool = False) -> float:
        """Advance one analysis block; returns `tier_energy`. Never raises.

        `rms` is the block's RMS (full scale 1.0), `centroid` its spectral
        centroid in Hz (None: no spectral cue this block).
        """
        try:
            return self._update(rms, dt, centroid, track_changed)
        except Exception:
            self.relative = self.level = self.tier_energy = 0.0
            return 0.0

    def _update(self, rms: float, dt: float, centroid: Optional[float], track_changed: bool) -> float:
        rms = float(rms) if math.isfinite(float(rms)) and rms > 0.0 else 0.0
        dt = min(1.0, max(1e-4, float(dt) if math.isfinite(float(dt)) else 0.05))
        if centroid is not None:
            centroid = float(centroid) if math.isfinite(float(centroid)) and centroid > 0.0 else None
        power = rms * rms
        if track_changed and self.reference_db is not None and self._short_pow is not None:
            # The harmonic detector calls a new record seconds after the cut;
            # by then the level rules have usually re-settled the reference. A
            # record at the level the reference already describes keeps it (a
            # release would re-apply the cold-start headroom to a loud record).
            if abs(self._db(self._short_pow) - self.reference_db) >= self.TRACK_CHANGE_KEEP_DB:
                self.release("track change")
            else:
                self.last_release = "track change (level kept)"
        block_db = self._db(power)
        self._short_pow = self._ema(self._short_pow, power, dt, self.SHORT_TAU_S)
        short_db = self._db(self._short_pow)
        self.short_db = short_db

        gate = (short_db - self.NOISE_FLOOR_DBFS) / self.GATE_SPAN_DB
        gate = min(1.0, max(0.0, gate))
        if block_db < self.NOISE_FLOOR_DBFS:
            self._silent_s += dt
        else:
            self._silent_s = 0.0
        self.music = gate > 0.0 and self._silent_s < self.SILENCE_BLOCKS_S
        if not self.music:
            if self._silent_s >= self.SILENCE_RESET_S and self.reference_db is not None:
                self.release("silence")
            self._onset_rate = self._ema(self._onset_rate, 0.0, dt, self.CUE_TAU_S)
            self.relative = self.level = self.cue = self.tier_energy = 0.0
            return 0.0

        # Cues: both ratios, so the fader moves neither.
        onset = block_db - short_db >= self.ONSET_JUMP_DB
        self._onset_rate = self._ema(self._onset_rate, (1.0 / dt) if onset else 0.0, dt, self.CUE_TAU_S)
        if centroid is not None:
            self._centroid = self._ema(self._centroid, centroid, dt, self.CUE_TAU_S)
        density = min(1.0, self._onset_rate / self.ONSETS_FULL_PER_S)
        bright = 0.0
        if self._centroid is not None:
            span = self.CENTROID_BRIGHT_HZ - self.CENTROID_DULL_HZ
            bright = min(1.0, max(0.0, (self._centroid - self.CENTROID_DULL_HZ) / span))
        self.cue = self.DENSITY_SHARE * density + (1.0 - self.DENSITY_SHARE) * bright

        # The reference.
        if self.reference_db is None:
            self.reference_db = short_db + self.PRIOR_HEADROOM_DB
            self._jump_pow = self._short_pow
        self._age += dt
        self._sample_acc += dt
        while self._sample_acc >= self.SAMPLE_S:
            self._sample_acc -= self.SAMPLE_S
            self._window.append(short_db)
        if len(self._window) >= self.MIN_SAMPLES:
            values = np.fromiter(self._window, float)
            loud_db, quiet_db = (float(v) for v in np.percentile(values, (self.PERCENTILE, self.LOW_PERCENTILE)))
        else:
            loud_db = quiet_db = short_db
        spread = loud_db - quiet_db
        if spread >= self.SPREAD_KNOWN_DB:
            self._heard_loud = True
        if self._heard_loud:
            headroom = 0.0
        else:
            flat = (self.SPREAD_KNOWN_DB - spread) / (self.SPREAD_KNOWN_DB - self.SPREAD_FLAT_DB)
            fade = 1.0 - (self._age - self.PRIOR_HOLD_S) / self.PRIOR_FADE_S
            headroom = self.PRIOR_HEADROOM_DB * min(1.0, max(0.0, flat)) * min(1.0, max(0.0, fade))
        self.headroom_db = headroom
        target = loud_db + headroom
        tau = self.ATTACK_TAU_S if target > self.reference_db else self.RELEASE_TAU_S
        self.reference_db = self._ema(self.reference_db, target, dt, tau)

        # The big jump up: a louder record cut in. Its quieter past is dropped
        # from the window, and the track counts as heard loud (no headroom).
        self._jump_pow = self._ema(self._jump_pow, power, dt, self.JUMP_TAU_S)
        jump_db = self._db(self._jump_pow)
        if jump_db > self.reference_db + self.UP_JUMP_DB:
            self._above_s += dt
            if self._above_s >= self.UP_JUMP_HOLD_S:
                floor_db = jump_db - self.SPREAD_KNOWN_DB
                kept = [v for v in self._window if v >= floor_db]
                self._window.clear()
                self._window.extend(kept)
                self._heard_loud = True
                self._above_s = 0.0
                self.last_release = "level jump up"
        else:
            self._above_s = 0.0

        # The big downward jump: a quieter record with no gap.
        if jump_db < self.reference_db - self.DROP_JUMP_DB:
            self._below_s += dt
            if self._below_s >= self.DROP_JUMP_HOLD_S:
                self.release("level jump")
                self.reference_db = short_db + self.PRIOR_HEADROOM_DB
                self._jump_pow = self._short_pow
        else:
            self._below_s = 0.0

        self.relative = gate * 10.0 ** ((short_db - self.reference_db) / 20.0)
        self.level = min(1.0, self.REF_LEVEL * self.relative)
        self.tier_energy = gate * (self.LEVEL_WEIGHT * self.level + self.CUE_WEIGHT * self.cue)
        return self.tier_energy

    # ------------------------------------------------------------------
    def status(self) -> Dict:
        """Read-only view for the meter and the API."""
        return {
            "tier_energy": round(self.tier_energy, 4),
            "relative": round(self.relative, 4),
            "level": round(self.level, 4),
            "cue": round(self.cue, 4),
            "reference_db": round(self.reference_db, 2) if self.reference_db is not None else None,
            "short_db": round(self.short_db, 2),
            "music": bool(self.music),
            "noise_floor_db": self.NOISE_FLOOR_DBFS,
            "headroom_db": round(self.headroom_db, 2),
            "heard_loud": bool(self._heard_loud),
            "releases": int(self.releases),
            "last_release": self.last_release,
        }
