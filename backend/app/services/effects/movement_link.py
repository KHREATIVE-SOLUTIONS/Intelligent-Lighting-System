"""
D10: a dimmer chase or wave linked to the running pan/tilt wave
================================================================

The live renderer moves the heads with a look from `live_looks`: one motion
(tilt, sweep, circle, fly) whose cycle is `cycle_beats / speed` beats, and a
phase per head (all together, a ripple out from the centre, or alternate
trusses). Each frame it publishes that as a `MovementWave`: the cycle, and the
fraction of a cycle at which each head is at the top of its wave
(`live_looks.wave_timing`).

A group dimmer chase or wave started with `link` takes from it:

* **the order**: the heads in the order they reach the top of the wave,
  starting from the one that tops first. Heads at the same phase (a unison
  look, the mirrored pairs of a ripple, one truss of a rows look) share a
  step. Ties keep the group's selection order, never ids. A fixture of the
  group that is not in the wave goes in the step of the fixture before it in
  the selection order (or the first step).
* **the phase**: the step or the swell is on a head when that head is at the
  top. The position is `beats / cycle - top`, read from the same beat clock
  the heads use, through the effects' `BeatFollower`, so a BPM change moves
  it only as fast as it moves the heads, and a clock jump is ridden out at the
  usual 1.04 times the tempo.
* **the speed**, in beats: one lap per movement cycle (`laps` > 1 runs 2, 4 or
  8 laps a cycle, in the same order). The flash fit slows it by whole
  movement cycles (x2, x4...), and each step still lands on its head's top.

If the movement stops (a look that holds still, no heads, the rebuild renderer
off, or heads still waiting to move in black), the effect keeps its last order
and carries on at its last rate from where it is, so nothing jumps. When a
movement comes back, or a different one starts, the effect takes it at the
start of its next lap.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, Hashable, List, Optional, Sequence, Tuple

from . import live_looks

LAPS = (1, 2, 4, 8)
MULTIPLIER_MAX = 64
_EPS = 1e-9
_TIE = 1e-6


@dataclass(frozen=True)
class MovementWave:
    """The heads' movement on one frame, as the link needs it."""

    look: str
    motion: str
    cycle_beats: float
    tops: Tuple[Tuple[str, float], ...]   # (fixture id, top as a fraction of the cycle), rig order

    @property
    def key(self) -> Tuple:
        return (self.look, round(self.cycle_beats, 6), self.tops)

    def top_of(self) -> Dict[str, float]:
        return dict(self.tops)

    def distinct_phases(self, fixture_ids: Sequence[Hashable]) -> int:
        """How many different tops the given fixtures have in this wave."""
        tops = self.top_of()
        return len({round(tops[str(f)], 6) for f in fixture_ids if str(f) in tops})


def wave_of(look_name: Optional[str], heads: Sequence, motion, speed: float) -> Optional[MovementWave]:
    """The movement wave of a look on these heads, or None for a look that holds still."""
    if not look_name or not heads:
        return None
    look = live_looks.look_of(look_name)
    tops: List[Tuple[str, float]] = []
    cycle = None
    for head in heads:
        timing = live_looks.wave_timing(look_name, head, motion, speed)
        if timing is None:
            return None
        cycle = timing[0]
        tops.append((str(head.fid), round(timing[1], 9)))
    return MovementWave(look=str(look_name), motion=look.motion, cycle_beats=float(cycle), tops=tuple(tops))


@dataclass(frozen=True)
class LinkPlan:
    """A group's order and phases taken from one movement wave."""

    wave_key: Tuple
    look: str
    cycle_beats: float
    lead_top: float                       # the top of the step that leads, as a fraction of the cycle
    slots: Tuple[Tuple[Hashable, ...], ...]
    lags: Tuple[float, ...]               # each slot's top after the lead's, in cycles: 0 = lags[0] < ...
    in_wave: int                          # fixtures of the group the wave moves

    @property
    def order(self) -> List[Hashable]:
        return [fid for slot in self.slots for fid in slot]

    def fixture_lags(self) -> Dict[Hashable, float]:
        return {fid: lag for slot, lag in zip(self.slots, self.lags) for fid in slot}

    def position(self, beats: float) -> float:
        """Movement cycles since the lead step's top on beat 0: whole at every lead top."""
        return float(beats) / self.cycle_beats - self.lead_top


def plan_for(wave: Optional[MovementWave], selection: Sequence[Hashable]) -> Optional[LinkPlan]:
    """The order and phases a group takes from a wave, or None if the wave moves none of it."""
    if wave is None or not selection:
        return None
    tops = wave.top_of()
    members = [fid for fid in selection if str(fid) in tops]
    if not members:
        return None
    # The lead is the fixture that tops first in the cycle; ties keep selection order.
    lead = min(members, key=lambda fid: tops[str(fid)])
    lead_top = tops[str(lead)]
    lag_of: Dict[Hashable, float] = {}
    for fid in members:
        lag = (tops[str(fid)] - lead_top) % 1.0
        lag_of[fid] = 0.0 if lag > 1.0 - _TIE else round(lag, 6)
    # A fixture the wave does not move goes with the fixture before it in the
    # selection, or with the first one the wave moves.
    prev = lag_of[members[0]]
    for fid in selection:
        if fid not in lag_of:
            lag_of[fid] = prev
        prev = lag_of[fid]
    distinct = sorted(set(lag_of.values()))
    slots = tuple(tuple(fid for fid in selection if lag_of[fid] == lag) for lag in distinct)
    return LinkPlan(wave_key=wave.key, look=wave.look, cycle_beats=wave.cycle_beats, lead_top=lead_top,
                    slots=slots, lags=tuple(distinct), in_wave=len(members))


def normalise_laps(laps) -> int:
    try:
        value = int(laps)
    except (TypeError, ValueError):
        value = -1
    if value not in LAPS:
        raise ValueError(f"link laps must be one of {', '.join(str(v) for v in LAPS)} per movement cycle")
    return value


def lap_cycles(multiplier: int, laps: int) -> float:
    """How many movement cycles one lap of the linked effect takes."""
    return float(multiplier) / float(laps)


def step_bounds(plan: LinkPlan, multiplier: int, laps: int) -> List[float]:
    """Where each step starts in a lap, in movement cycles, and where the lap ends.

    One lap a cycle: step k starts at its slot's top. A lap of M cycles (the
    flash fit's slowing): the steps are spread over the M cycles, each still
    starting at its slot's top in the cycle it falls in, so every fixture
    still lights at its own top, once a lap. Several laps a cycle: the cycle
    is compressed, and the lead lights at its top.
    """
    n = len(plan.slots)
    span = lap_cycles(multiplier, laps)
    if span >= 1.0 - _EPS:
        whole = int(round(span))
        bounds = [math.floor(k * whole / n) + plan.lags[k] for k in range(n)]
    else:
        bounds = [lag * span for lag in plan.lags]
    bounds.append(span)
    return bounds


def shortest_step(plan: LinkPlan, multiplier: int, laps: int) -> float:
    """The shortest step of a lap, in movement cycles."""
    b = step_bounds(plan, multiplier, laps)
    return min(b[k + 1] - b[k] for k in range(len(b) - 1))


@dataclass
class LinkRun:
    """One group's link: what it follows, and where it is."""

    laps: int = 1
    plan: Optional[LinkPlan] = None
    pending: Optional[LinkPlan] = None       # a new movement, taken at the start of the next lap
    multiplier: Optional[int] = None
    pending_multiplier: Optional[int] = None
    fit_key: Optional[Tuple] = None
    fit_value: Optional[int] = None          # the fit's answer for fit_key (None: nothing fits)
    plan_key: Optional[Tuple] = None         # the (wave, order) the cached candidate was made from
    plan_cached: Optional[LinkPlan] = None
    live: bool = False                      # following a movement this frame (not running on alone)
    c: Optional[float] = None                # movement cycles since the plan's lead top on beat 0
    beats: Optional[float] = None            # the followed beat position that c was read at
    lap_abs: Optional[int] = None            # floor(c / lap length) on the last frame
    lap_index: int = 0                       # laps run, counted from 1 so a chase starts full
    x: Optional[float] = None                # the chase step or wave cycle position last frame
    x_shift: float = 0.0                     # whole cycles added so a wave's position is never negative
    relinks: int = 0
    patterns: Dict[Tuple, object] = field(default_factory=dict)
    current: Optional[object] = None         # the chase or wave pattern in use
    fit_curves: Optional[object] = None      # D9b: did the curves force the fit (anything with .labels())

    def status(self, kind: str) -> Dict:
        plan = self.plan
        span = lap_cycles(self.multiplier or 1, self.laps)
        phase = None
        if self.c is not None and plan is not None:
            phase = round(((self.c / span) % 1.0), 4)
        return {
            "linked": True,
            "link_state": ("linked" if self.live else "holding") if plan is not None else "waiting",
            "link_look": plan.look if plan is not None else None,
            "link_cycle_beats": round(plan.cycle_beats, 4) if plan is not None else None,
            "link_laps": self.laps,
            "link_lap_beats": round(plan.cycle_beats * span, 4) if plan is not None else None,
            "link_order": [str(f) for f in plan.order] if plan is not None else [],
            "link_steps": [[str(f) for f in slot] for slot in plan.slots] if plan is not None else [],
            "link_phase": phase,
            "link_heads": plan.in_wave if plan is not None else 0,
            "link_relinks": self.relinks,
            "flash_limit_multiplier": self.multiplier,
            "flash_limit_curves": self.fit_curves.labels() if self.fit_curves is not None else [],
        }
