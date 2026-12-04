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

- `tier_energy`: 0..1, what the tiers read. A blend of the short-term level
  against the reference (`LEVEL_WEIGHT`) and gain-free cues (`CUE_WEIGHT`):
  onset density and brightness (the spectral centroid), both ratios. The cues
  help tell a calm intro from a wall-to-wall drop. With no onset at all for
  `ONSETLESS_S` (a steady noise) it is capped at calm.
- `relative`: the block's own level as an amplitude ratio to the reference,
  unclipped (1.0 = the reference): the gain-free twin of the raw block energy,
  kick transients included, for the onset, drop and accent logic.
  `short_relative` is the short-term one the tiers use.
- `reference_db`: the reference, dBFS, for the read-only meter;
  `gain_offset_db`, the fader moves recognised; `level_jump`, whether the level
  is jumping rather than the music moving (the engine names no drop then).
- `level_energy` (backlog #63): what the rig's levels scale on. The raw level
  (`RAW_SCALE` x rms) as it would arrive at the send the look was tuned on
  (`NOMINAL_REF_DBFS`), the send being learned from the reference and kept
  across records; exactly the raw level until the send is known. See
  NOMINAL_REF_DBFS.

The reference
-------------
A rolling window (`WINDOW_S`) of short-term loudness, sampled every
`SAMPLE_S`, and its `PERCENTILE`th percentile: "the loud part of the recent
track". The reference follows that percentile with a slow attack
(`ATTACK_TAU_S`, on top of the percentile's own delay) and a slower release.
Until the track has been heard louder than it started (the window's spread
reaching `SPREAD_KNOWN_DB`) the reference sits `PRIOR_HEADROOM_DB` above it, so
a cold start on an intro reads calm; that headroom fades after `PRIOR_HOLD_S`
over `PRIOR_FADE_S`, so a track that never gets louder is measured against
itself.

It is re-seeded (the window cleared, the headroom back) on a fast release:

- after `SILENCE_RESET_S` of blocks under the noise floor (a gap, a stop),
- on a big downward jump: the level more than `DROP_JUMP_DB` under the
  reference for `DROP_JUMP_HOLD_S` (a quieter record with no gap; a breakdown
  that trips it still reads calm, and its drop still reads high),
- when the analyser's track-change detector calls a new record, if the level
  is `TRACK_CHANGE_KEEP_DB` away from the reference.

A jump up of `UP_JUMP_DB` held `UP_JUMP_HOLD_S` drops the quieter history.

A fader move (same music, only the gain changed) is recognised by its unchanged
spectral shape and moves the reference by the step; see FADER_*.

The noise floor
---------------
`NOISE_FLOOR_DBFS` is the one absolute number. Below it nothing is music
(music starts `MUSIC_ON_DB` above it): `tier_energy` and `relative` are exactly
0, nothing enters the window, and the reference is never pulled down to
amplify room tone. Over it the reading is not scaled.

Cost: measured about 0.1 ms a block, 0.63 ms at most while level steps are
being weighed: scalar work, one percentile
over at most `WINDOW_S / SAMPLE_S` values, and medians over two seconds of
blocks. It reads the block the analyser already has, adds no buffering, and
nothing on the beat path waits for it. numpy only.
"""

from __future__ import annotations

import math
from collections import deque
from typing import Deque, Dict, Optional, Sequence

import numpy as np


class GainFreeEnergy:
    """Energy relative to the recent track, not to the input level."""

    # -- the absolute floor ----------------------------------------------------
    # Below the floor nothing is music; music starts MUSIC_ON_DB above it, so a
    # noise sitting on the floor never flickers in. Over the floor the reading
    # is not scaled (a soft gate would make a quiet send read lower than a
    # loud one). -48 dBFS keeps the harness's -50 dBFS room tone dark and
    # leaves a calm intro on a -18 dB send (about -42 dBFS) clear of it.
    NOISE_FLOOR_DBFS = -48.0
    MUSIC_ON_DB = 3.0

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

    # -- a fader move ------------------------------------------------------------
    # Turning the input up or down scales every frequency alike: the level
    # steps and the spectrum's shape does not move. A drop or a breakdown steps
    # the level AND changes the shape (the riser leaves, the kick and the bass
    # arrive). On every block the FADER_PRE_S before a split point FADER_POST_S
    # ago is compared with the FADER_POST_S after it, each as a power-weighted
    # average spectrum (stable across beats, unlike one block). A fader move:
    #   * the step is at least FADER_STEP_DB,
    #   * it happens at the split (FADER_EDGE_SHARE of it between the blocks
    #     either side), not as a crescendo,
    #   * the second half of the post window still holds it, and the post window
    #     has no decay slope (a chord or a crash dying away is the same timbre
    #     getting quieter, not a fader),
    #   * the average shape (log centroid, band shares) is within tolerance.
    # The reference then moves by the step, so no tier moves. Until a possible
    # step is decided, the tier reading holds its last value.
    FADER_PRE_S = 1.0
    FADER_POST_S = 1.0
    FADER_EDGE_S = 0.15
    FADER_STEP_DB = 6.0
    FADER_EDGE_SHARE = 0.6
    FADER_MAX_SLOPE_DB_S = 6.0
    FADER_CENTROID_TOL = 0.15    # |log ratio| of the average centroid (about 16%)
    FADER_SHARES_TOL = 0.10      # L1 distance of the average band shares
    # A step whose blocks since its edge already differ in shape by this much
    # (in units of the tolerances above), over at least FADER_EARLY_BLOCKS, is
    # music, not a fader: it is let go at once. A step counts as a level jump
    # (no drop named) only once FADER_LIKE_BLOCKS since its edge look like one.
    FADER_EARLY_REJECT = 2.0
    TIER_HOLD_LOOKBACK_S = 0.4   # how far back the held tier reading is taken from
    FADER_EARLY_BLOCKS = 3
    FADER_LIKE_BLOCKS = 2
    LEVEL_JUMP_HOLD_S = 4.0      # a fader move counts as a jump this long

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
    # A steady noise over the floor (a hum, a fan, an open mic) is measured
    # against itself like any material, and white noise reads bright. It has no
    # onsets, though: its blocks move well under ONSET_JUMP_DB. With none for
    # ONSETLESS_S the tier reading is capped at calm. Capped, not zeroed: it is
    # still "music", so a long pad-only breakdown is not taken for silence.
    ONSETLESS_S = 4.0
    ONSETLESS_CAP = 0.30

    # -- brightness (backlog #63) ------------------------------------------------
    # `level_energy` is what the rig's levels scale on: the raw level the look
    # was tuned on (`RAW_SCALE` x rms, as `schemas.audio.engine_energy` gives
    # it), corrected by how far the send sits from the send it was tuned on.
    # The send is learned from the reference above: `send_ref_db` follows
    # `reference_db` while it can be trusted (the prior headroom gone, no step
    # being weighed, no level jump) and holds otherwise, through silences,
    # releases and track changes: the booth's send outlives a record. A fader
    # move shifts it by the step at once.
    #
    # Why not the block's own ratio to the reference (`relative`)? Measured on
    # the harness: from a cold start the reference carries the prior headroom,
    # so a record that starts loud rendered at 0.4x for 20 s and more (the
    # dense track's p95 fell from about 0.3 to 0.11), and a steady noise just
    # over the floor, measured against itself, lit the rig. Until the send is
    # known the rig renders exactly as before (correction 1), and both stay
    # as they were.
    #
    # NOMINAL_REF_DBFS is where the reference settles on the render the drop
    # contracts were tuned on (tests/musical's intro/build/drop track, peak
    # 0.35: -18.42 dBFS, measured; the other reference renders settle between
    # -16.4 and -18.9), so that track renders as it always did. A hotter send
    # renders as that one: the one number that sets how bright the loud part
    # of a track is.
    NOMINAL_REF_DBFS = -18.4
    RAW_SCALE = 2.0
    # Learning towards a louder reference (dimming) is safe early; towards a
    # quieter one (brightening) waits for evidence: a build can make the track
    # "heard loud" while its loud part is still to come (measured: trusted from
    # 18 s at -28 dB on the harness's intro/build/drop, whose drop then rendered
    # 3.4 dB bright when brightening had no hold). So the trusted reference has
    # to stay under the send for SEND_DOWN_HOLD_S (a build is shorter) first.
    SEND_UP_TAU_S = 6.0
    SEND_DOWN_HOLD_S = 15.0
    # Brightening by more than SEND_SETTLED_DB (a send well under the nominal
    # one, after the hold) converges on SEND_DOWN_TAU_S. The last
    # SEND_SETTLED_DB brightens on the slower SEND_SETTLED_TAU_S with no hold
    # (a drop's reference still climbing from just under the send: measured,
    # a 3 s constant brightened the harness's drop track by 0.34 dB). With 10 s
    # for both, a -18 dB send on the club arc was still 0.21 dB off when the
    # breakdown stopped the reference being trusted, and kept that offset
    # through the next pass.
    SEND_DOWN_TAU_S = 5.0
    SEND_SETTLED_DB = 1.0
    SEND_SETTLED_TAU_S = 10.0
    SEND_TRUST_HEADROOM_DB = 0.05
    SEND_CORRECTION_MAX_DB = 24.0

    # -- how loud the record is mastered (backlog #64) -------------------------
    # #63 renders the loud part of every record at the nominal send, the level
    # the harness's reference renders reach. Those peak at 0.35 (-9 dBFS); a
    # released record peaks near full scale, so a loud club master's drop came
    # out about 11 dB dimmer than at the normal input level before #63 (the
    # club arc: 0.18 rig mean against 0.44).
    #
    # `plr_db` is the loud part's peaks over its loudness: the PERCENTILEth
    # percentile of each SAMPLE_S slot's highest block peak, over the window's
    # loud_db. A ratio of the track to itself, so no fader moves it. A hard
    # limited master reads low (the club arc 6.9 dB, the same arc limited
    # harder 4.0), a dynamic one high (the drop-contract track 9.2 to 9.3, the
    # click and drum renders 9.4 to 12, the arc unlimited 10.5 to 16). Inside
    # an intro, build or breakdown it reads about 15 dB on every record: the
    # window then has no loud part, so it only counts in the loud part.
    #
    # `peak_send_db` is learned like the send (the same rules, the same trust)
    # from where those peaks sit. `master_weight` (0..1) is how far the record
    # reads as a loud master: 0 at MASTER_PLR_DYNAMIC_DB and over, 1 at
    # MASTER_PLR_LOUD_DB and under. It moves only while the send is trusted and
    # the window holds the record's loud part: the reference (the window's loud
    # part) within MASTER_GATE_OPEN_DB of the learned send, fading out by
    # MASTER_GATE_SHUT_DB under it. It holds otherwise, through intros, builds,
    # breakdowns, silences and track changes, like the send. Measured on the
    # club arc: the moment's own level is not enough, the build climbs to
    # within 3 dB of the drop and reads 9 to 11 dB (the drop has left the
    # window), which took the weight to 0.45 and the late build 6 dB down; a
    # hard gate on it flipped a block apart at sends 0.07 dB apart, 0.11 dB.
    #
    # The peak send's last SEND_SETTLED_DB converges on PEAK_SETTLED_TAU_S, not
    # #63's slower constant: that one is there for a loudness reference still
    # climbing through a drop, and a master's peaks do not climb (the club
    # arc's read -0.45 dBFS from the drop's first bars). With 10 s a send
    # learned from below was still 0.13 dB off at the end of the arc, against
    # 0 from above. The hold before brightening by more than that is kept, and
    # that last dB brightens only as far as the window holds the record's loud
    # part (the weight's gate): in the club arc's second build, after the
    # breakdown, the window's peaks sat 0.38 dB under the drop's, and the drop
    # then started 0.38 dB over its steady level.
    #
    # The correction is #63's, blended by `master_weight` towards the one that
    # puts the loud part's peaks at NOMINAL_PEAK_DBFS (full scale): a loud
    # master renders as it did at the normal input level before #63, at any
    # gain. At weight 0 it is exactly #63's (the drop-contract track, whose
    # reading never falls under 9.17 while trusted, renders exactly as before).
    # A dynamic record mastered to full scale is rendered by #63 within about
    # 2 dB of the peak anchor anyway, so the weight is what keeps material that
    # peaks well under full scale (the reference renders, a quiet trio) from
    # being lifted by the distance to full scale.
    # -- a cold start (backlog #69) ---------------------------------------------
    # The send starts at the nominal one, an absolute level, and #63 trusts the
    # reference only once the prior headroom has gone. A real record seldom
    # shows the 9 dB of contrast that lifts it at once (the five CC BY records
    # in docs/REAL_RECORD_BENCH.md never do), so the headroom took its full
    # PRIOR_HOLD_S + PRIOR_FADE_S, and a quieter send then waited
    # SEND_DOWN_HOLD_S more: a -18 dB line-in rendered the first 60-130 s of
    # the first record at about 1/8 of 0 dB's brightness.
    #
    # So, once, while the send has never been learned: after SEED_MUSIC_S of
    # real music (onsets within ONSETLESS_S, so a steady hum or room tone never
    # counts; silence never counts; a release starts the count again) over a
    # window that is still flat (spread under SPREAD_FLAT_DB: no intro under a
    # louder part yet) and with no step being weighed, the send is taken from
    # the window itself: `send_ref_db` the window's loud part (no headroom),
    # and #64's `peak_send_db` and `master_weight` from its peaks and
    # mastering. Taken exactly, not eased from the nominal send: an easing
    # from an absolute start leaves each gain a different remainder, and #63's
    # learner then treats them differently (its SEND_SETTLED_DB line). Every
    # input is the music measured against itself, so a -18 dB copy takes
    # exactly the 0 dB copy's values 18 dB down, on the same block, and #63's
    # rules (all relative from then on) keep the two together. SEED_MUSIC_S is
    # PRIOR_HOLD_S: the moment #61 itself starts to believe that a record that
    # has not got louder is its own loud part. A record that has shown its
    # contrast by then (an intro, a build) is not seeded: #63's heard-loud
    # path, and its brightening hold, learn it as before.
    SEED_MUSIC_S = 20.0

    PLR_MIN_SAMPLES = 40
    NOMINAL_PEAK_DBFS = 0.0
    MASTER_PLR_LOUD_DB = 7.5
    MASTER_PLR_DYNAMIC_DB = 8.75
    MASTER_GATE_OPEN_DB = 1.0       # under the send
    MASTER_GATE_SHUT_DB = 3.0       # under the send
    MASTER_UP_TAU_S = 2.0
    MASTER_DOWN_TAU_S = 4.0
    PEAK_SETTLED_TAU_S = 4.0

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
        self._since_onset = 0.0
        self.releases = 0
        self.last_release: Optional[str] = None
        self.relative = 0.0
        self.short_relative = 0.0
        self.level = 0.0
        self.cue = 0.0
        self.tier_energy = 0.0
        self.music = False
        self.short_db = -120.0
        # A fader move (see FADER_*): the last FADER_PRE_S + FADER_POST_S of
        # blocks as (seconds, power, shape or None).
        self._blocks: Deque[tuple] = deque()
        self._pending = False
        self._fader_like = False
        self._edge: Optional[Dict] = None
        self._edge_quiet_until = float("-inf")
        self._was_pending = False
        self._held_tier = 0.0
        self._tier_hist: Deque[tuple] = deque()
        self.gain_offset_db = 0.0
        self.gain_steps = 0
        self.last_gain_step_db = 0.0
        self._since_gain_step = float("inf")
        # (seconds of music, step dB, shape distance, taken as a fader move):
        # the last few steps weighed, for the status and for tuning.
        self._clock = 0.0
        self.step_log: Deque[tuple] = deque(maxlen=64)
        # Backlog #63: the send (see NOMINAL_REF_DBFS) and the level the rig renders at.
        self.send_ref_db = self.NOMINAL_REF_DBFS
        self.send_learned = False
        self._send_below_s = 0.0
        self.send_correction_db = 0.0
        self.level_energy = 0.0
        # Backlog #64: the window's slot peaks (dBFS) and the mastering reading.
        self._peak_window: Deque[float] = deque(maxlen=self._window.maxlen)
        self._slot_peak_db = -120.0
        self._peak_db: Optional[float] = None
        self.plr_db: Optional[float] = None
        self.peak_send_db = self.NOMINAL_PEAK_DBFS
        self._peak_below_s = 0.0
        self.master_weight = 0.0
        # Backlog #69: real music heard since the window started, the window's
        # loud part and spread, and whether the send was taken from a cold start.
        self._seed_music_s = 0.0
        self._loud_db: Optional[float] = None
        self._spread_db = 0.0
        self.send_seeded = False

    @property
    def level_jump(self) -> bool:
        """Is the level jumping rather than the music moving?

        True during an undecided step, for LEVEL_JUMP_HOLD_S after a fader move,
        and while the level stands JUMP_NOT_DROP_DB over the track's reference
        (a louder record cut in). The engine names no drop meanwhile.
        """
        if self._fader_like or self._since_gain_step < self.LEVEL_JUMP_HOLD_S:
            return True
        return self.music and self.short_relative >= 10.0 ** (self.JUMP_NOT_DROP_DB / 20.0)

    def release(self, reason: str) -> None:
        """Fast release: the next music re-seeds the reference with the prior."""
        self._window.clear()
        self._peak_window.clear()
        self._slot_peak_db = -120.0
        self._peak_db = self.plr_db = None    # the next record's own; the weight holds
        self._sample_acc = 0.0
        self.reference_db = None
        self._age = 0.0
        self._heard_loud = False
        self._below_s = 0.0
        self._above_s = 0.0
        self._jump_pow = None
        self._seed_music_s = 0.0
        self._loud_db = None
        self._spread_db = 0.0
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
               track_changed: bool = False, bands: Optional[Sequence[float]] = None,
               peak: Optional[float] = None) -> float:
        """Advance one analysis block; returns `tier_energy`. Never raises.

        `rms` is the block's RMS (full scale 1.0), `centroid` its spectral
        centroid in Hz (None: no spectral cue this block), `bands` its band
        energies as shares of the spectrum (for telling a fader move from music),
        `peak` its highest absolute sample (None: no mastering reading, #64).
        """
        try:
            return self._update(rms, dt, centroid, track_changed, bands, peak)
        except Exception:
            self.relative = self.short_relative = self.level = self.tier_energy = 0.0
            self.level_energy = 0.0
            return 0.0

    def _shape(self, centroid: Optional[float], bands: Optional[Sequence[float]]) -> Optional[np.ndarray]:
        if centroid is None or bands is None:
            return None
        shares = np.asarray([float(b) for b in bands], dtype=float)
        if shares.size == 0 or not np.all(np.isfinite(shares)):
            return None
        total = float(shares.sum())
        if total <= 0.0:
            return None
        return np.concatenate(([math.log(centroid)], shares / total))

    def _shape_distance(self, a: np.ndarray, b: np.ndarray) -> float:
        """Under 1.0: the same spectral shape, within the fader tolerances."""
        return max(abs(a[0] - b[0]) / self.FADER_CENTROID_TOL,
                   float(np.abs(a[1:] - b[1:]).sum()) / self.FADER_SHARES_TOL)

    def _mean_db(self, blocks) -> float:
        return self._db(sum(b[1] for b in blocks) / len(blocks)) if blocks else -120.0

    def _median_db(self, blocks) -> float:
        return float(np.median([self._db(b[1]) for b in blocks])) if blocks else -120.0

    def _median_shape(self, blocks) -> Optional[np.ndarray]:
        """The typical block's shape. A fader keeps every block's shape; a kick
        or a hat in one window and not the other is a minority a median ignores
        (a power-weighted average is dominated by it on sparse material)."""
        shapes = [b[2] for b in blocks if b[2] is not None]
        if not shapes:
            return None
        return np.median(np.stack(shapes), axis=0)

    def _fader(self, power: float, dt: float, shape: Optional[np.ndarray]) -> bool:
        """Weigh the split FADER_POST_S ago; True while a possible step is undecided."""
        self._since_gain_step += dt
        self._clock += dt
        now = self._clock
        blocks = self._blocks
        blocks.append((now, power, shape))
        span = self.FADER_PRE_S + self.FADER_POST_S
        while blocks and now - blocks[0][0] > span:
            blocks.popleft()
        split = now - self.FADER_POST_S
        pre = [b for b in blocks if b[0] <= split]
        post = [b for b in blocks if b[0] > split]
        if not pre or not post:
            self._pending = False
            return False
        pre_db = self._median_db(pre)
        self._latch_step(pre, post, pre_db, now)
        if pre[0][0] > split - 0.8 * self.FADER_PRE_S or self.reference_db is None:
            return self._pending  # not a full second before the split yet
        delta = self._median_db(post) - pre_db
        if abs(delta) < self.FADER_STEP_DB:
            return self._pending
        sign = 1.0 if delta > 0 else -1.0
        edge = (self._median_db([b for b in post if b[0] <= split + self.FADER_EDGE_S])
                - self._median_db([b for b in pre if b[0] > split - self.FADER_EDGE_S]))
        if sign * edge < self.FADER_EDGE_SHARE * abs(delta):
            return self._pending  # not at this split (or a crescendo)
        held = self._median_db([b for b in post if b[0] > split + 0.5 * self.FADER_POST_S]) - pre_db
        times = np.asarray([b[0] for b in post])
        levels = np.asarray([self._db(b[1]) for b in post])
        slope = float(np.polyfit(times - times[0], levels, 1)[0]) if len(post) >= 4 else 0.0
        pre_shape, post_shape = self._median_shape(pre), self._median_shape(post)
        distance = (self._shape_distance(post_shape, pre_shape)
                    if pre_shape is not None and post_shape is not None else float("inf"))
        accepted = (sign * held >= self.FADER_STEP_DB and abs(slope) <= self.FADER_MAX_SLOPE_DB_S
                    and distance < 1.0)
        self.step_log.append((round(split, 2), round(delta, 2), round(distance, 2),
                              round(slope, 1), round(held, 2), accepted))
        if accepted:
            self._apply_gain_step(delta, self._mean_db(post))
            blocks.clear()
            self._edge = None
            self._pending = self._fader_like = False
        return self._pending

    def _latch_step(self, pre, post, pre_db: float, now: float) -> None:
        """Follow a possible step from its edge until the split test decides it.

        Latched when the last FADER_EDGE_S stands FADER_STEP_DB off the level
        before; the level and shape before are kept. While latched every block
        since the edge is weighed (a growing set, so one hat or kick is a
        minority): the step falling back (a kick dying away) or a different
        shape (music: a drop's kick and bass, a breakdown) lets it go at once.
        `_pending` (the tiers hold) is the latch; `_fader_like` (no drop is
        named) needs FADER_LIKE_BLOCKS since the edge that still look like a
        fader, so a real drop is never held back.
        """
        edge = self._edge
        if edge is None:
            recent = [b for b in post if b[0] > now - self.FADER_EDGE_S]
            if (now >= self._edge_quiet_until and recent
                    and abs(self._mean_db(recent) - pre_db) >= self.FADER_STEP_DB):
                start = recent[0][0]
                self._edge = edge = {"t": start, "db": pre_db, "shape": self._median_shape(pre),
                                     "up": self._mean_db(recent) > pre_db}
            else:
                self._pending = self._fader_like = False
                return
        since = [b for b in post if b[0] >= edge["t"]]
        step = self._mean_db(since) - edge["db"]
        holding = (step >= self.FADER_STEP_DB) if edge["up"] else (step <= -self.FADER_STEP_DB)
        shape = self._median_shape(since)
        distance = (self._shape_distance(shape, edge["shape"])
                    if shape is not None and edge["shape"] is not None else 0.0)
        music = len(since) >= self.FADER_EARLY_BLOCKS and distance >= self.FADER_EARLY_REJECT
        if not holding or music or now - edge["t"] > self.FADER_POST_S + self.FADER_EDGE_S:
            if music:
                # Not on this same edge again; a fader move right after it (a
                # kick just before the fader) must still be caught.
                self._edge_quiet_until = now + self.FADER_EDGE_S
            self._edge = None
            self._pending = self._fader_like = False
            return
        self._pending = True
        self._fader_like = len(since) >= self.FADER_LIKE_BLOCKS and distance < 1.0

    def _apply_gain_step(self, delta: float, held_db: float) -> None:
        """Move everything measured in dBFS by the fader's step."""
        factor = 10.0 ** (delta / 10.0)
        if self.reference_db is not None:
            self.reference_db += delta
        shifted = [v + delta for v in self._window]
        self._window.clear()
        self._window.extend(shifted)
        peaks = [v + delta for v in self._peak_window]
        self._peak_window.clear()
        self._peak_window.extend(peaks)
        self._slot_peak_db += delta
        if self._peak_db is not None:
            self._peak_db += delta
        if self._jump_pow is not None:
            self._jump_pow *= factor
        self._short_pow = 10.0 ** (held_db / 10.0)
        self._above_s = self._below_s = 0.0
        # The send moved by exactly the step (learned or still the nominal one).
        self.send_ref_db += delta
        self.peak_send_db += delta
        self.gain_offset_db += delta
        self.last_gain_step_db = delta
        self.gain_steps += 1
        self._since_gain_step = 0.0

    def _learn(self, send: float, target: float, below_s: float, dt: float,
               settled_tau: Optional[float] = None, settled_rate: float = 1.0) -> tuple:
        """One step of the send learner (#63's rules); returns (send, below_s).

        Dimming (the target over the send) is safe at once. The last
        SEND_SETTLED_DB brightens slowly with no hold, and the hold starts
        again, so a later dip waits for it at every send alike (whichever side
        each send converged from). More than SEND_SETTLED_DB under the send,
        brightening waits until the target has stayed there for the hold, then
        converges briskly; untrusted stretches (a breakdown re-seeded, a step
        weighed) pause the hold, because the caller does not call this then.
        `settled_rate` (0..1) scales the settled brightening's pace (#64's peak
        send: only while the window holds the record's loud part).
        """
        if target >= send:
            return self._ema(send, target, dt, self.SEND_UP_TAU_S), 0.0
        if target >= send - self.SEND_SETTLED_DB:
            tau = self.SEND_SETTLED_TAU_S if settled_tau is None else settled_tau
            return self._ema(send, target, dt * settled_rate, tau), 0.0
        below_s += dt
        if below_s >= self.SEND_DOWN_HOLD_S:
            send = self._ema(send, target, dt, self.SEND_DOWN_TAU_S)
        return send, below_s

    def _seed_send(self) -> None:
        """Backlog #69: take the send from the window, once, on a cold start (see SEED_MUSIC_S).

        Exactly, not eased: every value is the music against itself, so each
        gain lands on its own send on the same block, the fader's step apart.
        """
        self.send_ref_db = float(self._loud_db)
        self._send_below_s = 0.0
        if self._peak_db is not None:
            self.peak_send_db = float(self._peak_db)
            self._peak_below_s = 0.0
        if self.plr_db is not None:
            span = self.MASTER_PLR_DYNAMIC_DB - self.MASTER_PLR_LOUD_DB
            self.master_weight = min(1.0, max(0.0, (self.MASTER_PLR_DYNAMIC_DB - self.plr_db) / span))
        self.send_learned = self.send_seeded = True

    def _update_send(self, rms: float, dt: float, pending: bool) -> None:
        """Backlog #63: learn the send from a trusted reference; set `level_energy`.

        Backlog #64: also learn where the loud part's peaks sit (`peak_send_db`)
        and how hard the record is mastered (`master_weight`), and render a
        loud master as if its peaks sat at full scale.
        """
        trusted = (self.reference_db is not None and self.headroom_db <= self.SEND_TRUST_HEADROOM_DB
                   and not pending and not self.level_jump)
        if (not trusted and not self.send_learned and self._loud_db is not None
                and self._seed_music_s >= self.SEED_MUSIC_S and self._spread_db < self.SPREAD_FLAT_DB
                and not pending and not self.level_jump):
            self._seed_send()
        if trusted:
            self.send_learned = True
            self.send_ref_db, self._send_below_s = self._learn(
                self.send_ref_db, float(self.reference_db), self._send_below_s, dt)
            # How far the window holds the record's loud part: open with the
            # reference at most MASTER_GATE_OPEN_DB under the send, shut at
            # MASTER_GATE_SHUT_DB under it, linear between, so a send a few
            # hundredths of a dB off moves the weight by as little.
            closeness = float(self.reference_db) - self.send_ref_db
            gate = (closeness + self.MASTER_GATE_SHUT_DB) / (self.MASTER_GATE_SHUT_DB - self.MASTER_GATE_OPEN_DB)
            gate = min(1.0, max(0.0, gate))
            if self._peak_db is not None:
                self.peak_send_db, self._peak_below_s = self._learn(
                    self.peak_send_db, self._peak_db, self._peak_below_s, dt, self.PEAK_SETTLED_TAU_S,
                    settled_rate=gate)
            if self.plr_db is not None and gate > 0.0:
                span = self.MASTER_PLR_DYNAMIC_DB - self.MASTER_PLR_LOUD_DB
                goal = min(1.0, max(0.0, (self.MASTER_PLR_DYNAMIC_DB - self.plr_db) / span))
                tau = self.MASTER_UP_TAU_S if goal > self.master_weight else self.MASTER_DOWN_TAU_S
                self.master_weight = self._ema(self.master_weight, goal, dt * gate, tau)
        correction = self.NOMINAL_REF_DBFS - self.send_ref_db
        if self.master_weight > 0.0:
            at_full_scale = self.NOMINAL_PEAK_DBFS - self.peak_send_db
            correction = (1.0 - self.master_weight) * correction + self.master_weight * at_full_scale
        correction = max(-self.SEND_CORRECTION_MAX_DB, min(self.SEND_CORRECTION_MAX_DB, correction))
        self.send_correction_db = correction
        self.level_energy = min(1.0, self.RAW_SCALE * rms * 10.0 ** (correction / 20.0))

    def _update(self, rms: float, dt: float, centroid: Optional[float], track_changed: bool,
                bands: Optional[Sequence[float]] = None, peak: Optional[float] = None) -> float:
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

        if block_db < self.NOISE_FLOOR_DBFS:
            self._silent_s += dt
        else:
            self._silent_s = 0.0
        line = self.NOISE_FLOOR_DBFS + (0.0 if self.music else self.MUSIC_ON_DB)
        self.music = short_db > line and self._silent_s < self.SILENCE_BLOCKS_S
        if not self.music:
            if self._silent_s >= self.SILENCE_RESET_S and self.reference_db is not None:
                self.release("silence")
            self._onset_rate = self._ema(self._onset_rate, 0.0, dt, self.CUE_TAU_S)
            self._blocks.clear()
            self._pending = self._fader_like = self._was_pending = False
            self._edge = None
            self._tier_hist.clear()
            self.relative = self.short_relative = self.level = self.cue = self.tier_energy = 0.0
            self.level_energy = 0.0
            return 0.0

        # Cues: both ratios, so the fader moves neither.
        onset = block_db - short_db >= self.ONSET_JUMP_DB
        self._onset_rate = self._ema(self._onset_rate, (1.0 / dt) if onset else 0.0, dt, self.CUE_TAU_S)
        self._since_onset = 0.0 if onset else self._since_onset + dt
        if self._since_onset < self.ONSETLESS_S:
            self._seed_music_s += dt          # real music, not a steady hum (#69)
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
        # A fader move shifts the reference (and the short-term level) at once.
        pending = self._fader(power, dt, self._shape(centroid, bands))
        short_db = self.short_db = self._db(self._short_pow)
        self._age += dt
        if peak is not None and math.isfinite(float(peak)) and peak > 0.0:
            self._slot_peak_db = max(self._slot_peak_db, 20.0 * math.log10(float(peak)))
        self._sample_acc += dt
        while self._sample_acc >= self.SAMPLE_S:
            self._sample_acc -= self.SAMPLE_S
            self._window.append(short_db)
            if self._slot_peak_db > -120.0:
                self._peak_window.append(self._slot_peak_db)
            self._slot_peak_db = -120.0
        if len(self._window) >= self.MIN_SAMPLES:
            values = np.fromiter(self._window, float)
            loud_db, quiet_db = (float(v) for v in np.percentile(values, (self.PERCENTILE, self.LOW_PERCENTILE)))
        else:
            loud_db = quiet_db = short_db
        if len(self._peak_window) >= self.PLR_MIN_SAMPLES and len(self._window) >= self.PLR_MIN_SAMPLES:
            self._peak_db = float(np.percentile(np.fromiter(self._peak_window, float), self.PERCENTILE))
            self.plr_db = self._peak_db - loud_db
        spread = loud_db - quiet_db
        if len(self._window) >= self.MIN_SAMPLES:
            self._loud_db, self._spread_db = loud_db, spread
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

        # Two relative levels. The tiers read the short-term one (a bar-scale
        # judgement). `relative` is the block's own level against the reference:
        # the gain-free twin of the raw block energy the onset, drop and accent
        # logic was tuned on, kick transients included (a drop confirms on its
        # kicks standing over the build's peak, which a smoothed level hides).
        self.short_relative = 10.0 ** ((short_db - self.reference_db) / 20.0)
        self.relative = 10.0 ** ((self._db(power) - self.reference_db) / 20.0)
        self.level = min(1.0, self.REF_LEVEL * self.short_relative)
        self._update_send(rms, dt, pending)
        reading =self.LEVEL_WEIGHT * self.level + self.CUE_WEIGHT * self.cue
        if self._since_onset >= self.ONSETLESS_S:
            reading = min(reading, self.ONSETLESS_CAP)
        if pending:
            # While a step is being weighed the tiers keep the reading from before
            # its edge (the lowest of the last moment for a step up, the highest
            # for a step down, so a block that slipped in before the latch does
            # not stick). The relative level carries on: D11's drop confirmation
            # is timed on it.
            if not self._was_pending:
                recent = [v for t, v in self._tier_hist if t >= self._clock - self.TIER_HOLD_LOOKBACK_S]
                up = self._edge is None or self._edge.get("up", True)
                self._held_tier = (min(recent) if up else max(recent)) if recent else self.tier_energy
            self.tier_energy = self._held_tier
        else:
            self.tier_energy = reading
        self._was_pending = pending
        self._tier_hist.append((self._clock, reading))
        while self._tier_hist and self._clock - self._tier_hist[0][0] > self.TIER_HOLD_LOOKBACK_S:
            self._tier_hist.popleft()
        return self.tier_energy

    # ------------------------------------------------------------------
    def status(self) -> Dict:
        """Read-only view for the meter and the API."""
        return {
            "tier_energy": round(self.tier_energy, 4),
            "relative": round(self.relative, 4),
            "short_relative": round(self.short_relative, 4),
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
            "gain_offset_db": round(self.gain_offset_db, 2),
            "gain_steps": int(self.gain_steps),
            "level_jump": bool(self.level_jump),
            "level_energy": round(self.level_energy, 4),
            "send_ref_db": round(self.send_ref_db, 2),
            "send_learned": bool(self.send_learned),
            "send_seeded": bool(self.send_seeded),
            "send_correction_db": round(self.send_correction_db, 2),
            "plr_db": round(self.plr_db, 2) if self.plr_db is not None else None,
            "peak_send_db": round(self.peak_send_db, 2),
            "master_weight": round(self.master_weight, 3),
        }
