"""
Group dimmer effects (D1: beat bump, D2: odd/even and alternating)
==================================================================

An operator picks a group (or selects fixtures in an order) and runs a dimmer
effect on it. The effect owns those fixtures' intensity outright while it
runs: whatever the look or the music renderer gave them that frame is
replaced, just before the frame goes to the output stage. Fixtures outside
the group are left to the running look.

D1, the **beat bump**: the group snaps to full on each beat and decays to
black over `decay_ms`, or on beat 1 of each bar only (`downbeat_only`).

D2, **odd/even** (`effect="odd_even"`): the group's ordered list is split in
two sides, A and B, which take turns: A hits on beats 1 and 3, B on beats 2
and 4, each hit the same snap-and-decay as the bump. When one side hits, the
other is set to exactly 0 at that moment. `split` picks the two sides:

* ``odd_even``       by position in the ordered list: 1st, 3rd, 5th... are A
                     (odd), 2nd, 4th... are B. Never by fixture id or address.
* ``left_right``     the first half of the ordered list is A, the second half
                     B (an odd middle fixture goes with A). With order mode
                     ``left_to_right`` the split is by x position instead:
                     left of the rig's centre is A, right is B.
* ``inside_outside`` the fixtures nearest the middle of the ordered list are A
                     (inside), the outer ones B. Fewer than three fixtures
                     have no inside, so they split odd/even.

Which side hits is decided per hit slot, `((beat - bar offset) // stride) % 2`,
not per beat number, so when the flash limit doubles the stride the sides
still alternate (A on beat 1, B on beat 3) instead of B never firing. Every
hit of either side is one flash to the output stage, which counts per rig, so
the stride and the runtime guard are the bump's own.

D3, **chase** (`effect="chase"`): intensity steps through the ordered list
on the beat, forward, reverse, bounce, centre-out or seeded random, at 1/4 to
4 beats per step, with MA-style width, fade, blocks, wings and phase, `level`
and `floor` as its high and low. The pattern is `dimmer_chase`; here it gets
its own `ChaseClock` from the same beat source, and none of the hit path below.

D4, **wave** (`effect="wave"`): a sine, saw (triangle), rising ramp, square or
pulse on intensity, one cycle per 1/4 to 8 beats, rolled across the ordered list
by an MA2-style phase spread (default 360: once across the selection) with
groups, blocks, wings and forward, reverse or bounce. The pattern is
`dimmer_wave`; its cycle count is a `ChaseClock` with one step per cycle, so the
phase follows the beat clock and a BPM change never jumps it.

Two hard rules
--------------
**Full black.** Between hits the group is at exactly 0.0, not "nearly dark".
The decay is a squared linear ramp, `(1 - t / decay)^2`, which arrives at zero
at `decay_ms` and stays there; an exponential never does. The floor is 0 unless
the operator sets one. Zero renders to DMX byte 0 (or the profile's own closed
byte), and the previs draws no beam and no lens glow for it.

**Selection order.** The group's fixtures are kept in the order they were
selected, or the group's stored order, through `selection_order`. D1 lights
them all together, so order only shows in the status the UI lists; the chases
and waves that follow (D2-D5) walk this same list.

The flash limit
---------------
A bump is a flash in the output stage's sense (a rise of 0.18 of full or more
inside 100 ms), and the stage allows `floor(hz)` of those per slot, and per
rig, in any 1.1 s. A bump over budget would not be dropped there, it would be
slowed into a fade, which reads as a mistake. So the bump never asks for
more: it fires on every `stride`-th beat, where the stride is the smallest of
1, 2, 4, 8... beats (4, 8, 16... for downbeats) whose spacing fits the budget
at the current tempo with headroom. That is `live_dimmer.fit_to_tempo`'s
answer for a chase: slow by doubling, stay on the grid. The limit used is the
stricter of the stage's own and `live_dimmer.MAX_CYCLES_PER_S`. A runtime
guard counts the hits actually fired as the stage counts flashes, so a tempo
that jumps mid-bar cannot push it over either.

At the default limits that is every beat up to about 98 BPM and every second
beat above it; downbeat-only fits every bar up to about 196 BPM.

Beat source
-----------
The engine's beat clock, which follows the detected beat and BPM, with its
bar line on the voted downbeat. When no audio is arriving and the operator has
tapped a tempo, the tap clock here takes over (`TapClock`); the first tap of a
run is beat 1. `beat_source` can force either.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field, asdict
from typing import Deque, Dict, Hashable, Iterable, List, Optional, Sequence, Tuple

from . import live_dimmer
from .dimmer_chase import (
    BLOCKS_MAX, DIRECTIONS, PHASE_MAX_DEG, RESET_BEATS, RESETS, SPEEDS, WIDTH_MAX, WINGS_MAX,
    ChaseClock, ChasePattern, next_downbeat, normalise_direction, normalise_reset, normalise_speed,
)
from .dimmer_wave import (
    DUTY_DEFAULT, DUTY_MAX, DUTY_MIN, GROUPS_MAX, SHAPES, SPREAD_DEFAULT_DEG, SPREAD_MAX_DEG,
    WAVE_DIRECTIONS, WAVE_SPEEDS, WavePattern, normalise_cycle, normalise_shape, peak_phase,
)
from .dimmer_curve_fit import ALL_LINEAR, curve_labels, fixture_curves
from .movement_link import (
    LAPS as LINK_LAPS, MULTIPLIER_MAX as LINK_MULTIPLIER_MAX, LinkPlan, LinkRun, MovementWave,
    lap_cycles, normalise_laps, plan_for, shortest_step, step_bounds,
)
from .selection_order import _position_of as position_of, normalise_mode, ordered_ids

EFFECTS = ("beat_bump", "odd_even", "chase", "wave")
# A shorter chase step is taken back only once it fits this much faster tempo,
# so a BPM that hovers on the line does not flip the step length every beat.
CHASE_SPEEDUP_MARGIN = 1.03
SPLITS = ("odd_even", "left_right", "inside_outside")
_EFFECT_ALIASES = {"alternate": "odd_even", "alternating": "odd_even", "odd-even": "odd_even", "bump": "beat_bump",
                   "waveform": "wave", "phaser": "wave"}
_SPLIT_ALIASES = {"odd-even": "odd_even", "left-right": "left_right", "inside-outside": "inside_outside",
                  "in_out": "inside_outside", "inside_out": "inside_outside", "inside-out": "inside_outside"}
SIDE_A, SIDE_B = 0, 1
# Two fixtures this close in x are "at the same place" for the left/right split.
_X_EPS = 1e-4
BEAT_SOURCES = ("auto", "audio", "tap")

DECAY_MS_DEFAULT = 180.0
DECAY_MS_MIN = 30.0
DECAY_MS_MAX = 2000.0

# Mirrors of the output stage's flash limiter (services/dmx/output_stage.py).
# Kept as numbers here so this module stays importable without numpy.
STAGE_FLASH_WINDOW_S = 0.100
STAGE_STRICT_HZ = 2.0
STAGE_STROBE_OFF_MAX_HZ = 3.0
# Spacing is chosen for a tempo this much faster than the one measured, so a
# small upward drift does not bring the runtime guard into play every bar.
TEMPO_HEADROOM = 0.95
# A chase or wave runs no faster than this times the tempo, so the spacing the
# fit chose holds whatever the beat clock does. The clock jumps its phase by up
# to half a beat when it first locks and slews corrections at up to 1.5 times
# the tempo; followed directly, either squeezes a fitted cycle past the stage's
# flash limit. Under 1 / TEMPO_HEADROOM, the speed the fit allows for.
FOLLOW_MAX_RATE = 1.04
# A jump this many beats past the tempo is a discontinuity, not a correction:
# followed as it is, as before.
_FOLLOW_MAX_LAG = 1.0
_EPS_LINK = 1e-9

# A tap run ends after this long without a tap; the next tap starts a new one.
TAP_RESET_S = 2.0
TAP_KEEP = 8
TAP_MIN_PERIOD_S = 60.0 / 240.0
TAP_MAX_PERIOD_S = 60.0 / 40.0


def _finite(value, fallback: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    return number if math.isfinite(number) else fallback


def bump_level(since_hit_s: Optional[float], decay_s: float, floor: float = 0.0, peak: float = 1.0) -> float:
    """One bump's level `since_hit_s` after the hit. Exactly `floor` from `decay_s` on."""
    floor = min(1.0, max(0.0, floor))
    peak = min(1.0, max(floor, peak))
    if since_hit_s is None or since_hit_s < 0.0 or decay_s <= 0.0 or since_hit_s >= decay_s:
        return floor
    u = 1.0 - since_hit_s / decay_s
    return floor + (peak - floor) * u * u


def split_sides(order: Sequence[Hashable], split: str, order_mode: str = "selection",
                positions=None) -> Dict[Hashable, int]:
    """Each fixture of `order` (effect order) to SIDE_A or SIDE_B for the alternating effect.

    Positions in `order` decide, never ids. Only `left_right` with the
    `left_to_right` order mode reads x positions.
    """
    ids = list(order)
    n = len(ids)
    if split == "left_right":
        first = (n + 1) // 2  # an odd middle goes with A
        sides = {fid: SIDE_A if i < first else SIDE_B for i, fid in enumerate(ids)}
        if order_mode == "left_to_right" and positions and n >= 2:
            xs = {fid: position_of(positions[fid])[0] if fid in positions else 0.0 for fid in ids}
            centre = (min(xs.values()) + max(xs.values())) / 2.0
            for fid in ids:
                if xs[fid] < centre - _X_EPS:
                    sides[fid] = SIDE_A
                elif xs[fid] > centre + _X_EPS:
                    sides[fid] = SIDE_B
        return sides
    if split == "inside_outside" and n >= 3:
        middle = (n - 1) / 2.0
        return {fid: SIDE_A if abs(i - middle) < n / 4.0 else SIDE_B for i, fid in enumerate(ids)}
    # odd_even: the 1st, 3rd... (index 0, 2...) are odd, side A.
    return {fid: SIDE_A if i % 2 == 0 else SIDE_B for i, fid in enumerate(ids)}


def stage_flash_hz(strobe_allowed: bool, hz_cap) -> float:
    """The flash rate the output stage will allow, read the way the stage reads it."""
    cap = _finite(hz_cap, STAGE_STRICT_HZ) if hz_cap is not None else STAGE_STRICT_HZ
    cap = max(0.0, cap)
    if not strobe_allowed:
        cap = min(cap, STAGE_STROBE_OFF_MAX_HZ)
    return cap


def flash_allowance(hz: float) -> Tuple[int, float]:
    """(flashes, in this many seconds), as the output stage's `_allowance`."""
    if hz <= 0.0:
        return 0, 1.0
    if hz < 1.0:
        return 1, 1.0 / hz + STAGE_FLASH_WINDOW_S
    return int(math.floor(hz + 1e-9)), 1.0 + STAGE_FLASH_WINDOW_S


def fit_stride(bpm: float, downbeat_only: bool, flash_hz: float) -> Optional[int]:
    """Beats between hits so every hit fits the flash budget. None if none can.

    Regular hits `s` seconds apart put at most `ceil(W / s)` into any window of
    `W` seconds, so `n` allowed per window needs `s >= W / n`.
    """
    hz = min(max(0.0, float(flash_hz)), live_dimmer.MAX_CYCLES_PER_S)
    allowed, window = flash_allowance(hz)
    if allowed <= 0:
        return None
    beat_s = 60.0 / max(1.0, _finite(bpm, 120.0))
    need = window / allowed
    stride = 4 if downbeat_only else 1
    while stride <= 64:
        if stride * beat_s * TEMPO_HEADROOM >= need:
            return stride
        stride *= 2
    return None


class _CurveNote:
    """D9b: whether the curves, not the plain flash limit, set a fit. Worked out when read.

    `linear` works the same fit out, by the same rule, as though every fixture
    were linear (`ALL_LINEAR`), so a fade the rule slows on any curve is not
    blamed on the curve. That second fit only words the card's note, so it
    waits for the status to be read instead of slowing the frame that refits.
    """

    __slots__ = ("cmap", "wanted", "linear", "_labels")

    def __init__(self, cmap, wanted: Optional[int], linear) -> None:
        self.cmap, self.wanted, self.linear = cmap, wanted, linear
        self._labels: Optional[List[str]] = None if cmap is not None else []

    def labels(self) -> List[str]:
        if self._labels is None:
            plain = self.linear()
            forced = plain is not None and (self.wanted is None or self.wanted > plain)
            self._labels = curve_labels(self.cmap) if forced else []
            self.linear = None
        return list(self._labels)


_NO_NOTE = _CurveNote(None, None, None)


def _forced_by_curve(cmap, wanted: Optional[int], linear) -> "_CurveNote":
    return _NO_NOTE if cmap is None else _CurveNote(cmap, wanted, linear)


class TapClock:
    """A minimal tap-tempo beat source: BPM from the taps, beat 1 on the first tap."""

    def __init__(self) -> None:
        self._taps: Deque[float] = deque(maxlen=TAP_KEEP)
        self._index = -1          # beats since the first tap of this run, at the last tap
        self._period: Optional[float] = None

    def clear(self) -> None:
        self._taps.clear()
        self._index = -1
        self._period = None

    def tap(self, now: float) -> Optional[float]:
        """Record a tap at `now` (engine seconds). Returns the BPM, once there is one."""
        now = float(now)
        if self._taps and not (0.0 < now - self._taps[-1] <= TAP_RESET_S):
            self.clear()
        self._taps.append(now)
        self._index += 1
        if len(self._taps) >= 2:
            gaps = sorted(b - a for a, b in zip(list(self._taps)[:-1], list(self._taps)[1:]))
            mid = len(gaps) // 2
            median = gaps[mid] if len(gaps) % 2 else (gaps[mid - 1] + gaps[mid]) / 2.0
            self._period = min(TAP_MAX_PERIOD_S, max(TAP_MIN_PERIOD_S, median))
        return self.bpm

    @property
    def bpm(self) -> Optional[float]:
        return 60.0 / self._period if self._period else None

    def beats(self, now: float) -> Optional[float]:
        """Beats since the first tap of the run, or None before there is a tempo."""
        if not self._period or not self._taps:
            return None
        return self._index + (float(now) - self._taps[-1]) / self._period


@dataclass
class BumpSettings:
    effect: str = "beat_bump"
    decay_ms: float = DECAY_MS_DEFAULT
    downbeat_only: bool = False
    order_mode: str = "selection"
    seed: int = 0
    floor: float = 0.0
    level: float = 1.0
    beat_source: str = "auto"
    split: str = "odd_even"   # odd_even effect only: how the two sides are chosen
    # chase only (D3). `level` and `floor` are the chase's high and low.
    direction: str = "forward"
    speed_beats: float = 1.0  # beats per step: 1/4, 1/2, 1, 2 or 4
    width: int = 1            # steps a slot stays lit: how many are on at once
    fade: float = 0.0         # fraction of a step a change takes; 0 snaps
    blocks: int = 1           # adjacent fixtures that act as one slot
    wings: int = 1            # mirrored parts that run together
    phase_deg: float = 0.0    # each slot this much of a step behind the one before
    # wave only (D4). `level` and `floor` are its high and low; `direction`
    # (forward, reverse or bounce), `blocks` and `wings` are shared with the chase.
    shape: str = "sine"
    cycle_beats: float = 1.0  # beats per cycle: 1/4, 1/2, 1, 2, 4 or 8
    spread_deg: float = SPREAD_DEFAULT_DEG  # phase across the selection; 360 rolls the wave once
    duty: float = DUTY_DEFAULT  # pulse only: the lit part of the cycle
    groups: int = 0           # repeat the spread every this many slots; 0 is off
    # D6 phase reset, chase and wave: none, bar or phrase (4 bars). None takes
    # the default: phrase for a chase or wave, none for the bump and odd/even,
    # whose hits are already counted from beat 1 of the bar.
    reset: Optional[str] = None
    # D10, chase and wave: take the order, phase and speed from the running
    # pan/tilt wave on these fixtures (movement_link). `link_laps`: laps of the
    # effect per movement cycle (1, 2, 4 or 8).
    link: bool = False
    link_laps: int = 1

    def cleaned(self) -> "BumpSettings":
        effect = str(self.effect or "beat_bump").strip().lower()
        effect = _EFFECT_ALIASES.get(effect, effect)
        if effect not in EFFECTS:
            raise ValueError(f"unknown dimmer effect {self.effect!r}; expected one of {', '.join(EFFECTS)}")
        source = str(self.beat_source or "auto").lower()
        if source not in BEAT_SOURCES:
            raise ValueError(f"unknown beat source {self.beat_source!r}; expected one of {', '.join(BEAT_SOURCES)}")
        split = str(self.split or "odd_even").strip().lower()
        split = _SPLIT_ALIASES.get(split, split)
        if split not in SPLITS:
            raise ValueError(f"unknown split {self.split!r}; expected one of {', '.join(SPLITS)}")
        floor = min(1.0, max(0.0, _finite(self.floor, 0.0)))
        direction = normalise_direction(self.direction)
        if effect == "wave" and direction not in WAVE_DIRECTIONS:
            raise ValueError(f"wave direction {self.direction!r} is not one of {', '.join(WAVE_DIRECTIONS)}")
        link = bool(self.link)
        if link and effect not in ("chase", "wave"):
            raise ValueError("only a chase or a wave can be linked to the movement")
        return BumpSettings(
            effect=effect,
            decay_ms=min(DECAY_MS_MAX, max(DECAY_MS_MIN, _finite(self.decay_ms, DECAY_MS_DEFAULT))),
            downbeat_only=bool(self.downbeat_only),
            order_mode=normalise_mode(self.order_mode),
            seed=int(_finite(self.seed, 0.0)),
            floor=floor,
            level=min(1.0, max(floor, _finite(self.level, 1.0))),
            beat_source=source,
            split=split,
            direction=direction,
            speed_beats=normalise_speed(self.speed_beats),
            width=int(min(WIDTH_MAX, max(1, _finite(self.width, 1.0)))),
            fade=min(1.0, max(0.0, _finite(self.fade, 0.0))),
            blocks=int(min(BLOCKS_MAX, max(1, _finite(self.blocks, 1.0)))),
            wings=int(min(WINGS_MAX, max(1, _finite(self.wings, 1.0)))),
            phase_deg=min(PHASE_MAX_DEG, max(0.0, _finite(self.phase_deg, 0.0))),
            shape=normalise_shape(self.shape),
            cycle_beats=normalise_cycle(self.cycle_beats),
            spread_deg=min(SPREAD_MAX_DEG, max(0.0, _finite(self.spread_deg, SPREAD_DEFAULT_DEG))),
            duty=min(DUTY_MAX, max(DUTY_MIN, _finite(self.duty, DUTY_DEFAULT))),
            groups=int(min(GROUPS_MAX, max(0, _finite(self.groups, 0.0)))),
            # A linked run's phase is the movement's: it never resets on a line of its own.
            reset="none" if link else normalise_reset(self.reset, "phrase" if effect in ("chase", "wave") else "none"),
            link=link,
            link_laps=normalise_laps(self.link_laps) if link else 1,
        )

    def chase_pattern(self, order: Sequence[Hashable]) -> ChasePattern:
        return ChasePattern(list(order), direction=self.direction, width=self.width, fade=self.fade,
                            blocks=self.blocks, wings=self.wings, phase_deg=self.phase_deg, seed=self.seed)

    def wave_pattern(self, order: Sequence[Hashable]) -> WavePattern:
        return WavePattern(list(order), shape=self.shape, duty=self.duty, spread_deg=self.spread_deg,
                           groups=self.groups, blocks=self.blocks, wings=self.wings, direction=self.direction)


@dataclass
class BeatInput:
    """What the engine knows about the beat on this frame."""

    audio_beats: Optional[float] = None   # the beat clock, when audio is arriving
    bar_offset: int = 0                    # beat index that is beat 1, mod 4
    bpm: float = 120.0
    flash_hz: float = STAGE_STRICT_HZ      # what the output stage will allow
    rig_size: int = 0                      # fixtures in the rig, for the rig-wide flash limit
    # D10: the heads' pan/tilt wave, the last one the renderer ran, and whether
    # it is moving them on this frame (False: stopped, or heads waiting in black).
    movement: Optional[MovementWave] = None
    movement_live: bool = False
    # D9b: fixture id to its profile's dimmer curve, for fixtures on a
    # non-linear one (missing means linear). The flash fits judge those
    # fixtures on the light the output stage really sends after the curve.
    curves: Dict[Hashable, str] = field(default_factory=dict)


class BeatFollower:
    """The beat position a chase or wave runs on: the clock's, never faster than the tempo allows.

    The beat clock pulls its phase into line with the music by jumping (on
    first lock) or running fast for a moment. A fitted chase or wave following
    that would compress a cycle; this one runs at most FOLLOW_MAX_RATE times
    the tempo and catches up within that, so it never jumps and is back on the
    clock's grid a few beats later. Going backwards is passed through (the
    chase clock holds rather than run back). The first frame, a gap, a source
    switch or a jump of more than a beat pass the clock's
    position through unchanged, so starts and re-anchors are the clock's own.
    """

    __slots__ = ("lag", "last_beats", "last_now", "source")

    def __init__(self) -> None:
        self.lag = 0.0
        self.last_beats: Optional[float] = None
        self.last_now: Optional[float] = None
        self.source: Optional[str] = None

    def follow(self, beats: Optional[float], source: Optional[str], bpm: float, now: float) -> Optional[float]:
        last_beats, last_now, last_source, lag = self.last_beats, self.last_now, self.source, self.lag
        self.last_beats, self.last_now, self.source, self.lag = beats, now, source, 0.0
        if beats is None or not math.isfinite(beats) or last_beats is None or last_now is None \
                or source != last_source or not math.isfinite(bpm) or bpm <= 0.0:
            return beats
        dt = now - last_now
        if not math.isfinite(dt):
            return beats
        if dt <= 0.0:
            # No time passed: the lag carries, rather than land in one frame.
            followed = min(beats, last_beats - lag)
            if beats - followed <= _FOLLOW_MAX_LAG:
                self.lag = beats - followed
            return beats - self.lag
        allowed = dt * bpm / 60.0 * FOLLOW_MAX_RATE
        followed = min(beats, last_beats - lag + allowed)
        new_lag = beats - followed
        if new_lag > _FOLLOW_MAX_LAG:
            return beats
        self.lag = new_lag
        return followed


@dataclass
class ChaseRun:
    """A running chase: its pattern, its clock, and a configuration waiting for a step boundary."""

    pattern: ChasePattern
    clock: ChaseClock = field(default_factory=ChaseClock)
    follower: BeatFollower = field(default_factory=BeatFollower)
    multiplier: Optional[int] = None        # the flash fit's doubling of the chosen speed
    pending: Optional[ChasePattern] = None
    fit_key: Optional[Tuple] = None
    x: Optional[float] = None               # step position on the last frame
    fit_curves: Optional["_CurveNote"] = None  # D9b: did the curves force the fit (read by the status)


@dataclass
class WaveRun:
    """A running wave: its pattern, its cycle clock, and a configuration waiting for a cycle boundary."""

    pattern: WavePattern
    clock: ChaseClock = field(default_factory=lambda: ChaseClock(hold_in_place=True))
    follower: BeatFollower = field(default_factory=BeatFollower)
    multiplier: Optional[int] = None        # the flash fit's doubling of the chosen cycle
    pending: Optional[WavePattern] = None
    fit_key: Optional[Tuple] = None
    x: Optional[float] = None               # cycle position on the last frame
    fit_curves: Optional["_CurveNote"] = None  # D9b: did the curves force the fit (read by the status)


@dataclass
class GroupBump:
    group: str
    selection: List[Hashable]
    settings: BumpSettings
    order: List[Hashable] = field(default_factory=list)
    last_index: Optional[int] = None
    source: Optional[str] = None
    last_hit: Optional[float] = None
    hits: Deque[float] = field(default_factory=lambda: deque(maxlen=64))
    stride: Optional[int] = None
    hit_count: int = 0
    skipped_for_limit: int = 0
    # odd_even: which side each fixture is on, and each side's last hit.
    sides: Dict[Hashable, int] = field(default_factory=dict)
    side_hit: List[Optional[float]] = field(default_factory=lambda: [None, None])
    # chase: its own pattern and clock; never uses the hit path above.
    chase: Optional[ChaseRun] = None
    # wave: likewise its own pattern and cycle clock.
    wave: Optional[WaveRun] = None
    # A whole beat the effect starts on although it was started just after it
    # (D5 lands a change on the bar line it has just crossed). None: the next
    # downbeat (D6).
    start_beat: Optional[float] = None
    # D6: before the first hit, the downbeat it waits for and the bar offset
    # that downbeat was read with.
    awaiting_first: bool = True
    first_beat: Optional[float] = None
    first_offset: int = 0
    # D10: a chase or wave linked to the movement; it replaces `chase` / `wave`.
    link: Optional[LinkRun] = None
    link_follower: BeatFollower = field(default_factory=BeatFollower)


class GroupDimmerEffects:
    """The running group dimmer effects, one per group, and the tap clock they share."""

    def __init__(self) -> None:
        self._groups: Dict[str, GroupBump] = {}
        self.tap_clock = TapClock()

    # --- control -----------------------------------------------------------

    @property
    def active(self) -> bool:
        return bool(self._groups)

    def owned_fixtures(self) -> List[Hashable]:
        """Every fixture a running effect owns, in no particular order."""
        return [fid for bump in self._groups.values() for fid in bump.order]

    def start(self, group: str, selection: Sequence[Hashable], settings: BumpSettings,
              positions=None, start_beat: Optional[float] = None, start_full: bool = False) -> GroupBump:
        """Start (or reconfigure) the effect on a group, walking `selection` in order.

        `start_beat`, for a fresh start only: a whole beat of the beat clock
        that the effect begins on as though it had been started just before
        it. At most one beat ago, the first hit fires on it; up to a bar ago,
        the run carries on in place from it with no late hit. A chase or wave
        grid is anchored to it either way. Without it the effect begins on the
        next downbeat (D6).

        `start_full`, for a fresh chase: its first step already has every one
        of its `width` heads lit, instead of filling up one step at a time. For
        a fresh wave: every fixture starts inside its cycle, at its own phase.
        """
        if start_beat is not None:
            self._groups.pop(str(group), None)
        clean = settings.cleaned()
        name = str(group)
        order = ordered_ids(list(selection), positions, clean.order_mode, clean.seed)
        sides = split_sides(order, clean.split, clean.order_mode, positions) if clean.effect == "odd_even" else {}
        pattern = clean.chase_pattern(order) if clean.effect == "chase" and not clean.link else None
        wave = clean.wave_pattern(order) if clean.effect == "wave" and not clean.link else None
        running = self._groups.get(name)
        if running is not None and running.selection == list(selection) and (running.link is None) == (not clean.link):
            if clean.link:
                # Still linked: the movement's phase carries on; the new
                # effect, laps or levels take over from the next frame.
                running.link.laps = clean.link_laps
                running.link.fit_key = None
                running.link.patterns.clear()
                running.link.plan_key = None
                running.link.x = None
                running.settings = clean
                running.order = order
                return running
            # Reconfigure in place: the beat count carries on, no stray hit.
            if wave is not None and running.wave is not None:
                # Wave to wave: the cycle count carries on and the new shape,
                # spread and speed take over at the start of the next cycle.
                running.wave.pending = wave
                running.wave.fit_key = None
            elif wave is not None:
                running.wave = WaveRun(pattern=wave)
            else:
                running.wave = None
            if pattern is not None and running.chase is not None:
                # Chase to chase: the step count carries on and the new
                # pattern and speed take over on the next step boundary.
                running.chase.pending = pattern
                running.chase.fit_key = None
            elif pattern is not None:
                running.chase = ChaseRun(pattern=pattern)
            else:
                running.chase = None
            running.settings = clean
            running.order = order
            running.sides = sides
            return running
        bump = GroupBump(group=name, selection=list(selection), settings=clean, order=order, sides=sides,
                         chase=ChaseRun(pattern=pattern) if pattern is not None else None,
                         wave=WaveRun(pattern=wave) if wave is not None else None,
                         link=LinkRun(laps=clean.link_laps) if clean.link else None)
        if start_full and bump.chase is not None:
            bump.chase.clock.start_step = max(0, bump.chase.pattern.width - 1)
        if start_full and bump.wave is not None:
            # Every fixture already inside its cycle, instead of each waiting
            # dark for its own phase delay (a bar-long wipe in on a 4-beat sine).
            bump.wave.clock.start_step = 1
        if start_beat is not None and math.isfinite(float(start_beat)):
            bump.start_beat = float(round(float(start_beat)))
            for run in (bump.chase, bump.wave):
                if run is not None:
                    run.clock.start_beat = bump.start_beat
        self._groups[name] = bump
        return bump

    def stop(self, group: Optional[str] = None) -> List[str]:
        """Stop one group's effect, or every one. Returns the groups stopped."""
        if group is None:
            stopped = list(self._groups)
            self._groups.clear()
            return stopped
        return [str(group)] if self._groups.pop(str(group), None) is not None else []

    def clear(self) -> None:
        self._groups.clear()

    def tap(self, now: float) -> Optional[float]:
        return self.tap_clock.tap(now)

    # --- per frame ---------------------------------------------------------

    def _beat_position(self, bump: GroupBump, beat: BeatInput, now: float) -> Tuple[Optional[str], Optional[float], int]:
        source = bump.settings.beat_source
        tap_beats = self.tap_clock.beats(now)
        if source == "tap" or (source == "auto" and beat.audio_beats is None and tap_beats is not None):
            return "tap", tap_beats, 0
        if beat.audio_beats is None:
            return None, None, 0
        return "audio", float(beat.audio_beats), int(beat.bar_offset) % 4

    def _step(self, bump: GroupBump, beat: BeatInput, now: float) -> Tuple[float, float]:
        """Advance one frame. Returns (side A level, side B level); the bump lights all at A's."""
        settings = bump.settings
        source, position, offset = self._beat_position(bump, beat, now)
        if source != bump.source:
            # A new source counts from wherever it is: no hit on the switch.
            bump.source = source
            bump.last_index = None
            # A first downbeat still to come is read again on the new count.
            bump.first_beat = None
        bpm = self.tap_clock.bpm if source == "tap" else beat.bpm
        bump.stride = fit_stride(bpm or 120.0, settings.downbeat_only, beat.flash_hz)

        if position is not None and math.isfinite(position):
            index = int(math.floor(position + 1e-9))
            start = bump.start_beat
            if bump.last_index is None and start is not None and -1e-6 <= position - start < 1.0:
                # Started just after its beat (or a float's width before it):
                # that beat still gets its hit.
                bump.last_index = int(start) - 1
                bump.start_beat = None
                bump.awaiting_first = False
                index = max(index, int(start))
            elif bump.last_index is None and start is not None and 1.0 <= position - start < 4.0:
                # Started further into the bar (D5 carrying on after the
                # selection changed): no late hit, the beat grid carries on.
                bump.last_index = index
                bump.start_beat = None
                bump.awaiting_first = False
            if bump.awaiting_first and (bump.first_beat is None or (
                    offset != bump.first_offset and position < bump.first_beat - 1e-6)):
                # D6: the first hit waits for beat 1 of a bar (again, if the
                # bar line moves before it comes).
                bump.first_beat = next_downbeat(position, offset)
                bump.first_offset = offset
            if bump.last_index is None:
                # A start exactly on its downbeat hits on that frame; after a
                # source switch the new source counts from where it is.
                on_first = bump.awaiting_first and bump.first_beat is not None \
                    and abs(position - bump.first_beat) <= 1e-6
                bump.last_index = int(bump.first_beat) - 1 if on_first else index
            if index > bump.last_index:
                bump.last_index = index
                if bump.awaiting_first and bump.first_beat is not None:
                    if index < bump.first_beat - 1e-6:
                        index = None  # not yet: no hit before the first downbeat
                    else:
                        bump.awaiting_first = False
                # Beat 1 of the bar is `offset`. Every stride divides into
                # the bar or is whole bars, and a downbeat stride is always a
                # multiple of four, so one test covers both modes.
                stride = bump.stride
                if index is not None and stride is not None and (index - offset) % stride == 0:
                    allowed, window = flash_allowance(min(beat.flash_hz, live_dimmer.MAX_CYCLES_PER_S))
                    recent = sum(1 for t in bump.hits if t > now - window)
                    if recent < allowed:
                        bump.hits.append(now)
                        bump.last_hit = now
                        bump.hit_count += 1
                        # Hit slots alternate A, B, A, B from beat 1 of the bar.
                        side = ((index - offset) // stride) % 2
                        bump.side_hit[side] = now
                        bump.side_hit[1 - side] = None  # the other side is black now
                    else:
                        bump.skipped_for_limit += 1

        decay_s = settings.decay_ms / 1000.0
        if settings.effect != "odd_even":
            since = None if bump.last_hit is None else now - bump.last_hit
            level = bump_level(since, decay_s, settings.floor, settings.level)
            return level, level
        a, b = (bump_level(None if hit is None else now - hit, decay_s, settings.floor, settings.level)
                for hit in bump.side_hit)
        return a, b

    def _chase_multiplier(self, run: ChaseRun, settings: BumpSettings, bpm: float, beat: BeatInput) -> Optional[int]:
        """How many times the chosen step length the flash budget needs at this tempo."""
        hz = min(max(0.0, _finite(beat.flash_hz, STAGE_STRICT_HZ)), live_dimmer.MAX_CYCLES_PER_S)
        allowed, window = flash_allowance(hz)
        pattern = run.pending or run.pattern
        curves = beat.curves or None
        cmap = fixture_curves(pattern.ids, curves)
        key = (id(pattern), round(bpm, 1), allowed, round(window, 4), int(beat.rig_size), cmap)
        if key == run.fit_key:
            return run.multiplier
        args = (allowed, window, settings.level, settings.floor, int(beat.rig_size), TEMPO_HEADROOM)
        wanted = pattern.fit_multiplier(settings.speed_beats, bpm, *args, curves=curves)
        run.fit_curves = _forced_by_curve(
            cmap, wanted, lambda: pattern.fit_multiplier(settings.speed_beats, bpm, *args, curves=ALL_LINEAR))
        current = run.multiplier
        if wanted is not None and current is not None and wanted < current:
            # Speed back up only with some margin, or not past the margin's answer.
            margin = pattern.fit_multiplier(settings.speed_beats, bpm * CHASE_SPEEDUP_MARGIN, *args, curves=curves)
            wanted = current if margin is None else max(wanted, min(current, margin))
        run.fit_key = key
        run.multiplier = wanted
        return wanted

    def _chase_step(self, bump: GroupBump, beat: BeatInput, now: float) -> Dict[Hashable, float]:
        """Advance a chase one frame. Returns its fixtures' levels."""
        run = bump.chase
        settings = bump.settings
        source, position, offset = self._beat_position(bump, beat, now)
        bump.source = source
        bpm = (self.tap_clock.bpm if source == "tap" else beat.bpm) or 120.0
        multiplier = self._chase_multiplier(run, settings, bpm, beat)
        position = run.follower.follow(position, source, bpm, now)
        wanted = None if multiplier is None else settings.speed_beats * multiplier
        if multiplier is None:
            # No step length fits the flash budget: hold the group at low.
            position = None
        pattern = run.pattern

        def reset_ok(x_from: float, x_to: int) -> bool:
            allowed, window = flash_allowance(min(max(0.0, _finite(beat.flash_hz, STAGE_STRICT_HZ)),
                                                  live_dimmer.MAX_CYCLES_PER_S))
            return pattern.reset_fits(x_from, x_to, wanted * 60.0 / bpm, allowed, window, settings.level,
                                      settings.floor, int(beat.rig_size), TEMPO_HEADROOM,
                                      curves=beat.curves or None)

        x, crossed = run.clock.position(position, source, wanted, bar_offset=offset,
                                        reset_beats=RESET_BEATS[settings.reset], lap=pattern.period,
                                        reset_ok=reset_ok)
        if crossed and run.pending is not None:
            run.pattern, run.pending = run.pending, None
        run.x = x
        return run.pattern.levels(x, settings.level, settings.floor)

    def _wave_multiplier(self, run: WaveRun, settings: BumpSettings, bpm: float, beat: BeatInput) -> Optional[int]:
        """How many times the chosen cycle length the flash budget needs at this tempo."""
        hz = min(max(0.0, _finite(beat.flash_hz, STAGE_STRICT_HZ)), live_dimmer.MAX_CYCLES_PER_S)
        allowed, window = flash_allowance(hz)
        pattern = run.pending or run.pattern
        curves = beat.curves or None
        cmap = fixture_curves(pattern.ids, curves)
        key = (id(pattern), round(bpm, 1), allowed, round(window, 4), int(beat.rig_size), cmap)
        if key == run.fit_key:
            return run.multiplier
        args = (allowed, window, settings.level, settings.floor, int(beat.rig_size), TEMPO_HEADROOM)
        wanted = pattern.fit_multiplier(settings.cycle_beats, bpm, *args, curves=curves)
        run.fit_curves = _forced_by_curve(
            cmap, wanted, lambda: pattern.fit_multiplier(settings.cycle_beats, bpm, *args, curves=ALL_LINEAR))
        current = run.multiplier
        if wanted is not None and current is not None and wanted < current:
            # Speed back up only with some margin, as the chase does.
            margin = pattern.fit_multiplier(settings.cycle_beats, bpm * CHASE_SPEEDUP_MARGIN, *args, curves=curves)
            wanted = current if margin is None else max(wanted, min(current, margin))
        run.fit_key = key
        run.multiplier = wanted
        return wanted

    def _wave_step(self, bump: GroupBump, beat: BeatInput, now: float) -> Dict[Hashable, float]:
        """Advance a wave one frame. Returns its fixtures' levels."""
        run = bump.wave
        settings = bump.settings
        source, position, offset = self._beat_position(bump, beat, now)
        bump.source = source
        bpm = (self.tap_clock.bpm if source == "tap" else beat.bpm) or 120.0
        multiplier = self._wave_multiplier(run, settings, bpm, beat)
        position = run.follower.follow(position, source, bpm, now)
        wanted = None if multiplier is None else settings.cycle_beats * multiplier
        if multiplier is None:
            # No cycle length fits the flash budget: hold the group at low.
            position = None
        pattern = run.pattern

        def reset_ok(x_from: float, x_to: int) -> bool:
            allowed, window = flash_allowance(min(max(0.0, _finite(beat.flash_hz, STAGE_STRICT_HZ)),
                                                  live_dimmer.MAX_CYCLES_PER_S))
            return pattern.reset_fits(x_from, x_to, wanted * 60.0 / bpm, allowed, window, settings.level,
                                      settings.floor, int(beat.rig_size), TEMPO_HEADROOM,
                                      curves=beat.curves or None)

        x, crossed = run.clock.position(position, source, wanted, bar_offset=offset,
                                        reset_beats=RESET_BEATS[settings.reset], lap=pattern.period,
                                        reset_ok=reset_ok)
        x_prev = run.x
        if crossed and run.pending is not None:
            run.pattern, run.pending = run.pending, None
            x_prev = None
        run.x = x
        return run.pattern.levels(x, x_prev, settings.level, settings.floor)

    # --- D10: linked to the movement -----------------------------------------

    @staticmethod
    def _link_pattern(run: LinkRun, settings: BumpSettings, plan: LinkPlan, multiplier: int):
        """The chase or wave pattern for a plan (a wave's phases depend on the lap length too)."""
        key = (settings.effect, plan.wave_key, plan.slots, multiplier if settings.effect == "wave" else 0,
               run.laps, settings.width, settings.fade, settings.shape, settings.duty)
        pattern = run.patterns.get(key)
        if pattern is None:
            if len(run.patterns) > 32:
                run.patterns.clear()
            if settings.effect == "chase":
                pattern = ChasePattern(plan.order, direction="forward", width=settings.width, fade=settings.fade,
                                       explicit_slots=list(plan.slots))
            else:
                span = lap_cycles(multiplier, run.laps)
                pattern = WavePattern(plan.order, shape=settings.shape, duty=settings.duty,
                                      fixture_offsets={fid: lag / span for fid, lag in plan.fixture_lags().items()})
            run.patterns[key] = pattern
        return pattern

    def _link_multiplier(self, run: LinkRun, settings: BumpSettings, plan: LinkPlan, bpm: float,
                         beat: BeatInput) -> Optional[int]:
        """How many movement cycles a lap needs (x1, x2, x4...) to fit the flash budget at this tempo."""
        hz = min(max(0.0, _finite(beat.flash_hz, STAGE_STRICT_HZ)), live_dimmer.MAX_CYCLES_PER_S)
        allowed, window = flash_allowance(hz)
        all_curves = beat.curves or None
        cmap = fixture_curves(list(plan.order), all_curves)
        key = (plan.wave_key, plan.slots, run.laps, settings.effect, settings.width, settings.fade,
               settings.shape, settings.duty, settings.level, settings.floor,
               round(bpm, 1), allowed, round(window, 4), int(beat.rig_size), cmap)
        if key == run.fit_key:
            return run.fit_value

        def fits(m: int, tempo: float, curves=all_curves) -> bool:
            beat_s = 60.0 / max(1.0, tempo)
            pattern = self._link_pattern(run, settings, plan, m)
            if settings.effect == "chase":
                step_s = shortest_step(plan, m, run.laps) * plan.cycle_beats * beat_s
                return pattern.fits(step_s, allowed, window, settings.level, settings.floor,
                                    int(beat.rig_size), TEMPO_HEADROOM, curves=curves)
            lap_s = lap_cycles(m, run.laps) * plan.cycle_beats * beat_s
            return pattern.fits(lap_s * TEMPO_HEADROOM, allowed, window, settings.level, settings.floor,
                                int(beat.rig_size), curves=curves)

        def smallest(tempo: float, curves=all_curves) -> Optional[int]:
            m = 1
            while m <= LINK_MULTIPLIER_MAX:
                if fits(m, tempo, curves):
                    return m
                m *= 2
            return None

        wanted = smallest(bpm)
        run.fit_curves = _forced_by_curve(cmap, wanted, lambda: smallest(bpm, ALL_LINEAR))
        current = run.multiplier
        if wanted is not None and current is not None and wanted < current:
            # Speed back up only with some margin, as the chase and wave do.
            margin = smallest(bpm * CHASE_SPEEDUP_MARGIN)
            wanted = current if margin is None else max(wanted, min(current, margin))
        run.fit_key = key
        run.fit_value = wanted
        return wanted

    def _link_step(self, bump: GroupBump, beat: BeatInput, now: float) -> Dict[Hashable, float]:
        """Advance a linked chase or wave one frame. Returns its fixtures' levels.

        The position is movement cycles since the plan's lead top, from the
        followed beat clock: monotonic, never faster than FOLLOW_MAX_RATE times
        the tempo, and continuous through a BPM change because the beat clock
        integrates phase. Without a live movement it runs on from where it is.
        """
        run = bump.link
        settings = bump.settings
        low = {fid: settings.floor for fid in bump.order}
        source, position, offset = self._beat_position(bump, beat, now)
        switched = source != bump.source
        bump.source = source
        bpm = (self.tap_clock.bpm if source == "tap" else beat.bpm) or 120.0
        followed = bump.link_follower.follow(position, source, bpm, now)
        if followed is None or not math.isfinite(followed):
            # No beat: held at low, and the run picks up from its own phase when it returns.
            run.live = False
            run.beats = None
            return low

        plan_key = (beat.movement.key if beat.movement is not None else None, tuple(bump.order))
        if plan_key != run.plan_key:
            run.plan_key = plan_key
            run.plan_cached = plan_for(beat.movement, bump.order)
            if run.plan_cached is not None and settings.effect == "chase" and len(run.plan_cached.slots) < 2:
                # One phase (a unison look) is no chase: a one-step chase is
                # lit solid. Treated as no movement, so it runs on its last plan.
                run.plan_cached = None
        candidate = run.plan_cached
        if run.plan is None:
            if candidate is None:
                run.live = False
                return low  # nothing to follow yet: dark until a movement is seen
            run.plan = candidate
        plan = run.plan
        same = candidate is not None and candidate.wave_key == plan.wave_key and candidate.slots == plan.slots
        run.live = bool(beat.movement_live and same)
        if beat.movement_live and candidate is not None and not same:
            run.pending = candidate          # taken at the start of the next lap
        elif same:
            run.pending = None

        # D6: a manual start waits for the next downbeat; a D5 landing does not.
        if bump.start_beat is not None:
            bump.awaiting_first = False
        if bump.awaiting_first:
            if bump.first_beat is None or (offset != bump.first_offset and followed < bump.first_beat - 1e-6):
                bump.first_beat = next_downbeat(followed, offset)
                bump.first_offset = offset
            if followed < bump.first_beat - 1e-6:
                return low
            bump.awaiting_first = False

        # Where the movement is: read live, or run on at the last rate.
        if run.live or run.c is None or run.beats is None or switched:
            c = plan.position(followed) if (run.live or run.c is None) else run.c
        else:
            c = run.c + (followed - run.beats) / plan.cycle_beats
        if run.c is not None and c < run.c:
            c = run.c                       # never backwards
        run.beats = followed

        wanted = self._link_multiplier(run, settings, plan, bpm, beat)
        if wanted is None:
            # No lap length fits the flash budget: hold the group at low.
            run.c = c
            return low
        if run.multiplier is None:
            run.multiplier = wanted
        elif wanted != run.multiplier:
            run.pending_multiplier = wanted
        else:
            run.pending_multiplier = None

        span = lap_cycles(run.multiplier, run.laps)
        lap_abs = int(math.floor(c / span + _EPS_LINK))
        reset_x = False
        if run.lap_abs is None:
            run.lap_index = 1               # start full: the first lap is already a steady one
            run.x_shift = 0.0
            reset_x = True
        elif lap_abs > run.lap_abs:
            boundary = lap_abs * span
            run.lap_index += 1
            if run.pending is not None:
                # A new movement: taken here, at the start of a lap.
                run.plan, run.pending = run.pending, None
                plan = run.plan
                run.relinks += 1
                c = plan.position(followed)
                reset_x = True
            if run.pending_multiplier is not None:
                new_span = lap_cycles(run.pending_multiplier, run.laps)
                grid = boundary / new_span
                if abs(grid - round(grid)) < 1e-6 or reset_x:
                    run.multiplier, run.pending_multiplier = run.pending_multiplier, None
                    span = new_span
                    reset_x = True
            lap_abs = int(math.floor(c / span + _EPS_LINK))
        run.lap_abs = lap_abs
        run.c = c
        pattern = self._link_pattern(run, settings, plan, run.multiplier)
        run.current = pattern
        if reset_x:
            run.x = None

        if settings.effect == "chase":
            bounds = step_bounds(plan, run.multiplier, run.laps)
            s = min(max(0.0, c - lap_abs * span), span - _EPS_LINK)
            k = 0
            while k + 1 < len(bounds) - 1 and s >= bounds[k + 1] - _EPS_LINK:
                k += 1
            width = bounds[k + 1] - bounds[k]
            frac = min(1.0 - 1e-9, max(0.0, (s - bounds[k]) / width)) if width > 0 else 0.0
            x = run.lap_index * len(plan.slots) + k + frac
            if run.x is not None and x < run.x:
                x = run.x
            run.x = x
            return pattern.levels(x, settings.level, settings.floor)

        # Wave: each head's swell peaks at its top.
        x_raw = c / span + peak_phase(settings.shape, settings.duty)
        if reset_x:
            # Whole cycles only, so the shape's phase is unchanged and no head
            # is "before its first cycle".
            run.x_shift = float(math.ceil(max(pattern.offsets, default=0.0)) + 1 - math.floor(x_raw))
        x = x_raw + run.x_shift
        x_prev = run.x
        if x_prev is not None and x < x_prev:
            x = x_prev
        run.x = x
        return pattern.levels(x, x_prev, settings.level, settings.floor)

    def render_groups(self, beat: BeatInput, now: float) -> Dict[str, Dict[Hashable, float]]:
        """Each running group's fixture intensities on this frame, group by group.

        D7 scales each group by its own level before groups are merged, which
        the merged `render` can no longer do for a fixture in two groups.
        """
        out: Dict[str, Dict[Hashable, float]] = {}
        for name, bump in self._groups.items():
            if bump.link is not None:
                out[name] = self._link_step(bump, beat, now)
                continue
            if bump.wave is not None:
                out[name] = self._wave_step(bump, beat, now)
                continue
            if bump.chase is not None:
                out[name] = self._chase_step(bump, beat, now)
                continue
            levels = self._step(bump, beat, now)
            sides = bump.sides
            out[name] = {fid: levels[sides.get(fid, SIDE_A)] for fid in bump.order}
        return out

    def running_groups(self) -> List[str]:
        return list(self._groups)

    def render(self, beat: BeatInput, now: float) -> Dict[Hashable, float]:
        """Every affected fixture's intensity on this frame. A fixture in two groups takes the higher."""
        out: Dict[Hashable, float] = {}
        for levels in self.render_groups(beat, now).values():
            for fid, level in levels.items():
                if level > out.get(fid, -1.0):
                    out[fid] = level
        return out

    # --- status ------------------------------------------------------------

    def status(self) -> Dict:
        return {
            "effects": [
                {
                    "group": bump.group,
                    **asdict(bump.settings),
                    "order": [str(fid) for fid in bump.order],
                    "beat_source_in_use": bump.source,
                    "stride_beats": bump.stride,
                    "hits": bump.hit_count,
                    "skipped_for_flash_limit": bump.skipped_for_limit,
                    # D6: the downbeat the first hit is waiting for, until it lands.
                    "first_step_beat": bump.first_beat if bump.awaiting_first else None,
                    **({"sides": {
                        "a": [str(fid) for fid in bump.order if bump.sides.get(fid) == SIDE_A],
                        "b": [str(fid) for fid in bump.order if bump.sides.get(fid) == SIDE_B],
                    }} if bump.settings.effect == "odd_even" else {}),
                    **(self._chase_status(bump) if bump.chase is not None else {}),
                    **(self._wave_status(bump) if bump.wave is not None else {}),
                    **(self._link_status(bump) if bump.link is not None else {}),
                }
                for bump in self._groups.values()
            ],
            "link_laps": list(LINK_LAPS),
            "tap_bpm": round(self.tap_clock.bpm, 2) if self.tap_clock.bpm else None,
            "available_effects": list(EFFECTS),
            "splits": list(SPLITS),
            "directions": list(DIRECTIONS),
            "speeds": list(SPEEDS),
            "shapes": list(SHAPES),
            "wave_speeds": list(WAVE_SPEEDS),
            "wave_directions": list(WAVE_DIRECTIONS),
            "reset_modes": list(RESETS),
        }

    @staticmethod
    def _link_status(bump: GroupBump) -> Dict:
        run = bump.link
        out = {
            "high": bump.settings.level,
            "low": bump.settings.floor,
            "stride_beats": None,
            **run.status(bump.settings.effect),
        }
        if isinstance(run.current, ChasePattern):
            out["lit"] = [str(fid) for fid in run.current.lit_at(run.x)]
        if bump.awaiting_first and bump.first_beat is not None:
            out["first_step_beat"] = bump.first_beat
        return out

    @staticmethod
    def _wave_status(bump: GroupBump) -> Dict:
        run = bump.wave
        pattern = run.pattern
        x = run.x
        return {
            "high": bump.settings.level,
            "low": bump.settings.floor,
            # The D1 stride and hit count say nothing about a wave.
            "stride_beats": None,
            "slots": [[str(fid) for fid in slot] for slot in pattern.slots],
            "slot_phase_deg": pattern.slot_phase_deg(),
            "cycle": int(math.floor(x + 1e-9)) if x is not None and x >= 0 else None,
            "cycle_beats_in_use": run.clock.step_len if x is not None else None,
            "flash_limit_multiplier": run.multiplier,
            "flash_limit_curves": run.fit_curves.labels() if run.fit_curves is not None else [],
            **GroupDimmerEffects._reset_status(bump, run.clock, pattern.period),
        }

    @staticmethod
    def _reset_status(bump: GroupBump, clock: ChaseClock, lap: int) -> Dict:
        """D6: the phase reset in use, how often it has landed, and how often the flash limit refused it."""
        reset_beats = RESET_BEATS[bump.settings.reset]
        return {
            "reset_every_beats": clock.reset_interval(reset_beats, lap) if reset_beats and clock.step_len else reset_beats,
            "resets": clock.resets,
            "resets_skipped_for_flash_limit": clock.resets_skipped,
            "last_reset_beat": clock.last_reset_beat,
            "first_step_beat": clock.anchor_beat if clock.awaiting_first else None,
        }

    @staticmethod
    def _chase_status(bump: GroupBump) -> Dict:
        run = bump.chase
        pattern = run.pattern
        step_len = run.clock.step_len
        x = run.x
        return {
            "high": bump.settings.level,
            "low": bump.settings.floor,
            # The D1 stride and hit count say nothing about a chase.
            "stride_beats": None,
            "slots": [[str(fid) for fid in slot] for slot in pattern.slots],
            "period_steps": pattern.period,
            "width_in_use": pattern.width,
            "step": int(math.floor(x + 1e-9)) if x is not None and x >= 0 else None,
            "step_beats_in_use": step_len if x is not None else None,
            "flash_limit_multiplier": run.multiplier,
            "flash_limit_curves": run.fit_curves.labels() if run.fit_curves is not None else [],
            "lit": [str(fid) for fid in pattern.lit_at(x)],
            **GroupDimmerEffects._reset_status(bump, run.clock, pattern.period),
        }
