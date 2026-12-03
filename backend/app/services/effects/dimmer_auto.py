"""
D5: energy-aware automatic intensity
====================================

During playback the show picks and switches the group dimmer effects (D1-D4)
by itself, from the section the detector reports and the music's energy. No
operator programs anything and there are no hit buttons: this module decides
*what* runs and *when* it changes, and a private `GroupDimmerEffects` runs it,
so the output is the same D1-D4 code, through the same `_apply_group_dimmers`
step and the G2 output stage.

What runs (the table, `choice_for`)
-----------------------------------
The section is read as a family: breakdown, intro and outro are *calm*;
verse; chorus; buildup is *build*; drop. Energy is read as a tier (calm, mid,
high) from the mean energy of the last whole bar, with hysteresis.

* calm family:   a sine wave, 4 beats a cycle (2 when the energy is not calm),
                 phase spread 360: the rig breathes across its order.
* verse:         calm, a 2-beat sine; mid, odd/even; high, a 1-beat chase.
* chorus:        calm, odd/even; mid, a 1-beat chase; high, a 1-beat chase two
                 wide, bouncing.
* build:         a 1/2-beat chase, then a 1/4-beat chase once the energy has
                 risen over the build's opening bar (or reaches the high tier).
* drop:          two layers on the same fixtures, the higher level wins: a
                 downbeat bump on every fixture, and a 1/2-beat chase.

Every layer's low is 0, so a fixture the effect has not lit is exactly 0.
Each family has its own high (calm 0.6 up to drop 1.0); the audience cap and
the output stage's grand master, blackout and flash limit still apply.

The order is the rig's geometry, through `selection_order`: left to right,
centre out, or front to back. Only orders that differ on this rig are offered
(one truss row has no front and back). Each new section family takes the next
one in turn, never the one on the stage just now, so the order varies between
sections.

When it changes (`AutoDimmerDirector.update`)
---------------------------------------------
* **On the bar.** A change lands on a bar line of the beat clock: the new
  effect's first hit and its chase or wave grid start on that line. A section
  the detector commits up to half a beat late still lands on the line it was
  meant for.
* **Hold.** An effect stays for at least `MIN_HOLD_BARS` (2) bars. The one
  exception is the drop: a drop never waits, it lands on the next bar line.
* **Phrases.** A change of energy inside one section waits for a phrase line
  (every 4 bars from the section's start). A build is the exception and steps
  up on any bar.
* **Hysteresis.** A tier is entered at a higher energy than it is left at
  (calm/mid at 0.45 up and 0.35 down; mid/high at 0.70 up and 0.58 down), so
  energy hovering on a line does not flip the effect.
* **Recall.** A section family that returns gets the order and the energy
  tier it had the first time; its own bars then move the tier with the usual
  hysteresis, on phrase lines. The table does the rest, so the second chorus
  looks like the first. Forgotten on a new song.

The drop's opening belongs to the look: the engine hands it the rig (a 0.15 s
crossfade) while the anticipation's committed lift or the detector's drop
window is up, and for 4 s after the detector names the drop, so the lift the
musical contract asks for lands. The director keeps deciding underneath, so the
drop's bumps and chases are already on the bar grid when the rig is handed
back. The speculative dip before a drop scales these levels as it scales the
look's.

Nothing here reads a clock of its own: positions come from the engine's beat
clock, and every choice is a pure function of what came before, so the same
music gives the same show.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Dict, Hashable, List, Mapping, Optional, Sequence, Tuple

from .group_dimmer import BeatInput, BumpSettings, GroupDimmerEffects
from .movement_link import LAPS as LINK_LAPS, MovementWave, plan_for
from .selection_order import ordered_ids

GROUP = "auto"            # the private group name the main layer runs under
ACCENT_GROUP = "auto_accent"  # the drop's downbeat bump layer
GEOMETRIC_ORDERS = ("left_to_right", "centre_out", "front_to_back")

FAMILIES = ("calm", "verse", "chorus", "build", "drop")
_FAMILY_OF = {
    "breakdown": "calm", "intro": "calm", "outro": "calm", "ambient": "calm", "calm": "calm",
    "verse": "verse", "unknown": "verse", "": "verse",
    "chorus": "chorus",
    "buildup": "build", "build": "build", "build_up": "build", "rise": "build",
    "drop": "drop",
}

TIERS = ("calm", "mid", "high")
TIER_UP = (0.45, 0.70)     # enter mid, enter high
TIER_DOWN = (0.35, 0.58)   # leave mid for calm, leave high for mid
BUILD_RISE_UP = 0.08       # bar energy over the build's opening bar to step up
BUILD_RISE_DOWN = 0.03     # and back under this to step down again

MIN_HOLD_BARS = 2
PHRASE_BARS = 4
LATE_GRACE_BEATS = 0.5     # a change seen this soon after a bar line lands on it

HIGH_BY_FAMILY = {"calm": 0.6, "verse": 0.8, "chorus": 0.9, "build": 0.9, "drop": 1.0}

# The level also follows the music's loudness: every level is scaled by
# min(1, envelope / ENERGY_FULL), where the envelope is the energy smoothed with
# ENVELOPE_TAU_S. Slow enough that a lit fixture climbs at most about 0.15 of
# full in 100 ms from the envelope alone, even from silence to full energy (the
# stage's flash line is 0.18), and a scale keeps every 0 at exactly 0.
ENERGY_FULL = 0.7
ENVELOPE_TAU_S = 0.8

# D10. A linked chase needs a wave with this many phases across the layer's
# fixtures: one phase (a unison look) is a rig pulse, not a chase.
LINK_MIN_PHASES = 3
# The wave counts as running for this many beats after it was last seen, so
# the gap while heads move in black at a look change (at most the MIB wait)
# never flips the choice back and forth.
LINK_GRACE_BEATS = 4.0


def family_of(section: Optional[str]) -> str:
    key = str(section or "").strip().lower()
    return _FAMILY_OF.get(key, "verse")


def tier_for(energy: float, current: Optional[int]) -> int:
    """The energy tier, with hysteresis around `current` (None: no history)."""
    e = float(energy) if math.isfinite(float(energy)) else 0.0
    if current is None:
        return 2 if e >= TIER_UP[1] else 1 if e >= TIER_UP[0] else 0
    tier = current
    while tier < 2 and e >= TIER_UP[tier]:
        tier += 1
    while tier > 0 and e <= TIER_DOWN[tier - 1]:
        tier -= 1
    return tier


def tier_holds(tier: int, energy: float) -> bool:
    """Is `energy` inside `tier`'s hysteresis band (so the tier may be kept)?"""
    if tier > 0 and energy <= TIER_DOWN[tier - 1]:
        return False
    if tier < 2 and energy >= TIER_UP[tier]:
        return False
    return True


@dataclass(frozen=True)
class AutoChoice:
    """One automatic dimmer look: the effect layers and the order they walk."""

    family: str
    situation: str            # "calm", "mid", "high" or the build stage "build1"...
    order_mode: str
    layers: Tuple[Tuple[str, BumpSettings], ...]   # (group name, settings)

    @property
    def effect(self) -> str:
        return self.layers[0][1].effect

    @property
    def linked(self) -> bool:
        """D10: the main layer takes its order and phase from the heads' movement."""
        return bool(self.layers[0][1].link)

    @property
    def rate_beats(self) -> float:
        """The main layer's requested rate in beats (step, cycle, or hit spacing)."""
        s = self.layers[0][1]
        if s.effect == "chase":
            return s.speed_beats
        if s.effect == "wave":
            return s.cycle_beats
        return 4.0 if s.downbeat_only else 1.0

    def same_look(self, other: Optional["AutoChoice"]) -> bool:
        return other is not None and self.layers == other.layers and self.order_mode == other.order_mode

    def describe(self) -> str:
        names = []
        for _, s in self.layers:
            if s.effect == "wave":
                names.append(f"{s.shape} wave, {_beats(s.cycle_beats)} a cycle")
            elif s.effect == "chase" and s.link:
                names.append("chase linked to the movement")
            elif s.effect == "chase":
                names.append(f"chase, {_beats(s.speed_beats)} a step")
            elif s.effect == "odd_even":
                names.append("odd/even")
            else:
                names.append("downbeat bump" if s.downbeat_only else "beat bump")
        return " + ".join(names)


def _beats(value: float) -> str:
    return {0.25: "1/4 beat", 0.5: "1/2 beat", 1.0: "1 beat"}.get(float(value), f"{value:g} beats")


def chase_width(size: int, fraction: float) -> int:
    """How many steps a chase keeps lit so it covers `fraction` of a rig of `size` fixtures."""
    return max(1, int(round(max(0, int(size)) * fraction)))


def choice_for(family: str, tier: int, build_stage: int, order_mode: str, size: int = 0,
               linked: bool = False, fast_ok: bool = True, wide_ok: bool = True) -> AutoChoice:
    """The table: which effect layers a section family and energy run.

    `size` is the number of fixtures; a chase lights a share of them (a third,
    half for a loud chorus) rather than one, so a big rig is not one lamp in
    eighteen through a build.

    `linked` (D10): the heads are running a pan/tilt wave with at least
    LINK_MIN_PHASES phases across these fixtures. The build's and the drop's
    chases then roll with it (movement_link): the light is on the head at the
    top of the wave. Their speed stays the table's, as laps of the movement.

    D12 restraint (busking.RestraintBudget) may hold two tools in reserve:
    `fast_ok` False keeps a build on the 1/2-beat chase (the 1/4-beat chase is
    the fastest the show has), and `wide_ok` False keeps a loud chorus on the
    third-of-the-rig chase instead of the half-rig bounce. The drop is never
    held back: the budget is always open there.
    """
    high = HIGH_BY_FAMILY.get(family, 0.8)
    base = dict(order_mode=order_mode, level=high, floor=0.0, beat_source="audio")

    def wave(cycle):
        return BumpSettings(effect="wave", shape="sine", cycle_beats=cycle, spread_deg=360.0, **base)

    def chase(speed, share=1.0 / 3.0, **kw):
        return BumpSettings(effect="chase", speed_beats=speed, width=chase_width(size, share), **kw, **base)

    def odd_even():
        return BumpSettings(effect="odd_even", split="odd_even", decay_ms=260.0, **base)

    situation = TIERS[tier]
    if family == "calm":
        main = wave(4.0 if tier == 0 else 2.0)
    elif family == "verse":
        main = (wave(2.0), odd_even(), chase(1.0))[tier]
    elif family == "chorus":
        wide = chase(1.0, share=0.5, direction="bounce") if wide_ok else chase(1.0)
        main = (odd_even(), chase(1.0), wide)[tier]
    elif family == "build":
        stage = build_stage if fast_ok else 0
        situation = f"build{stage}"
        main = chase(0.5 if stage == 0 else 0.25, **({"link": True} if linked else {}))
    else:  # drop
        situation = "drop"
        accent = BumpSettings(effect="beat_bump", downbeat_only=True, decay_ms=420.0, **base)
        return AutoChoice(family, situation, order_mode,
                          ((GROUP, chase(0.5, **({"link": True} if linked else {}))), (ACCENT_GROUP, accent)))
    return AutoChoice(family, situation, order_mode, ((GROUP, main),))


AXIS_SPREAD_M = 0.25  # an order needs at least this much spread on its axis


def available_orders(selection: Sequence[Hashable], positions: Optional[Mapping]) -> List[str]:
    """The geometric orders this rig has room for, and that differ from each other, in preference order.

    Left to right and centre out need spread across (x); front to back needs
    depth (z). One truss row has no front and back to walk.
    """
    from .selection_order import _position_of
    lookup = positions or {}
    pts = [_position_of(lookup[fid]) for fid in selection if fid in lookup]
    xs = [p[0] for p in pts] or [0.0]
    zs = [p[2] for p in pts] or [0.0]
    spread = {"left_to_right": max(xs) - min(xs), "centre_out": max(xs) - min(xs),
              "front_to_back": max(zs) - min(zs)}
    seen = []
    out = []
    for mode in GEOMETRIC_ORDERS:
        if spread[mode] < AXIS_SPREAD_M:
            continue
        order = ordered_ids(list(selection), positions, mode)
        if order in seen:
            continue
        seen.append(order)
        out.append(mode)
    return out or ["left_to_right"]


@dataclass
class FrameInput:
    """What the director needs from one engine frame."""

    section: str
    energy: float
    beats: Optional[float]       # the beat clock; None: no beat
    bar_offset: int = 0
    linkable: bool = False       # D10: a pan/tilt wave with phases to chase is running


@dataclass
class Landing:
    bar: int
    beat: float
    choice: AutoChoice
    reason: str


@dataclass
class AutoDimmerDirector:
    """Decides the automatic dimmer look frame by frame. No output of its own."""

    orders: List[str] = field(default_factory=lambda: list(GEOMETRIC_ORDERS))
    size: int = 0                         # fixtures in the selection (chase widths)
    current: Optional[AutoChoice] = None
    landed_bar: Optional[int] = None
    landed_beat: Optional[float] = None
    family: Optional[str] = None          # the family on stage now
    family_bar: Optional[int] = None      # the bar it landed on (its phrase grid)
    tier: Optional[int] = None
    build_stage: int = 0
    build_ref: Optional[float] = None     # energy of the build's opening bar
    bar_energy: Optional[float] = None    # the mean of the last whole bar
    _bar: Optional[int] = None
    _sum: float = 0.0
    _n: int = 0
    memo_order: Dict[str, str] = field(default_factory=dict)
    memo_tier: Dict[str, int] = field(default_factory=dict)
    _rotation: int = 0
    history: List[Landing] = field(default_factory=list)
    linkable: bool = False                # D10: this frame, a linked chase is possible
    # D12: reserve tools the restraint budget has not opened yet (set by the engine).
    fast_chase_allowed: bool = True
    wide_chase_allowed: bool = True

    HISTORY_KEEP = 16

    def forget(self) -> None:
        """A new song: no memory of its sections, nothing on stage."""
        self.memo_order.clear()
        self.memo_tier.clear()
        self._rotation = 0
        self.release()

    def release(self) -> None:
        """Nothing on stage (playback stopped); the memo is kept."""
        self.current = None
        self.landed_bar = None
        self.landed_beat = None
        self.family = None
        self.family_bar = None
        self._bar = None
        self._sum = 0.0
        self._n = 0

    # --- energy -----------------------------------------------------------

    def _bar_energy_step(self, bar: int, energy: float) -> bool:
        """Accumulate energy; True on the first frame of a new bar."""
        new_bar = self._bar is not None and bar != self._bar
        if new_bar and self._n:
            self.bar_energy = self._sum / self._n
            self._sum, self._n = 0.0, 0
        self._bar = bar
        self._sum += energy
        self._n += 1
        return new_bar

    def _energy(self) -> float:
        if self.bar_energy is not None:
            return self.bar_energy
        return self._sum / self._n if self._n else 0.0

    # --- the decision ----------------------------------------------------

    def _order_for(self, family: str) -> str:
        if family in self.memo_order and self.memo_order[family] in self.orders:
            return self.memo_order[family]
        on_stage = self.current.order_mode if self.current is not None else None
        n = len(self.orders)
        pick = self.orders[self._rotation % n]
        for k in range(n):
            mode = self.orders[(self._rotation + k) % n]
            if mode != on_stage or n == 1:
                pick = mode
                break
        self._rotation += 1
        self.memo_order[family] = pick
        return pick

    def desired(self, family: str) -> AutoChoice:
        return choice_for(family, self.tier or 0, self.build_stage, self._order_for(family), self.size,
                          linked=self.linkable, fast_ok=self.fast_chase_allowed,
                          wide_ok=self.wide_chase_allowed)

    def _update_levels(self, new_bar: bool) -> None:
        """New tier and build stage from the bar just finished (the build's own, once it is on stage)."""
        energy = self._energy()
        if self.tier is None:
            self.tier = tier_for(energy, None)
        elif new_bar:
            self.tier = tier_for(energy, self.tier)
        if self.family == "build" and new_bar:
            if self.build_ref is None:
                # The build's own opening bar is what it rises from.
                self.build_ref = energy
                return
            rise = energy - self.build_ref
            if self.build_stage == 0 and (rise >= BUILD_RISE_UP or (self.tier or 0) >= 2):
                self.build_stage = 1
            elif self.build_stage == 1 and rise <= BUILD_RISE_DOWN and (self.tier or 0) < 2:
                self.build_stage = 0

    def _enter_family(self, family: str) -> None:
        """Set the tier and build stage a family starts with (its recall).

        A returning family starts on the tier it had the first time. On its
        first bar line nothing is known about its own energy yet (the last bar
        was the section before), so the memory is trusted; its bars then move
        the tier with the usual hysteresis, on phrase lines.
        """
        remembered = self.memo_tier.get(family)
        if remembered is not None:
            self.tier = remembered
        if family == "build":
            self.build_stage = 0
            self.build_ref = None

    def update(self, frame: FrameInput) -> Optional[Landing]:
        """Advance one frame. Returns a Landing when a new look starts on this frame."""
        if frame.beats is None or not math.isfinite(frame.beats):
            return None
        bars = (float(frame.beats) - int(frame.bar_offset)) / 4.0
        bar = int(math.floor(bars + 1e-9))
        into = (bars - bar) * 4.0          # beats since the bar line
        energy = max(0.0, min(1.0, float(frame.energy))) if math.isfinite(float(frame.energy)) else 0.0
        new_bar = self._bar_energy_step(bar, energy)
        # A change of it lands only by the usual rules (bar line, hold, phrase),
        # because it changes the desired look and `same_look` sees that.
        self.linkable = bool(frame.linkable)
        family = family_of(frame.section)
        self._update_levels(new_bar)

        if into > LATE_GRACE_BEATS + 1e-9:
            return None
        if self.landed_bar is not None and bar <= self.landed_bar:
            return None

        changing_family = family != self.family
        if changing_family:
            # What the family would start with; committed only if it lands.
            saved = (self.tier, self.build_stage, self.build_ref)
            self._enter_family(family)
        want = self.desired(family)
        if want.same_look(self.current):
            if changing_family:
                self.family, self.family_bar = family, bar
            return None

        held = self.landed_bar is None or bar - self.landed_bar >= MIN_HOLD_BARS
        drop_now = family == "drop" and self.family != "drop"
        on_phrase = (self.family_bar is None or changing_family or family == "build"
                     or (bar - self.family_bar) % PHRASE_BARS == 0)
        if not (drop_now or (held and on_phrase)):
            if changing_family:
                self.tier, self.build_stage, self.build_ref = saved
            return None

        beat = float(bar * 4 + int(frame.bar_offset))
        if changing_family:
            reason = f"section {family}"
            self.family, self.family_bar = family, bar
        else:
            reason = f"energy {want.situation}"
        if family != "build" and self.tier is not None:
            self.memo_tier.setdefault(family, self.tier)
        elif family == "build":
            self.memo_tier.setdefault(family, 0)
        self.current = want
        self.landed_bar = bar
        self.landed_beat = beat
        landing = Landing(bar=bar, beat=beat, choice=want, reason=reason)
        self.history.append(landing)
        del self.history[:-self.HISTORY_KEEP]
        return landing


class AutoDimmer:
    """The director plus the effects it runs, for the engine to call once a frame."""

    def __init__(self) -> None:
        self.director = AutoDimmerDirector()
        self.fx = GroupDimmerEffects()
        self.engaged = False
        self.selection: List[Hashable] = []
        self._selection_key: Optional[Tuple] = None
        self._positions: Optional[Mapping] = None
        self.last_section: Optional[str] = None
        self.envelope: Optional[float] = None
        self._envelope_t: Optional[float] = None
        # Set by the engine: the look has the drop's lift on the rig now; and
        # which fixtures the layer runs on ("beams", or "all" on a rig without).
        self.yielding = False
        self.group_label = "all"
        # D10: the last pan/tilt wave seen running, and the beat it was seen on.
        self._wave: Optional[MovementWave] = None
        self._wave_seen_beats: Optional[float] = None

    # --- control ----------------------------------------------------------

    def release(self) -> None:
        """Hand every fixture back to the look. The section memory is kept."""
        self.engaged = False
        self.yielding = False
        self.fx.clear()
        self.director.release()
        self.envelope = None
        self._envelope_t = None

    @property
    def gain(self) -> float:
        """The loudness scale on every level this frame (see ENERGY_FULL)."""
        if self.envelope is None:
            return 1.0
        return max(0.0, min(1.0, self.envelope / ENERGY_FULL))

    def _follow(self, energy: float, now: float) -> None:
        e = max(0.0, min(1.0, energy)) if math.isfinite(energy) else 0.0
        if e <= 0.0 or self.envelope is None or self._envelope_t is None:
            # Silence is dark at once (a fall is never a flash).
            self.envelope = e
        else:
            dt = max(0.0, min(0.25, now - self._envelope_t))
            self.envelope += (e - self.envelope) * (1.0 - math.exp(-dt / ENVELOPE_TAU_S))
        self._envelope_t = now

    def forget(self) -> None:
        """A new song or a new rig: release, and forget the sections heard."""
        self.release()
        self.director.forget()
        self._selection_key = None

    def _set_selection(self, selection: Sequence[Hashable], positions: Optional[Mapping]) -> bool:
        key = tuple(selection)
        if key == self._selection_key:
            return False
        self._selection_key = key
        self.selection = list(selection)
        self._positions = positions
        self.director.orders = available_orders(self.selection, positions)
        self.director.size = len(self.selection)
        return True

    def _linkable(self, beat: BeatInput) -> bool:
        """D10: is a pan/tilt wave with enough phases across the layer's fixtures running (or just was)?"""
        if beat.movement is not None and beat.movement_live and beat.audio_beats is not None:
            self._wave_seen_beats = float(beat.audio_beats)
        # Judge the wave a linked run would take now (the renderer's current
        # one, even while heads still wait in black), not the last live one.
        self._wave = beat.movement
        if beat.movement is None or self._wave_seen_beats is None or beat.audio_beats is None:
            return False
        if float(beat.audio_beats) - self._wave_seen_beats > LINK_GRACE_BEATS:
            return False
        return self._wave.distinct_phases(self.selection) >= LINK_MIN_PHASES

    def link_laps(self, speed_beats: float) -> int:
        """Laps of the movement cycle that bring a linked chase's step nearest the table's speed."""
        plan = plan_for(self._wave, self.selection)
        if plan is None or not plan.slots:
            return 1
        per_lap_step = plan.cycle_beats / len(plan.slots)
        want = max(1.0, per_lap_step / max(1e-6, float(speed_beats)))
        laps = 2 ** int(round(math.log2(want)))
        return max(LINK_LAPS[0], min(LINK_LAPS[-1], laps))

    def _start(self, choice: AutoChoice, beat: Optional[float]) -> None:
        self.fx.clear()
        for name, settings in choice.layers:
            if settings.link:
                # A third of the movement's steps lit, not a third of the fixtures:
                # heads at the same phase already share a step.
                plan = plan_for(self._wave, self.selection)
                steps = len(plan.slots) if plan is not None else len(self.selection)
                settings = replace(settings, link_laps=self.link_laps(settings.speed_beats),
                                   width=chase_width(steps, 1.0 / 3.0))
            self.fx.start(name, self.selection, replace(settings, order_mode=choice.order_mode),
                          positions=self._positions, start_beat=beat, start_full=True)

    # --- per frame ----------------------------------------------------------

    def render(self, section: str, energy: float, beat: BeatInput, now: float,
               selection: Sequence[Hashable], positions: Optional[Mapping] = None,
               level_energy: Optional[float] = None) -> Dict[Hashable, float]:
        """The auto layer's levels on this frame. Empty until the first look lands.

        `energy` picks the tier (and so the look); `level_energy`, when given,
        scales the levels instead of it. Backlog #61: the engine picks on the
        energy against the track (gain free) and scales on the raw level, as
        the rest of the look does, so a room tone above the analyser's floor is
        not lit and a drop keeps its contrast over its build.
        """
        self.engaged = True
        self.last_section = section
        self._follow(float(energy if level_energy is None else level_energy), float(now))
        if not selection:
            self.fx.clear()
            self.director.release()
            self._selection_key = None
            return {}
        if self._set_selection(selection, positions) and self.director.current is not None:
            # The fixtures changed under a running look (a manual group took
            # some): carry on with the same look on the rest, from this bar.
            # The bar line just crossed is the start beat however far into
            # the bar it is, so a chase or wave carries on in place and nothing
            # waits dark for the next downbeat (D6).
            bar_beat = None
            if beat.audio_beats is not None:
                bars = (beat.audio_beats - beat.bar_offset) / 4.0
                bar_beat = math.floor(bars) * 4.0 + beat.bar_offset
            self._start(self.director.current, bar_beat)
        landing = self.director.update(FrameInput(section=section, energy=energy,
                                                  beats=beat.audio_beats, bar_offset=beat.bar_offset,
                                                  linkable=self._linkable(beat)))
        if landing is not None:
            self._start(landing.choice, landing.beat)
        if self.director.current is None:
            return {}
        gain = self.gain
        return {fid: level * gain for fid, level in self.fx.render(beat, now).items()}

    # --- status -------------------------------------------------------------

    def status(self, enabled: bool) -> Dict:
        d = self.director
        current = d.current
        running = {e["group"]: e for e in self.fx.status()["effects"]}
        layers = []
        if current is not None:
            for name, s in current.layers:
                e = running.get(name, {})
                in_use = e.get("step_beats_in_use") or e.get("cycle_beats_in_use") or e.get("stride_beats")
                layers.append({
                    "effect": s.effect,
                    "rate_beats": (s.speed_beats if s.effect == "chase" else s.cycle_beats if s.effect == "wave"
                                   else 4.0 if s.downbeat_only else 1.0),
                    "rate_beats_in_use": in_use,
                    "flash_limit_multiplier": e.get("flash_limit_multiplier"),
                    "high": s.level,
                    "shape": s.shape if s.effect == "wave" else None,
                    "direction": s.direction if s.effect in ("chase", "wave") else None,
                    "downbeat_only": s.downbeat_only if s.effect == "beat_bump" else None,
                    # D6: the chase or wave restarts its lap on this line (phrase by default).
                    "reset": e.get("reset") or s.cleaned().reset,
                    "linked": bool(s.link),
                })
        order = running.get(GROUP, {}).get("order") or []
        # The phase reset of the layer that has one (a chase or wave); none for hits alone.
        reset = next((layer["reset"] for layer in layers if layer["effect"] in ("chase", "wave")), "none") \
            if layers else None
        return {
            "enabled": bool(enabled),
            "engaged": bool(self.engaged and current is not None),
            # The look has the drop's dip or lift; the effect resumes after it.
            "yielding_to_drop": bool(self.engaged and self.yielding),
            "section": self.last_section,
            "family": d.family,
            "energy_tier": TIERS[d.tier] if d.tier is not None else None,
            "bar_energy": round(d.bar_energy, 3) if d.bar_energy is not None else None,
            "build_stage": d.build_stage if d.family == "build" else None,
            "loudness_gain": round(self.gain, 3) if current is not None else None,
            "group": self.group_label if current is not None else None,
            "fixture_count": len(self.selection) if current is not None else 0,
            "effect": current.effect if current is not None else None,
            "description": current.describe() if current is not None else None,
            # D10: the main chase rolls with the heads' pan/tilt wave.
            "linked_to_movement": bool(current is not None and current.linked),
            "situation": current.situation if current is not None else None,
            "rate_beats": current.rate_beats if current is not None else None,
            "order_mode": current.order_mode if current is not None else None,
            "reset": reset,
            "order": order,
            "layers": layers,
            "since_bar": d.landed_bar,
            "orders_available": list(d.orders),
            "recall": {fam: {"order_mode": d.memo_order.get(fam), "tier": TIERS[d.memo_tier[fam]]
                             if fam in d.memo_tier else None} for fam in d.memo_order},
            "history": [{"bar": h.bar, "family": h.choice.family, "description": h.choice.describe(),
                         "order_mode": h.choice.order_mode, "reason": h.reason} for h in d.history[-8:]],
        }
