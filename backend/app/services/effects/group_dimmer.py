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
from .selection_order import _position_of as position_of, normalise_mode, ordered_ids

EFFECTS = ("beat_bump", "odd_even")
SPLITS = ("odd_even", "left_right", "inside_outside")
_EFFECT_ALIASES = {"alternate": "odd_even", "alternating": "odd_even", "odd-even": "odd_even", "bump": "beat_bump"}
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
        )


@dataclass
class BeatInput:
    """What the engine knows about the beat on this frame."""

    audio_beats: Optional[float] = None   # the beat clock, when audio is arriving
    bar_offset: int = 0                    # beat index that is beat 1, mod 4
    bpm: float = 120.0
    flash_hz: float = STAGE_STRICT_HZ      # what the output stage will allow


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


class GroupDimmerEffects:
    """The running group dimmer effects, one per group, and the tap clock they share."""

    def __init__(self) -> None:
        self._groups: Dict[str, GroupBump] = {}
        self.tap_clock = TapClock()

    # --- control -----------------------------------------------------------

    @property
    def active(self) -> bool:
        return bool(self._groups)

    def start(self, group: str, selection: Sequence[Hashable], settings: BumpSettings,
              positions=None) -> GroupBump:
        """Start (or reconfigure) the effect on a group, walking `selection` in order."""
        clean = settings.cleaned()
        name = str(group)
        order = ordered_ids(list(selection), positions, clean.order_mode, clean.seed)
        sides = split_sides(order, clean.split, clean.order_mode, positions) if clean.effect == "odd_even" else {}
        running = self._groups.get(name)
        if running is not None and running.selection == list(selection):
            # Reconfigure in place: the beat count carries on, no stray hit.
            running.settings = clean
            running.order = order
            running.sides = sides
            return running
        bump = GroupBump(group=name, selection=list(selection), settings=clean, order=order, sides=sides)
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
        bpm = self.tap_clock.bpm if source == "tap" else beat.bpm
        bump.stride = fit_stride(bpm or 120.0, settings.downbeat_only, beat.flash_hz)

        if position is not None and math.isfinite(position):
            index = int(math.floor(position + 1e-9))
            if bump.last_index is None:
                bump.last_index = index
            elif index > bump.last_index:
                bump.last_index = index
                # Beat 1 of the bar is `offset`. Every stride divides into
                # the bar or is whole bars, and a downbeat stride is always a
                # multiple of four, so one test covers both modes.
                stride = bump.stride
                if stride is not None and (index - offset) % stride == 0:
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

    def render(self, beat: BeatInput, now: float) -> Dict[Hashable, float]:
        """Every affected fixture's intensity on this frame. A fixture in two groups takes the higher."""
        out: Dict[Hashable, float] = {}
        for bump in self._groups.values():
            levels = self._step(bump, beat, now)
            sides = bump.sides
            for fid in bump.order:
                level = levels[sides.get(fid, SIDE_A)]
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
                    **({"sides": {
                        "a": [str(fid) for fid in bump.order if bump.sides.get(fid) == SIDE_A],
                        "b": [str(fid) for fid in bump.order if bump.sides.get(fid) == SIDE_B],
                    }} if bump.settings.effect == "odd_even" else {}),
                }
                for bump in self._groups.values()
            ],
            "tap_bpm": round(self.tap_clock.bpm, 2) if self.tap_clock.bpm else None,
            "available_effects": list(EFFECTS),
            "splits": list(SPLITS),
        }
