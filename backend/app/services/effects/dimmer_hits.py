"""D11: smart automatic hits.

The show places its own hits. There are no hit, flash or bump buttons: this
module listens to the analysis the engine already has (energy, the bands,
spectral flux, the beat clock, the section and the drop projection) and
decides when a hit lands, what kind it is and on which fixtures.

What it fires
-------------
* **Drop** (`drop`): the whole rig (every fixture but dedicated strobes) to
  full on the drop's downbeat, the 1 of the bar, decaying over 2 beats back to
  whatever is underneath. When the drop was anticipated it is a
  **blackout-then-hit**: the rig drains to black over the last beats of the
  build and is at exactly 0.0 for the last beat, then the hit lands on the
  downbeat. A drop the detector names without warning is hit on the next
  downbeat, without a blackout (the drop is already playing).
* **Impact** (`impact`): a sudden jump of the low end and the level together
  (a kick and crash after a break). The accent fixtures bump together, 1 beat
  decay, and the audience-facing fixtures pop.
* **Accent** (`accent`): a snare or clap, a jump of the high band that the low
  end does not share. The next slot of the accent fixtures bumps, half a beat
  decay. Successive accents walk the accent fixtures in selection order.
* **Pop** (`pop`): a quarter-beat pop on the audience-facing fixtures
  (blinders, or the room's static washes and pars), with each impact.

Every length is in beats at the current tempo; nothing runs at a rate in Hz.
Nothing here strobes. A hit is one rise followed by a decay, and every one is
granted by the flash ledger below before it fires.

Debounce
--------
An onset is a z-score against the band's own running mean and spread, so the
gates read the same at any fader level. Each detector has hysteresis (it fires
on crossing `on` and re-arms only after falling under half of it), and each
kind of hit has a minimum spacing in beats and a cap per bar. A dense run of
transients is therefore a bounded number of hits per bar, never one per
transient. Nothing fires while a drop is draining or black.

Anticipation
------------
Two sources project the drop's downbeat onto the beat clock:

* the section manager's `DropPredictor` (its `target_bar`), when it is pending
  with enough confidence;
* this module's own build watch: a build (the detector's buildup section, or
  two bars of rising level with a snare roll under them) is anchored to its
  first bar, and the drop is projected 8 bars on, then 16 if 8 passes. Its
  confidence grows with the rise of the level or of the high band (a riser)
  from the build's first bar to its last, and with the density of high-band
  onsets (a snare roll).

The target beat is read again on every frame from the live bar line, so a bar
line voted a beat elsewhere moves the hit with it. The hit fires on the first
frame at or after that beat: at 60 fps it lands within one frame (17 ms).

The flash limit
---------------
`FlashLedger` watches the final level of every fixture on every frame (after
the look, the automatic layer, the operator's effects and the hits are mixed)
and counts flashes as the G2 output stage does: a rise of 0.18 of full above
the lowest level of the last 100 ms, counted once per 75 ms attack, per
fixture and on the rig's mean. A hit is granted only if every fixture it would
flash, and the rig if it would flash the rig, has a flash left in the window.
Accents and impacts also leave one for the layer underneath, so a D5 bump
that follows is not smeared by the stage. A hit with no budget is skipped and
counted, never fired late or slowed.

For a drop the budget is made, not hoped for. From the beat boundary at least
one flash window (1.1 s at the default limit) before the downbeat, the rig's
level may not rise at all: each fixture is held at or under its own level of
the frame before, scaled down to 0.0 by the start of the last beat. With no
rise anywhere in the window, the downbeat's flash is always within budget.
With no flash budget at all (a cap of 0) there is no drain, no blackout and
no hit. A drain or blackout whose drop is called off is released at
`RELEASE_PER_S`, 0.15 of full in 100 ms, under the stage's flash line.

Layering (D7)
-------------
The hits are the mixer's `hits` layer, over the automatic layer (D5) and under
the operator's effects: a hit's level is HTP over what is below (it only adds
light, and its decay hands back to the layer underneath with no step), and
the drain and blackout are ceilings that always replace what is below, so the
blackout is exactly 0.0, DMX 0. An operator group on LTP is above the hits and
keeps its fixtures.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, Hashable, List, Mapping, Optional, Sequence, Tuple

from . import live_dimmer
from .group_dimmer import STAGE_STRICT_HZ, bump_level, flash_allowance

# Mirrors of the output stage's flash rule (services/dmx/output_stage.py).
FLASH_FREE_RISE = 0.18
FLASH_WINDOW_S = 0.100
FLASH_ATTACK_S = 0.075
_EPS = 1e-6

DROP, IMPACT, ACCENT, POP = "drop", "impact", "accent", "pop"
HIT_TYPES = (DROP, IMPACT, ACCENT, POP)

# Decays, in beats at the current tempo.
DROP_DECAY_BEATS = 2.0
IMPACT_DECAY_BEATS = 1.0
ACCENT_DECAY_BEATS = 0.5
POP_DECAY_BEATS = 0.25

# Debounce, in beats.
ACCENT_MIN_BEATS = 1.0
IMPACT_MIN_BEATS = 4.0
# After a drop hit, nothing else fires for this long.
AFTER_DROP_QUIET_BEATS = 2.0
# One drop hit per this many beats at most (a second "drop" from the
# detector inside it is the same drop).
DROP_REPEAT_BEATS = 16.0

# The blackout before an anticipated drop: the last beat.
BLACK_BEATS = 1.0
# The drain starts this many beats before the hit at most (one bar).
DRAIN_MAX_BEATS = 4.0
DRAIN_MARGIN_S = 0.05
# How fast a called-off drain or blackout gives the light back: 0.15 of full
# per 100 ms, under the stage's flash line of 0.18.
RELEASE_PER_S = 1.5
# The drop hit waits this long past the target beat for the audio to confirm
# it; with no confirmation the blackout glides back and nothing is hit. A drop
# that never comes therefore only ever took light away.
LATE_FIRE_BEATS = 0.25
# A confirming block this early (the clock's beat a touch behind the music)
# still counts; the hit then fires on the frame that crosses the target.
CONFIRM_EARLY_BEATS = 0.25
# What confirmation means, the engine's own drop confirmation restated
# (effects_engine `_drop_confirms`): louder than the build's peak (which
# forgets at 0.25 a second), the low end back by a real step, and the
# programme loud in its own normalised terms. A moderate one-shot over a
# decaying build, then a breakdown, is refused on every term.
CONFIRM_ENERGY_STEP = 1.15
CONFIRM_BASS_STEP = 0.25
CONFIRM_BASS_HEADROOM = 0.45
CONFIRM_BASS_FLOOR = 0.45
CONFIRM_MIN_PROGRAMME = 0.60
CONFIRM_REF_DECAY = 0.25
# A drop the detector names this soon after a downbeat is hit at once.
REACTIVE_GRACE_BEATS = 0.1
# The detector naming the drop confirms a plan only this close before its
# target. Earlier, the drop came before the projection: the plan is let go.
DETECTOR_CONFIRM_BEATS = 0.5

# Accents walk the accent fixtures in this many slots at most.
ACCENT_SLOTS = 4

# Sensitivity, 0-1. The defaults below are at 0.5.
SENSITIVITY_DEFAULT = 0.5
# Below this energy nothing is an onset: quiet material is not hit.
ABS_ENERGY_FLOOR = 0.08

# Onset tracker: running mean and spread of each feature.
TRACK_TAU_S = 1.5
# Snare roll: a block whose high band rises by this share of its mean.
ROLL_STEP = 0.12
# Own build watch.
BUILD_RISE_FULL = 0.20   # the level up 20% from the build's first bar = full rise
BUILD_RISER_FULL = 0.30  # the high band up 30% = a full riser
BUILD_ROLL_FULL = 2.0    # high-band onsets per beat for a full snare roll
BUILD_PHRASES = (8, 16)
BUILD_GRACE_BARS = 0.5
BUILD_RISING_STEP = 1.03

CALM_SECTIONS = ("breakdown", "intro", "outro")


def _finite(value, fallback: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    return number if math.isfinite(number) else fallback


def _clamp01(value: float) -> float:
    return 0.0 if value < 0.0 else (1.0 if value > 1.0 else value)


def normalise_sensitivity(value) -> float:
    number = _finite(value, float("nan"))
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        raise ValueError("sensitivity must be a number between 0 and 1")
    return number


def onset_threshold(sensitivity: float) -> float:
    """The z-score an onset has to reach: 3.5 at 0, 2.5 at 0.5, 1.5 at 1."""
    return 3.5 - 2.0 * _clamp01(sensitivity)


def drop_gate(sensitivity: float) -> float:
    """The confidence a projected drop needs before the rig is drained for it."""
    return 0.75 - 0.4 * _clamp01(sensitivity)


def accents_per_bar(sensitivity: float) -> int:
    return 1 + int(round(2.0 * _clamp01(sensitivity)))


# --- the flash ledger --------------------------------------------------------


class _Lane:
    """One fixture's (or the rig's) recent levels and flashes, as the stage sees them."""

    __slots__ = ("levels", "flashes", "open_until", "last")

    def __init__(self) -> None:
        self.levels: Deque[Tuple[float, float]] = deque()
        self.flashes: Deque[float] = deque(maxlen=32)
        self.open_until = -1e9
        self.last = 0.0

    def floor(self, now: float) -> float:
        lowest = self.last
        for t, level in self.levels:
            if t >= now - FLASH_WINDOW_S - _EPS and level < lowest:
                lowest = level
        return lowest

    def push(self, now: float, level: float) -> None:
        ceiling = max(self.last, self.floor(now) + FLASH_FREE_RISE)
        if level > ceiling + _EPS and now >= self.open_until - _EPS:
            self.flashes.append(now)
            self.open_until = now + FLASH_ATTACK_S
        self.levels.append((now, level))
        while self.levels and self.levels[0][0] < now - FLASH_WINDOW_S - _EPS:
            self.levels.popleft()
        self.last = level

    def would_flash(self, now: float, level: float) -> bool:
        return level > max(self.last, self.floor(now) + FLASH_FREE_RISE) + _EPS

    def recent(self, now: float, window: float) -> int:
        return sum(1 for t in self.flashes if t > now - window + _EPS)


class FlashLedger:
    """The final level of every fixture, frame by frame, and the flashes the stage would count."""

    def __init__(self) -> None:
        self.lanes: Dict[Hashable, _Lane] = {}
        self.rig = _Lane()
        self.last_t: Optional[float] = None

    def clear(self) -> None:
        self.lanes.clear()
        self.rig = _Lane()
        self.last_t = None

    def observe(self, now: float, levels: Mapping[Hashable, float]) -> None:
        now = float(now)
        if self.last_t is not None and now < self.last_t - 1.0:
            self.clear()  # a new time base
        self.last_t = now
        total = 0.0
        for fid, level in levels.items():
            lane = self.lanes.get(fid)
            if lane is None:
                # From dark, as the stage's own history starts: a rig coming up
                # is a flash to the stage, so it is one here too.
                lane = self.lanes[fid] = _Lane()
            lane.push(now, float(level))
            total += float(level)
        if len(self.lanes) > len(levels) * 2 + 16:
            # Fixtures that left the rig.
            for fid in [f for f in self.lanes if f not in levels]:
                del self.lanes[fid]
        self.rig.push(now, total / len(levels) if levels else 0.0)

    def last(self, fid: Hashable) -> float:
        lane = self.lanes.get(fid)
        return lane.last if lane is not None else 0.0

    def grant(self, now: float, targets: Mapping[Hashable, float], allowed: int, window: float,
              reserve: int = 0, all_or_nothing: bool = True) -> List[Hashable]:
        """The fixtures of `targets` (fixture -> the level the hit takes it to) that may flash now.

        A fixture that would not flash (already lit near the level) needs no
        budget. One that would needs fewer than `allowed - reserve` flashes in
        the window. The rig's mean is checked the same way when the hit would
        flash the rig; if it may not, nothing is granted.
        """
        budget = allowed - reserve
        if allowed <= 0 or budget <= 0:
            return []
        granted: List[Hashable] = []
        for fid, level in targets.items():
            lane = self.lanes.get(fid)
            if lane is None or not lane.would_flash(now, level):
                granted.append(fid)
            elif lane.recent(now, window) < budget:
                granted.append(fid)
            elif all_or_nothing:
                return []
        if not granted:
            return []
        n = max(1, len(self.lanes))
        if self.lanes:
            raised = sum(max(0.0, targets[fid] - self.last(fid)) for fid in granted if fid in targets)
            rig_level = self.rig.last + raised / n
            if self.rig.would_flash(now, rig_level) and self.rig.recent(now, window) >= budget:
                return []
        return granted


# --- onsets ------------------------------------------------------------------


class _Track:
    """A feature's running mean and spread; `z` is measured against the past."""

    __slots__ = ("tau", "mean", "dev")

    def __init__(self, tau: float = TRACK_TAU_S) -> None:
        self.tau = tau
        self.mean: Optional[float] = None
        self.dev = 0.0

    def z(self, x: float, dt: float) -> float:
        if self.mean is None:
            self.mean = x
            return 0.0
        spread = max(self.dev, 0.03 + 0.05 * abs(self.mean))
        z = (x - self.mean) / spread
        a = 1.0 - math.exp(-max(0.0, dt) / self.tau)
        self.mean += (x - self.mean) * a
        self.dev += (abs(x - self.mean) - self.dev) * a
        return z


class _Gate:
    """Hysteresis: fires on crossing `on`, re-arms under half of it."""

    __slots__ = ("armed",)

    def __init__(self) -> None:
        self.armed = True

    def step(self, score: float, on: float) -> bool:
        if self.armed and score >= on:
            self.armed = False
            return True
        if not self.armed and score < on * 0.5:
            self.armed = True
        return False


@dataclass
class AudioBlock:
    """One analysis block as `update_audio` received it, stamped with the engine time."""

    t: float
    energy: float = 0.0
    bass: float = 0.0
    mid: float = 0.0
    high: float = 0.0
    flux: float = 0.0
    is_beat: bool = False
    # Loudness against this material's own reference (0.5 = the reference),
    # or None when the source publishes none.
    programme: Optional[float] = None
    # Backlog #70: the block's level on a scale with no moving parts, for the
    # build watch's bar-against-bar comparisons. `energy` is the level against
    # the track's reference, which moves on its own (on a flat record its cold
    # start headroom fades over 40 s and the level climbs 8 dB): a build that is
    # not there, decided on a 3% edge that a few ms of beat clock tip one way
    # at one gain and the other way at another. This one is linear in the
    # signal (the raw level, unclipped, recognised fader moves taken out), so
    # every ratio of it is the same at any input gain. None: `energy`.
    level: Optional[float] = None


@dataclass
class _BarStats:
    energy: float = 0.0
    high: float = 0.0
    rolls: int = 0
    # The blocks' weight in this bar. #70: a block that straddles the bar line
    # counts in both bars by its overlap, so a bar line a few ms elsewhere (the
    # beat clock settles a few ms apart at two gains) moves a bar's mean by a
    # sliver, not by a whole kick's block.
    blocks: float = 0.0
    # #70: the trend level (`AudioBlock.level`), which the bars are compared on.
    # `energy` (against the track) only answers "is this quiet material".
    level: float = 0.0

    def add(self, block: AudioBlock, high: float, weight: float) -> None:
        if weight <= 0.0:
            return
        level = block.energy if block.level is None else block.level
        self.energy += max(0.0, block.energy) * weight
        self.level += max(0.0, _finite(level, 0.0)) * weight
        self.high += high * weight
        self.blocks += weight

    def mean_energy(self) -> float:
        return self.energy / self.blocks if self.blocks else 0.0

    def mean_level(self) -> float:
        return self.level / self.blocks if self.blocks else 0.0

    def mean_high(self) -> float:
        return self.high / self.blocks if self.blocks else 0.0


class BuildWatch:
    """A build-up from the audio and the section: its anchor bar, its evidence, its projected drop."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.bar: Optional[int] = None
        self.current = _BarStats()
        self.history: Deque[Tuple[int, _BarStats]] = deque(maxlen=24)
        self.anchor: Optional[int] = None
        self.phrase_index = 0
        self.confidence = 0.0
        self.rise = 0.0
        self.riser = 0.0
        self.roll = 0.0
        self.section_build = False
        self._prev_high: Optional[float] = None
        self.quiet_bars = 0

    def forget_build(self) -> None:
        self.anchor = None
        self.phrase_index = 0
        self.confidence = 0.0
        self.rise = self.riser = self.roll = 0.0

    def observe(self, block: AudioBlock, bar: Optional[float], section: str, span: float = 0.0) -> None:
        """One block. `bar` is the bar position at the block's end (a bar
        number, or a fractional position on the clock's bars); `span` is the
        block's length in bars. With a span, a block across a bar line is shared
        between the two bars by its overlap; without one it is all in `bar`."""
        high = max(0.0, block.high)
        if self._prev_high is not None:
            mean_h = self.current.mean_high() if self.current.blocks else high
            if high - self._prev_high > ROLL_STEP * max(mean_h, 0.1):
                self.current.rolls += 1
        self._prev_high = high
        if bar is None:
            return
        pos = float(bar)
        index = int(math.floor(pos))
        span = max(0.0, _finite(span, 0.0))
        before = 0.0
        if span > 0.0 and pos - span < index:
            before = min(1.0, (index - (pos - span)) / span)
        if self.bar is None:
            self.bar = index
        if index != self.bar:
            # Only a block crossing into the very next bar has a share in the bar it left.
            shared = before if index == self.bar + 1 else 0.0
            if index > self.bar and (self.current.blocks or shared):
                self.current.add(block, high, shared)
                self.history.append((self.bar, self.current))
                self._bar_done(section)
            self.bar = index
            self.current = _BarStats()
            self.current.add(block, high, 1.0 - shared)
        else:
            self.current.add(block, high, 1.0)
        bar = index
        building = section == "buildup"
        if building and not self.section_build and self.anchor is None:
            # The detector commits a build a bar or two late: count back the
            # bars that were already rising.
            back = 0
            bars = list(self.history)
            for i in range(len(bars) - 1, 0, -1):
                if back >= 2:
                    break
                if bars[i][1].mean_level() >= bars[i - 1][1].mean_level() * BUILD_RISING_STEP:
                    back += 1
                else:
                    break
            self.anchor = bar - back
            self.phrase_index = 0
        self.section_build = building
        if section in CALM_SECTIONS or section == "drop":
            self.forget_build()

    def _bar_done(self, section: str) -> None:
        bars = list(self.history)
        if self.anchor is None and len(bars) >= 3:
            # Two bars of rising level over a snare roll, without the detector.
            # The rise is measured on the trend level; "not quiet material" on
            # the level against the track (both gain free, #70).
            (b0, s0), (b1, s1), (b2, s2) = bars[-3:]
            if (s1.mean_level() >= s0.mean_level() * BUILD_RISING_STEP
                    and s2.mean_level() >= s1.mean_level() * BUILD_RISING_STEP
                    and s2.rolls / 4.0 >= 1.0 and s2.mean_energy() > ABS_ENERGY_FLOOR):
                self.anchor = b1
                self.phrase_index = 0
        if self.anchor is None:
            self.confidence = 0.0
            return
        inside = [(b, s) for b, s in bars if b >= self.anchor]
        if not inside:
            return
        first, last = inside[0][1], inside[-1][1]
        e0, h0 = first.mean_level(), first.mean_high()
        self.rise = _clamp01((last.mean_level() / e0 - 1.0) / BUILD_RISE_FULL) if e0 > 1e-9 else 0.0
        self.riser = _clamp01((last.mean_high() / h0 - 1.0) / BUILD_RISER_FULL) if h0 > 1e-6 else 0.0
        self.roll = _clamp01(last.rolls / 4.0 / BUILD_ROLL_FULL)
        lift = max(self.rise, self.riser)
        if section == "buildup":
            self.confidence = 0.4 + 0.3 * lift + 0.3 * self.roll
        else:
            self.confidence = 0.8 * min(lift, self.roll)
            if self.confidence < 0.2:
                self.quiet_bars += 1
                if self.quiet_bars >= 2:
                    self.forget_build()
                    self.quiet_bars = 0
                return
        self.quiet_bars = 0

    def target_bar(self, bars_now: float) -> Optional[float]:
        """The projected drop's bar line, on the clock's bar count, or None."""
        if self.anchor is None:
            return None
        while self.phrase_index < len(BUILD_PHRASES):
            target = self.anchor + BUILD_PHRASES[self.phrase_index]
            if bars_now - target <= BUILD_GRACE_BARS:
                return float(target)
            self.phrase_index += 1
        self.forget_build()
        return None


# --- the director ---------------------------------------------------------------


@dataclass
class HitSettings:
    enabled: bool = True
    sensitivity: float = SENSITIVITY_DEFAULT
    # The accent fixtures in selection order; None takes the rig's default.
    accent_fixtures: Optional[List[str]] = None


@dataclass
class HitInput:
    """What the engine knows on this frame."""

    now: float
    beats: Optional[float]
    bar_offset: int = 0
    bpm: float = 120.0
    flash_hz: float = STAGE_STRICT_HZ
    section: str = ""
    # The section manager's projected drop.
    predicted: bool = False
    predicted_confidence: float = 0.0
    # Seconds to the projected drop (negative once it has passed). Projected on
    # the beat clock and snapped to the nearest bar line: the drop is on a 1.
    predicted_seconds: float = 0.0
    # The fixtures, each list in selection order.
    rig: Sequence[Hashable] = ()
    accents: Sequence[Hashable] = ()
    pops: Sequence[Hashable] = ()
    # D12: False in stage/camera mode. An anticipated drop is then hit on its
    # downbeat (still confirmed by the audio) with no drain and no blackout.
    blackout_allowed: bool = True


@dataclass
class HitFrame:
    """The hits layer on one frame: levels (HTP over what is below) and ceilings (always replace)."""

    levels: Dict[Hashable, float] = field(default_factory=dict)
    ceilings: Dict[Hashable, float] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.levels or self.ceilings)


@dataclass
class _Envelope:
    kind: str
    t: float
    decay_s: float
    fixtures: Tuple[Hashable, ...]
    peak: float = 1.0


@dataclass
class HitRecord:
    kind: str
    t: float
    beat: Optional[float]
    fixtures: Tuple[Hashable, ...]
    source: str = ""
    late_ms: Optional[float] = None


@dataclass
class DropPlan:
    target_beat: float
    source: str           # "predicted", "build" or "reactive"
    confidence: float
    phase: str = "watching"   # watching, drain, black
    drain_from: Optional[float] = None   # beats before the hit the drain began at
    fixtures: Tuple[Hashable, ...] = ()
    # Drain: each fixture's ceiling before the scale, never rising, and the
    # scale of the last frame. Output <= held x scale <= the frame before's.
    held: Dict[Hashable, float] = field(default_factory=dict)
    last_scale: float = 1.0
    # The hit needs the audio to agree that the drop landed (a reactive plan
    # is the detector's own drop, so it already has). The build's level and
    # low end, measured before the target, are what the drop has to beat.
    confirmed: bool = False
    # The detector named the drop for this plan: its target is no longer re-read.
    source_hold: bool = False
    ref_energy: float = 0.0
    ref_bass: float = 0.0
    ref_t: Optional[float] = None


class SmartHits:
    """The automatic hits for the engine to call once a frame."""

    def __init__(self) -> None:
        self.settings = HitSettings()
        self.ledger = FlashLedger()
        self.build = BuildWatch()
        self._blocks: Deque[AudioBlock] = deque(maxlen=16)
        self._reset_state()

    def _reset_state(self) -> None:
        self.engaged = False
        self._tracks = {name: _Track() for name in ("energy", "bass", "high", "flux")}
        self._snare_gate = _Gate()
        self._impact_gate = _Gate()
        self._last_block_t: Optional[float] = None
        self._pending: List[Tuple[str, float]] = []
        self._envelopes: List[_Envelope] = []
        self._release: Dict[Hashable, float] = {}
        self._release_t: Optional[float] = None
        self.plan: Optional[DropPlan] = None
        self._last_section = ""
        self._last_drop_beat: Optional[float] = None
        self._last_impact_beat: Optional[float] = None
        self._last_accent_beat: Optional[float] = None
        self._accent_bar: Optional[int] = None
        self._accent_bar_count = 0
        self._accent_slot = 0
        self._accent_key: Optional[Tuple] = None
        self.last_hit: Optional[HitRecord] = None
        self.last_drop: Optional[HitRecord] = None
        self.history: Deque[HitRecord] = deque(maxlen=12)
        self.counts: Dict[str, int] = {kind: 0 for kind in HIT_TYPES}
        self.debounced = 0
        self.skipped_for_flash_limit = 0
        self.cancelled_drops = 0
        self.last_input: Optional[HitInput] = None
        self.build.reset()

    # --- control -------------------------------------------------------------

    def configure(self, enabled: Optional[bool] = None, sensitivity=None,
                  accent_fixtures: Optional[Sequence[str]] = None, clear_accents: bool = False) -> None:
        """Raises ValueError for a sensitivity outside 0-1; nothing changes then."""
        sens = normalise_sensitivity(sensitivity) if sensitivity is not None else None
        if enabled is not None:
            self.settings.enabled = bool(enabled)
            if not enabled:
                self.release()
        if sens is not None:
            self.settings.sensitivity = sens
        if clear_accents:
            self.settings.accent_fixtures = None
        elif accent_fixtures is not None:
            self.settings.accent_fixtures = list(dict.fromkeys(str(f) for f in accent_fixtures)) or None
        self._accent_key = None

    def feed(self, block: AudioBlock) -> None:
        """One analysis block, from the audio callback. Consumed on the next frame."""
        self._blocks.append(block)

    def release(self) -> None:
        """Let go of the rig: no more hits, and any drain or blackout glides back."""
        if self.plan is not None and self.plan.phase in ("drain", "black"):
            self._release_fixtures(self.plan.fixtures)
        self.plan = None
        self._envelopes = []
        self._pending = []
        self.engaged = False

    def forget(self) -> None:
        """A new song or a new rig: everything heard and planned is forgotten."""
        blocks_kept = self._blocks
        self._reset_state()
        self._blocks = blocks_kept
        self._blocks.clear()
        self.ledger.clear()

    # --- detection -------------------------------------------------------------

    def _observe(self, block: AudioBlock, inp: HitInput) -> None:
        dt = 1.0 / 21.5 if self._last_block_t is None else max(1e-3, min(0.25, block.t - self._last_block_t))
        self._last_block_t = block.t
        energy = max(0.0, _finite(block.energy, 0.0))
        bass = max(0.0, _finite(block.bass, 0.0))
        self._confirm_block(block, energy, bass, inp)
        ze = self._tracks["energy"].z(energy, dt)
        zb = self._tracks["bass"].z(bass, dt)
        zh = self._tracks["high"].z(max(0.0, _finite(block.high, 0.0)), dt)
        zf = self._tracks["flux"].z(max(0.0, _finite(block.flux, 0.0)), dt)
        on = onset_threshold(self.settings.sensitivity)
        loud = energy >= ABS_ENERGY_FLOOR
        impact_score = min(zb, ze) if loud else 0.0
        bright = max(zh, 0.5 * (zh + zf))
        snare_score = bright if (loud and zh > 0.0 and zb < 0.6 * zh) else 0.0
        impact = self._impact_gate.step(impact_score, on * 1.2)
        snare = self._snare_gate.step(snare_score, on)
        if impact:
            self._pending.append((IMPACT, block.t))
        elif snare:
            self._pending.append((ACCENT, block.t))
        # #70: the block is placed on the clock where it was played (it ends at
        # `block.t`, up to a frame or, at engagement, a queue's length before
        # this frame), and shared across a bar line by its overlap.
        bar, span = None, 0.0
        if inp.beats is not None and math.isfinite(float(inp.beats)):
            bpm = _finite(inp.bpm, 120.0) if _finite(inp.bpm, 0.0) > 0.0 else 120.0
            end_beat = float(inp.beats) - max(0.0, float(inp.now) - block.t) * bpm / 60.0
            bar = (end_beat - inp.bar_offset) / 4.0
            span = dt * bpm / 240.0
        self.build.observe(block, bar, inp.section, span)

    def _confirm_block(self, block: AudioBlock, energy: float, bass: float, inp: HitInput) -> None:
        """Before the target: follow the build's peak. From just before it: did the drop land?"""
        plan = self.plan
        if plan is None or plan.confirmed or inp.beats is None:
            return
        r = plan.target_beat - float(inp.beats)
        if r > CONFIRM_EARLY_BEATS:
            dt = 0.0 if plan.ref_t is None else max(0.0, min(0.25, block.t - plan.ref_t))
            plan.ref_t = block.t
            plan.ref_energy = max(energy, plan.ref_energy - CONFIRM_REF_DECAY * dt)
            plan.ref_bass = max(bass, plan.ref_bass - CONFIRM_REF_DECAY * dt)
            return
        if plan.ref_t is None:
            plan.ref_energy = self._tracks["energy"].mean or 0.0
            plan.ref_bass = self._tracks["bass"].mean or 0.0
            plan.ref_t = block.t
        ref_b = plan.ref_bass
        bass_gate = max(CONFIRM_BASS_FLOOR, ref_b + CONFIRM_BASS_STEP, ref_b + (1.0 - ref_b) * CONFIRM_BASS_HEADROOM)
        programme = block.programme
        if energy >= ABS_ENERGY_FLOOR and energy >= plan.ref_energy * CONFIRM_ENERGY_STEP \
                and bass >= bass_gate and programme is not None and programme >= CONFIRM_MIN_PROGRAMME:
            plan.confirmed = True

    # --- per frame -------------------------------------------------------------

    def render(self, inp: HitInput) -> HitFrame:
        """The hits layer on this frame. Call `ledger.observe` with the final levels after the mix."""
        self.engaged = True
        self.last_input = inp
        now = float(inp.now)
        while self._blocks:
            self._observe(self._blocks.popleft(), inp)
        frame = HitFrame()
        if not self.settings.enabled:
            self._pending = []
            self._apply_release(frame, now)
            return frame
        bpm = _finite(inp.bpm, 120.0) if _finite(inp.bpm, 0.0) > 0.0 else 120.0
        beat_s = 60.0 / bpm
        hz = min(max(0.0, _finite(inp.flash_hz, STAGE_STRICT_HZ)), live_dimmer.MAX_CYCLES_PER_S)
        allowed, window = flash_allowance(hz)

        if inp.beats is not None and math.isfinite(inp.beats):
            self._plan_drop(inp, beat_s, allowed, window)
            self._fire_pending(inp, beat_s, allowed, window)
        else:
            # No beat clock: nothing is placed, and a drain gives the light back.
            if self.plan is not None:
                self._cancel_plan()
            self._pending = []
        self._last_section = inp.section

        # Hits: HTP of every live envelope.
        alive: List[_Envelope] = []
        for env in self._envelopes:
            since = now - env.t
            if since >= env.decay_s:
                continue
            alive.append(env)
            level = bump_level(since, env.decay_s, 0.0, env.peak)
            for fid in env.fixtures:
                if level > frame.levels.get(fid, 0.0):
                    frame.levels[fid] = level
        self._envelopes = alive

        # Drain and blackout before an anticipated drop.
        plan = self.plan
        if plan is not None and plan.phase in ("drain", "black") and inp.beats is not None:
            r = plan.target_beat - float(inp.beats)
            if plan.phase == "black" or r <= BLACK_BEATS:
                scale = 0.0
            else:
                span = max(1e-6, (plan.drain_from or r) - BLACK_BEATS)
                scale = _clamp01((r - BLACK_BEATS) / span)
            # held(t) = min(held(t-1), out(t-1) / scale(t-1)): the output of the
            # frame before was min(below, held x scale), so held x scale now is
            # never above it. No fixture rises anywhere in the drain.
            prev = plan.last_scale
            for fid in plan.fixtures:
                last = self.ledger.last(fid)
                held = plan.held.get(fid, last)
                if prev > 1e-9:
                    held = min(held, last / prev)
                plan.held[fid] = held
                frame.ceilings[fid] = 0.0 if scale <= 0.0 else held * scale
                frame.levels.pop(fid, None)
            plan.last_scale = scale
        self._apply_release(frame, now)
        return frame

    def release_frame(self, now: float) -> HitFrame:
        """Not playing: no hits, only the glide back of a drain or blackout that was let go."""
        frame = HitFrame()
        self._apply_release(frame, float(now))
        return frame

    def _apply_release(self, frame: HitFrame, now: float) -> None:
        if not self._release:
            self._release_t = now
            return
        dt = 0.0 if self._release_t is None else max(0.0, min(0.25, now - self._release_t))
        self._release_t = now
        done = []
        for fid in list(self._release):
            if fid in frame.ceilings:
                continue
            # A ramp of its own from where the fixture was let go, not the
            # output plus a step: that would follow a chase underneath forever
            # and slow every one of its rises.
            ceiling = self._release[fid] + RELEASE_PER_S * dt
            if ceiling >= 1.0:
                done.append(fid)
                continue
            self._release[fid] = ceiling
            frame.ceilings[fid] = ceiling
        for fid in done:
            self._release.pop(fid, None)

    def _release_fixtures(self, fixtures: Sequence[Hashable]) -> None:
        for fid in fixtures:
            self._release[fid] = self.ledger.last(fid)

    def _cancel_plan(self) -> None:
        plan = self.plan
        if plan is not None and plan.phase in ("drain", "black"):
            self._release_fixtures(plan.fixtures)
            self.cancelled_drops += 1
        self.plan = None

    def _candidate(self, inp: HitInput) -> Optional[Tuple[float, str, float]]:
        gate = drop_gate(self.settings.sensitivity)
        if inp.predicted and _finite(inp.predicted_confidence, 0.0) >= gate:
            bpm = _finite(inp.bpm, 120.0) if _finite(inp.bpm, 0.0) > 0.0 else 120.0
            ahead = _finite(inp.predicted_seconds, 0.0) * bpm / 60.0
            bar = round((float(inp.beats) + ahead - inp.bar_offset) / 4.0)
            return bar * 4.0 + inp.bar_offset, "predicted", float(inp.predicted_confidence)
        bars_now = (float(inp.beats) - inp.bar_offset) / 4.0
        target = self.build.target_bar(bars_now)
        if target is not None and self.build.confidence >= gate:
            return target * 4.0 + inp.bar_offset, "build", self.build.confidence
        return None

    def _plan_drop(self, inp: HitInput, beat_s: float, allowed: int, window: float) -> None:
        beats = float(inp.beats)
        section = inp.section
        recent_drop = self._last_drop_beat is not None and beats - self._last_drop_beat < DROP_REPEAT_BEATS
        rig = tuple(inp.rig)

        if section in CALM_SECTIONS and self.plan is not None and self.plan.source != "reactive":
            self._cancel_plan()
        if self.plan is not None and self.plan.source == "reactive" and section != "drop":
            self.plan = None  # the detector took its drop back before the downbeat

        # The detector names the drop at the planned downbeat: it agrees. Keep the
        # plan (the build watch forgets the build on a drop, so the candidate is
        # about to vanish) and let it fire on its downbeat. The detector lags the
        # music, so a drop it names more than half a beat BEFORE the target came
        # early: that plan is wrong, its blackout is let go, and the drop is hit
        # reactively instead.
        held = self.plan
        if section == "drop" and held is not None and held.source != "reactive" \
                and -LATE_FIRE_BEATS <= held.target_beat - beats <= DETECTOR_CONFIRM_BEATS:
            held.confirmed = True
            held.source_hold = True
        # A drop the detector names without warning (or ahead of a mispointed
        # projection): the next downbeat.
        elif section == "drop" and self._last_section != "drop" and not recent_drop:
            if self.plan is not None:
                self._cancel_plan()
            into_bar = (beats - inp.bar_offset) % 4.0
            target = beats - into_bar if into_bar <= REACTIVE_GRACE_BEATS else beats - into_bar + 4.0
            self.plan = DropPlan(target_beat=target, source="reactive", confidence=1.0, phase="watching",
                                 fixtures=rig, confirmed=True)

        plan = self.plan
        if plan is not None and plan.source_hold:
            pass  # confirmed by the detector: its target stands
        elif plan is None or plan.source != "reactive":
            candidate = None if recent_drop else self._candidate(inp)
            if candidate is None:
                if plan is not None:
                    self._cancel_plan()
                plan = None
            else:
                target, source, confidence = candidate
                if plan is None:
                    if target - beats > -LATE_FIRE_BEATS:
                        plan = DropPlan(target_beat=target, source=source, confidence=confidence, fixtures=rig)
                elif abs(target - plan.target_beat) <= 1.0 + 1e-6 or plan.phase == "watching":
                    # The bar line was voted a beat elsewhere: follow it.
                    plan.target_beat, plan.source, plan.confidence = target, source, confidence
                else:
                    self._cancel_plan()
                    plan = None
                self.plan = plan
        if plan is None:
            return

        r = plan.target_beat - beats
        if allowed <= 0:
            # No flash budget at all: no drain, no blackout, no hit.
            if plan.phase in ("drain", "black"):
                self._cancel_plan()
            else:
                self.plan = None
            return
        if plan.source != "reactive" and not inp.blackout_allowed and plan.phase in ("drain", "black"):
            self._cancel_plan()  # stage mode came on mid-drain: let it glide back
            return
        if plan.source != "reactive" and inp.blackout_allowed:
            drain_beats = min(DRAIN_MAX_BEATS, max(BLACK_BEATS,
                                                   float(math.ceil((window + DRAIN_MARGIN_S) / beat_s - 1e-9))))
            if plan.phase == "watching" and BLACK_BEATS < r <= drain_beats:
                plan.phase = "drain"
                plan.drain_from = r
                plan.fixtures = rig
                plan.held = {}
                plan.last_scale = 1.0
            if plan.phase in ("watching", "drain") and 0.0 < r <= BLACK_BEATS:
                targets = {fid: 1.0 for fid in rig}
                if plan.phase == "watching":
                    plan.drain_from = r
                plan.phase = "black"
                plan.fixtures = rig
                if not self._drop_budget_ok(inp.now + r * beat_s, targets, allowed, window):
                    self.skipped_for_flash_limit += 1
                    self._cancel_plan()
                    return
        if section == "drop" and r <= CONFIRM_EARLY_BEATS:
            plan.confirmed = True  # the detector agrees
        if r <= 0.0:
            if plan.confirmed:
                self._fire_drop(inp, plan, beat_s, allowed, window)
            elif r < -LATE_FIRE_BEATS:
                # Never confirmed: no hit. The blackout only ever took light away.
                self._cancel_plan()

    def _drop_budget_ok(self, t_hit: float, targets: Mapping[Hashable, float], allowed: int, window: float) -> bool:
        """With nothing rising until `t_hit`, will the drop's flash be inside the budget then?"""
        ledger = self.ledger
        for fid in targets:
            lane = ledger.lanes.get(fid)
            if lane is not None and lane.recent(t_hit, window) >= allowed:
                return False
        return ledger.rig.recent(t_hit, window) < allowed

    def _fire_drop(self, inp: HitInput, plan: DropPlan, beat_s: float, allowed: int, window: float) -> None:
        rig = tuple(inp.rig)
        targets = {fid: 1.0 for fid in rig}
        granted = self.ledger.grant(inp.now, targets, allowed, window, reserve=0, all_or_nothing=True)
        self.plan = None
        if not granted:
            self.skipped_for_flash_limit += 1
            if plan.phase in ("drain", "black"):
                self._release_fixtures(plan.fixtures)
            return
        for fid in rig:
            self._release.pop(fid, None)
        late_ms = (float(inp.beats) - plan.target_beat) * beat_s * 1000.0
        self._envelopes = [e for e in self._envelopes if e.kind != ACCENT]
        self._envelopes.append(_Envelope(DROP, inp.now, DROP_DECAY_BEATS * beat_s, rig))
        self._last_drop_beat = plan.target_beat
        self._record(DROP, inp, rig, plan.source, late_ms, beat=plan.target_beat)
        self.build.forget_build()
        self._pending = []

    def _fire_pending(self, inp: HitInput, beat_s: float, allowed: int, window: float) -> None:
        if not self._pending:
            return
        pending, self._pending = self._pending, []
        beats = float(inp.beats)
        quiet = (self.plan is not None and self.plan.phase in ("drain", "black")) or (
            self._last_drop_beat is not None and 0.0 <= beats - self._last_drop_beat < AFTER_DROP_QUIET_BEATS)
        section = inp.section
        for kind, _t in pending:
            # Calm material is not hit. Nor is an impact inside a build or while a
            # drop is projected: that moment belongs to the drop path, which only
            # hits once the audio confirms it (a build that impacts and then breaks
            # down must not be bumped).
            if quiet or section in CALM_SECTIONS or (kind == IMPACT and (
                    section == "buildup" or self.plan is not None)):
                self.debounced += 1
                continue
            if kind == IMPACT:
                self._fire_impact(inp, beat_s, allowed, window)
            else:
                self._fire_accent(inp, beat_s, allowed, window)

    def _fire_impact(self, inp: HitInput, beat_s: float, allowed: int, window: float) -> None:
        beats = float(inp.beats)
        last = max((b for b in (self._last_impact_beat, self._last_drop_beat) if b is not None), default=None)
        if last is not None and beats - last < IMPACT_MIN_BEATS:
            self.debounced += 1
            return
        bump = tuple(inp.accents)
        pops = tuple(fid for fid in inp.pops if fid not in bump)
        targets = {fid: 1.0 for fid in (*bump, *pops)}
        if not targets:
            return
        granted = set(self.ledger.grant(inp.now, targets, allowed, window, reserve=1, all_or_nothing=False))
        if not granted:
            self.skipped_for_flash_limit += 1
            return
        bump = tuple(fid for fid in bump if fid in granted)
        pops = tuple(fid for fid in pops if fid in granted)
        for fid in granted:
            self._release.pop(fid, None)
        if bump:
            self._envelopes.append(_Envelope(IMPACT, inp.now, IMPACT_DECAY_BEATS * beat_s, bump))
        if pops:
            self._envelopes.append(_Envelope(POP, inp.now, POP_DECAY_BEATS * beat_s, pops))
            self._record(POP, inp, pops, "impact", None)
        self._last_impact_beat = beats
        if bump:
            self._record(IMPACT, inp, bump, "onset", None)

    def accent_slots(self, accents: Sequence[Hashable]) -> List[Tuple[Hashable, ...]]:
        """The accent fixtures cut into at most `ACCENT_SLOTS` runs, in selection order."""
        ids = list(accents)
        if not ids:
            return []
        size = max(1, math.ceil(len(ids) / ACCENT_SLOTS))
        return [tuple(ids[i:i + size]) for i in range(0, len(ids), size)]

    def _fire_accent(self, inp: HitInput, beat_s: float, allowed: int, window: float) -> None:
        beats = float(inp.beats)
        if self._last_accent_beat is not None and beats - self._last_accent_beat < ACCENT_MIN_BEATS - 1e-6:
            self.debounced += 1
            return
        bar = int(math.floor((beats - inp.bar_offset) / 4.0))
        if bar != self._accent_bar:
            self._accent_bar = bar
            self._accent_bar_count = 0
        if self._accent_bar_count >= accents_per_bar(self.settings.sensitivity):
            self.debounced += 1
            return
        slots = self.accent_slots(inp.accents)
        if not slots:
            return
        key = tuple(inp.accents)
        if key != self._accent_key:
            self._accent_key = key
            self._accent_slot = 0
        slot = slots[self._accent_slot % len(slots)]
        granted = self.ledger.grant(inp.now, {fid: 1.0 for fid in slot}, allowed, window,
                                    reserve=1, all_or_nothing=True)
        if not granted:
            self.skipped_for_flash_limit += 1
            return
        for fid in slot:
            self._release.pop(fid, None)
        self._accent_slot = (self._accent_slot + 1) % len(slots)
        self._accent_bar_count += 1
        self._last_accent_beat = beats
        self._envelopes.append(_Envelope(ACCENT, inp.now, ACCENT_DECAY_BEATS * beat_s, slot))
        self._record(ACCENT, inp, slot, "onset", None)

    def _record(self, kind: str, inp: HitInput, fixtures: Sequence[Hashable], source: str,
                late_ms: Optional[float], beat: Optional[float] = None) -> None:
        record = HitRecord(kind=kind, t=float(inp.now),
                           beat=float(inp.beats) if beat is None and inp.beats is not None else beat,
                           fixtures=tuple(fixtures), source=source, late_ms=late_ms)
        self.last_hit = record
        if kind == DROP:
            self.last_drop = record
        self.history.append(record)
        self.counts[kind] = self.counts.get(kind, 0) + 1

    # --- status -------------------------------------------------------------

    def status(self, now: Optional[float] = None) -> Dict:
        inp = self.last_input
        now = float(now) if now is not None else (inp.now if inp is not None else 0.0)

        def bar_beat(beat: Optional[float]) -> Optional[Dict]:
            if beat is None or inp is None:
                return None
            rel = beat - inp.bar_offset
            return {"bar": int(math.floor(rel / 4.0)), "beat": int(math.floor(rel % 4.0 + 1e-6)) + 1}

        def record(r: HitRecord) -> Dict:
            return {
                "type": r.kind, "time": round(r.t, 3), "ago_s": round(max(0.0, now - r.t), 3),
                "beat": round(r.beat, 3) if r.beat is not None else None, "at": bar_beat(r.beat),
                "fixtures": [str(f) for f in r.fixtures], "fixture_count": len(r.fixtures),
                "source": r.source, "late_ms": round(r.late_ms, 1) if r.late_ms is not None else None,
            }

        plan = self.plan
        next_drop = None
        if plan is not None and inp is not None and inp.beats is not None:
            in_beats = plan.target_beat - float(inp.beats)
            bpm = _finite(inp.bpm, 120.0) or 120.0
            next_drop = {
                "source": plan.source, "phase": plan.phase, "confidence": round(plan.confidence, 3),
                "beat": round(plan.target_beat, 3), "at": bar_beat(plan.target_beat),
                "in_beats": round(in_beats, 3), "in_s": round(in_beats * 60.0 / bpm, 3),
            }
        accents = list(inp.accents) if inp is not None else []
        return {
            "enabled": bool(self.settings.enabled),
            "sensitivity": round(self.settings.sensitivity, 3),
            "engaged": bool(self.engaged and self.settings.enabled),
            "last_hit": record(self.last_hit) if self.last_hit is not None else None,
            "last_drop": record(self.last_drop) if self.last_drop is not None else None,
            "next_drop": next_drop,
            "build": {
                "watching": self.build.anchor is not None,
                "anchor_bar": self.build.anchor,
                "confidence": round(self.build.confidence, 3),
                "rise": round(self.build.rise, 3), "riser": round(self.build.riser, 3),
                "roll": round(self.build.roll, 3),
            },
            "counts": dict(self.counts),
            "debounced": self.debounced,
            "skipped_for_flash_limit": self.skipped_for_flash_limit,
            "cancelled_drops": self.cancelled_drops,
            "history": [record(r) for r in list(self.history)[-8:]],
            "rig_count": len(inp.rig) if inp is not None else 0,
            "accent_order": [str(f) for f in accents],
            "accent_slots": [[str(f) for f in slot] for slot in self.accent_slots(accents)],
            "accent_fixtures_set": self.settings.accent_fixtures is not None,
            "pop_fixtures": [str(f) for f in inp.pops] if inp is not None else [],
            "thresholds": {
                "onset_z": round(onset_threshold(self.settings.sensitivity), 3),
                "drop_confidence": round(drop_gate(self.settings.sensitivity), 3),
                "accents_per_bar": accents_per_bar(self.settings.sensitivity),
                "accent_min_beats": ACCENT_MIN_BEATS,
                "impact_min_beats": IMPACT_MIN_BEATS,
            },
            "types": list(HIT_TYPES),
            "strobe": "never: a hit is one flash on the dimmer, inside the flash limit",
        }
