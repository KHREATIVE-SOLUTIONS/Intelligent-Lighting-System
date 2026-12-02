"""
Intensity waveforms across the selection order (D4)
===================================================

The pattern half of the group dimmer's ``wave`` effect: each fixture's level
at a given cycle position, and how long a cycle must be before the output
stage's flash limit would start altering it. Nothing here keeps time;
`group_dimmer` owns the beat clock (a `ChaseClock` counting cycles) and calls in
here.

Shapes
------
One cycle, phase p from 0 to 1, as a fraction of the way from ``low`` to ``high``:

* ``sine``    0.5 - 0.5 cos(2 pi p): starts at the bottom, peaks halfway.
* ``saw``     a triangle: straight up to the top halfway, straight back down.
              Smooth both ways. (A falling sawtooth would snap up once a
              cycle, which is a flash, so "saw" here is the smooth one.)
* ``ramp``    rising: straight up over the cycle, then back to the bottom at
              once. A drop is never a flash; only rises are.
* ``square``  ``high`` for the first half, exactly ``low`` for the second.
* ``pulse``   ``high`` for the first ``duty`` of the cycle, exactly ``low`` after.

Every cycle starts at phase 0, so square and pulse open on the beat and the
smooth shapes start from the bottom on the beat.

Full black
----------
The bottom of every shape is exactly ``low`` (0.0 by default, DMX byte 0), not a
value a float's width away:

* the shape functions give exactly 0.0 at their bottom, and square and pulse
  give exactly 0.0 for their whole off part;
* a smooth shape's frame that passes the bottom since the last frame reads
  exactly ``low``. A frame rarely lands on the bottom instant, so without this a
  60 fps ramp or sine would bottom out at a few DMX bytes, never at 0;
* a level within half a DMX step of ``low`` is written as ``low``.

Spread (MA2 style)
------------------
The ordered list (from `selection_order`: selection order or the group's
stored order, never id or address) is made into slots with `build_slots`,
using ``blocks`` and ``wings`` exactly as in the chase. Slot k lags slot 0 by
``k x spread / N`` of a cycle, with N slots. The default spread is 360, so the
wave rolls once across the selection, and the last slot is one slot short of
the first one, not in step with it. Spreads above 360 roll the wave more than
once. ``groups`` (0 for off) repeats the spread every that many slots, as an
MA2 phaser's groups do: groups 2 puts every second slot in step.

Directions
----------
* ``forward``  the wave travels from the first slot to the last.
* ``reverse``  from the last slot to the first.
* ``bounce``   the phase runs forward for a cycle and then back for a cycle, so
               the wave travels out and back. Each fixture's level is continuous
               at the turn. A bounced ramp is a rise over one cycle and a fall
               over the next, with no snap.

The flash limit
---------------
The output stage counts a rise of 0.18 of full or more inside 100 ms as a flash.
It allows ``floor(hz)`` flashes per slot, per fixture and per rig in any 1.1 s,
and it holds a granted flash open for 75 ms of attack. A snap (square, pulse) is
one flash. A smooth rise that is steep enough to cross the line needs a new
grant for every 75 ms it stays over it, so a fast full-depth sine would be
eaten into by the stage long before a square of the same rate would be.

`fit_multiplier` therefore does not judge by the shape's name. It plays the
curve one fixture really outputs, and the group's swing in the rig's mean
light, through the stage's own rule, frame by frame at the engine's frame
rate. It returns the smallest of x1, x2, x4... on the cycle length at which no
rise is ever refused. A wave gentle enough never to cross the line needs no
budget at all and is never slowed.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Dict, Hashable, List, Mapping, Optional, Sequence, Tuple

from .dimmer_chase import build_slots
from .dimmer_curve_fit import fixture_curves, group_scales, light, scales_for, swing

try:  # only for building the rig curve of a large group; the pure-Python path is the same sum
    import numpy as _np
except ImportError:  # pragma: no cover
    _np = None

SHAPES = ("sine", "saw", "ramp", "square", "pulse")
_SHAPE_ALIASES = {
    "sin": "sine", "triangle": "saw", "tri": "saw", "sawtooth": "saw", "ramp_up": "ramp",
    "ramp+": "ramp", "rising": "ramp", "pwm": "pulse",
}
SMOOTH_SHAPES = ("sine", "saw", "ramp")
WAVE_DIRECTIONS = ("forward", "reverse", "bounce")
# Beats per cycle. Always tied to the beat, never a fixed rate in Hz.
WAVE_SPEEDS = (0.25, 0.5, 1.0, 2.0, 4.0, 8.0)
SPREAD_DEFAULT_DEG = 360.0
SPREAD_MAX_DEG = 3600.0
DUTY_DEFAULT = 0.25
DUTY_MIN = 0.05
DUTY_MAX = 0.95
GROUPS_MAX = 64
MULTIPLIER_MAX = 64

# The output stage's flash rule (services/dmx/output_stage.py), and the engine's
# frame rate, which sets how far back the stage looks (one frame before its
# window).
STAGE_FLASH_RISE = 0.18
STAGE_FLASH_WINDOW_S = 0.100
STAGE_FLASH_ATTACK_S = 0.075
ENGINE_FPS = 60.0
# A level within half a DMX step of low is written as low.
HALF_BYTE = 0.5 / 255.0
# Samples of the curve per cycle for the flash fit.
_GRID = 512
# A run of the fit never plays more than this many frames of one curve.
_MAX_SIM_FRAMES = 6000
_EPS = 1e-9
# A square or pulse reset is checked by playing each distinct phase through the
# stage's rule; past this many it is refused instead (D6).
RESET_SIM_MAX = 16


def _count(values) -> Dict[float, int]:
    out: Dict[float, int] = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return out


def normalise_shape(shape: Optional[str]) -> str:
    key = str(shape or "sine").strip().lower()
    key = _SHAPE_ALIASES.get(key, key)
    if key not in SHAPES:
        raise ValueError(f"unknown wave shape {shape!r}; expected one of {', '.join(SHAPES)}")
    return key


def normalise_cycle(cycle) -> float:
    """Beats per cycle, one of WAVE_SPEEDS. Takes 0.25 or "1/4"."""
    try:
        if isinstance(cycle, str) and "/" in cycle:
            top, bottom = cycle.split("/", 1)
            value = float(top) / float(bottom)
        else:
            value = float(cycle)
    except (TypeError, ValueError, ZeroDivisionError):
        value = float("nan")
    for allowed in WAVE_SPEEDS:
        if abs(value - allowed) < 1e-6:
            return allowed
    raise ValueError(f"wave speed {cycle!r} is not one of {', '.join(str(s) for s in WAVE_SPEEDS)} beats per cycle")


def shape_value(shape: str, p: float, duty: float = DUTY_DEFAULT) -> float:
    """The shape at phase `p` (0 <= p < 1, or exactly 1), from 0.0 at its bottom to 1.0."""
    if shape == "sine":
        return 0.5 - 0.5 * math.cos(2.0 * math.pi * p)
    if shape == "saw":
        return 2.0 * p if p < 0.5 else 2.0 - 2.0 * p
    if shape == "ramp":
        return p
    if shape == "square":
        return 1.0 if p < 0.5 else 0.0
    if shape == "pulse":
        return 1.0 if p < duty else 0.0
    raise ValueError(shape)


def peak_phase(shape: str, duty: float = DUTY_DEFAULT) -> float:
    """Where in its cycle a shape is brightest: the middle of its lit part (D10 puts it on a head's top)."""
    if shape == "ramp":
        return 1.0 - 1.0 / 64.0   # just before the drop back to the bottom
    if shape == "square":
        return 0.25
    if shape == "pulse":
        return min(DUTY_MAX, max(DUTY_MIN, float(duty))) / 2.0
    return 0.5                    # sine and saw peak halfway


def stage_passes(curve: Callable[[float], float], seconds: float, allowed: int, window: float,
                 warm_s: float, fps: float = ENGINE_FPS) -> bool:
    """Would the output stage let this light curve through untouched?

    The stage's per-slot rule in one column: a frame that rises more than
    STAGE_FLASH_RISE over the lowest level since one frame before the last
    100 ms is a flash, unless it continues a granted one (still rising within
    its 75 ms of attack). Each needs one of `allowed` grants per `window`.
    Denials in the first `warm_s` (while the budget fills as it would have
    in steady state) are not counted.
    """
    dt = 1.0 / fps
    frames = min(_MAX_SIM_FRAMES, int(math.ceil(seconds / dt)) + 1)
    history: deque = deque()
    grants: deque = deque()
    previous = None
    rising = False
    open_until = -math.inf
    for i in range(frames):
        now = i * dt
        level = curve(now)
        if previous is not None:
            while len(history) > 1 and history[1][0] < now - STAGE_FLASH_WINDOW_S - _EPS:
                history.popleft()  # keep one frame from before the window
            floor = min(v for _, v in history)
            ceiling = max(previous, floor + STAGE_FLASH_RISE)
            want = level > ceiling + _EPS
            still = rising and now <= open_until + _EPS and level >= previous
            rising = still
            if want and not still:
                while grants and grants[0] <= now - window + _EPS:
                    grants.popleft()
                if allowed > 0 and len(grants) < allowed:
                    grants.append(now)
                    rising = True
                    open_until = now + STAGE_FLASH_ATTACK_S
                elif now >= warm_s:
                    return False
        history.append((now, level))
        previous = level
    return True


@dataclass
class WavePattern:
    """A wave's shape, slots and phase offsets, built once per configuration."""

    order: List[Hashable]
    shape: str = "sine"
    duty: float = DUTY_DEFAULT
    spread_deg: float = SPREAD_DEFAULT_DEG
    groups: int = 0
    blocks: int = 1
    wings: int = 1
    direction: str = "forward"
    slots: List[Tuple[Hashable, ...]] = field(default_factory=list)
    # D10: each fixture's lag in cycles, given rather than spread. A wave
    # linked to a movement takes its phases from the heads' own; spread,
    # groups, blocks, wings and the direction are then not used.
    fixture_offsets: Optional[Dict[Hashable, float]] = None

    def __post_init__(self) -> None:
        self.duty = min(DUTY_MAX, max(DUTY_MIN, float(self.duty)))
        self.slot_offsets: List[float] = []
        if self.fixture_offsets is not None:
            self.direction = "forward"
            self.slots = [(fid,) for fid in self.order]
            self.slot_offsets = [max(0.0, float(self.fixture_offsets.get(fid, 0.0))) for fid in self.order]
        else:
            self.slots = build_slots(self.order, self.blocks, self.wings)
        n = len(self.slots)
        groups = int(self.groups)
        cycles = float(self.spread_deg) / 360.0
        for k in range(n if self.fixture_offsets is None else 0):
            index = (n - 1 - k) if self.direction == "reverse" else k
            if groups > 1:
                index, size = index % groups, min(groups, n)
            else:
                size = n
            self.slot_offsets.append(index * cycles / size if size else 0.0)
        self.ids: List[Hashable] = []
        self.offsets: List[float] = []
        for slot, offset in zip(self.slots, self.slot_offsets):
            for fid in slot:
                self.ids.append(fid)
                self.offsets.append(offset)
        self.bounce = self.direction == "bounce"
        self.smooth = self.shape in SMOOTH_SHAPES
        # Cycles between two bottoms of one fixture: a bounced ramp is at the
        # bottom only every second cycle, every other smooth shape every cycle.
        self.bottom_every = 2 if (self.bounce and self.shape == "ramp") else 1
        self._curve: Optional[List[float]] = None
        self._rig: Optional[List[float]] = None
        self._fit_cache: Dict[Tuple, bool] = {}
        self._curved_cache: Dict[Tuple, List[float]] = {}

    @property
    def period(self) -> int:
        """Cycles before one fixture's levels repeat."""
        return 2 if self.bounce else 1

    def phase(self, u: float) -> float:
        """Where in the shape a fixture `u` cycles into its run is."""
        if self.bounce:
            m = u % 2.0
            return m if m < 1.0 else 2.0 - m
        return u % 1.0

    def value(self, u: float) -> float:
        return shape_value(self.shape, self.phase(u), self.duty)

    def levels(self, x: Optional[float], x_prev: Optional[float] = None,
               high: float = 1.0, low: float = 0.0) -> Dict[Hashable, float]:
        """Every fixture's level at cycle position `x`; `x_prev` is the last frame's.

        None, or before a fixture's own first cycle starts, reads exactly `low`.
        """
        out: Dict[Hashable, float] = {}
        span = high - low
        every = self.bottom_every
        for fid, offset in zip(self.ids, self.offsets):
            if x is None:
                out[fid] = low
                continue
            u = x - offset
            if u < -_EPS:
                out[fid] = low
                continue
            u = max(0.0, u)
            if self.smooth and x_prev is not None and \
                    math.floor((u + _EPS) / every) > math.floor((x_prev - offset + _EPS) / every):
                out[fid] = low  # passed the bottom since the last frame
                continue
            v = self.value(u)
            out[fid] = low if span * v < HALF_BYTE else low + span * v
        return out

    def slot_phase_deg(self) -> List[float]:
        """Each slot's lag behind the first, in degrees of a cycle."""
        return [round(offset * 360.0, 3) for offset in self.slot_offsets]

    # --- the flash budget ---------------------------------------------------

    def _fixture_curve(self) -> List[float]:
        """One fixture's shape over a period, sampled _GRID times a cycle."""
        if self._curve is None:
            size = _GRID * self.period
            self._curve = [self.value(j / _GRID) for j in range(size)]
        return self._curve

    def _rig_curve(self) -> List[float]:
        """The sum of the group's shapes over a period: its part of the rig's light."""
        if self._rig is None:
            base = self._fixture_curve()
            size = len(base)
            weights: Dict[int, int] = {}
            for slot, offset in zip(self.slots, self.slot_offsets):
                shift = int(round(offset * _GRID)) % size
                weights[shift] = weights.get(shift, 0) + len(slot)
            if _np is not None:
                arr = _np.asarray(base, dtype=float)
                total = _np.zeros(size)
                for shift, weight in weights.items():
                    total += weight * _np.roll(arr, shift)
                self._rig = total.tolist()
            else:
                total = [0.0] * size
                for shift, weight in weights.items():
                    for j in range(size):
                        total[j] += weight * base[(j - shift) % size]
                self._rig = total
        return self._rig

    def _passes(self, samples: List[float], scale: float, cycle_s: float, allowed: int, window: float,
                laps: int = 1) -> bool:
        """`laps`: steady periods played after the warm-up (D9b's curved fits play two: a
        flash refused while the budget warms spends no grant, so one period can look under
        budget when the next is not)."""
        size = len(samples)
        period_s = cycle_s * self.period
        warm = window + 0.25
        # Two frame alignments: the stage sees whatever frames the clock lands on.
        for start in (0.0, 0.5 / ENGINE_FPS):
            def curve(t: float, start=start) -> float:
                return scale * samples[int(((t + start) / cycle_s) * _GRID) % size]
            if not stage_passes(curve, warm + laps * max(period_s, window) + 2.0 / ENGINE_FPS, allowed, window, warm):
                return False
        return True

    # --- D9b: the same fit on the light each fixture's curve really sends ------

    def _curved_curve(self, curve: Optional[str], scale: float, high: float, low: float) -> List[float]:
        """One fixture's light over a period on `curve` at master `scale`, less its light at `low`."""
        key = ("fixture", curve, round(scale, 4), round(high, 6), round(low, 6))
        cached = self._curved_cache.get(key)
        if cached is None:
            span = high - low
            base = light(curve, low, scale)
            cached = [light(curve, low + span * v, scale) - base for v in self._fixture_curve()]
            self._remember(key, cached)
        return cached

    def _curved_rig(self, cmap: Tuple[Optional[str], ...], scale: float, high: float, low: float) -> List[float]:
        """The group's summed light over a period, each fixture on its own curve."""
        key = ("rig", cmap, round(scale, 4), round(high, 6), round(low, 6))
        cached = self._curved_cache.get(key)
        if cached is None:
            size = _GRID * self.period
            weights: Dict[Tuple[int, Optional[str]], int] = {}
            for offset, curve in zip(self.offsets, cmap):
                shift = int(round(offset * _GRID)) % size
                weights[(shift, curve)] = weights.get((shift, curve), 0) + 1
            if _np is not None:
                total = _np.zeros(size)
                for (shift, curve), weight in weights.items():
                    total += weight * _np.roll(_np.asarray(self._curved_curve(curve, scale, high, low)), shift)
                cached = total.tolist()
            else:
                cached = [0.0] * size
                for (shift, curve), weight in weights.items():
                    base = self._curved_curve(curve, scale, high, low)
                    for j in range(size):
                        cached[j] += weight * base[(j - shift) % size]
            self._remember(key, cached)
        return cached

    def _remember(self, key: Tuple, value: List[float]) -> None:
        if len(self._curved_cache) > 64:
            self._curved_cache.clear()
        self._curved_cache[key] = value

    def _curved_fits(self, cmap: Tuple[Optional[str], ...], cycle_s: float, allowed: int, window: float,
                     high: float, low: float, rig_size: int) -> bool:
        """`fits` on curved fixtures: every curve in the group, at every scale it needs, and the rig's sum."""
        distinct = sorted(set(cmap), key=lambda c: c or "")
        worst = max(swing(c, high, low, m) for c in distinct for m in scales_for(c))
        if worst < STAGE_FLASH_RISE:
            return True
        if not self.smooth and allowed <= 0:
            return False  # a snap over the line with no budget never passes
        for curve in distinct:
            for scale in scales_for(curve):
                if swing(curve, high, low, scale) < STAGE_FLASH_RISE:
                    continue
                if not self._passes(self._curved_curve(curve, scale, high, low), 1.0, cycle_s, allowed, window,
                                    laps=2):
                    return False
        units = max(int(rig_size), len(self.ids), 1)
        for scale in group_scales(cmap):
            if sum(swing(c, high, low, scale) for c in cmap) / units < STAGE_FLASH_RISE:
                continue
            if not self._passes(self._curved_rig(cmap, scale, high, low), 1.0 / units, cycle_s, allowed, window,
                                laps=2):
                return False
        return True

    def fits(self, cycle_s: float, allowed: int, window: float, high: float, low: float,
             rig_size: int, curves: Optional[Mapping[Hashable, str]] = None) -> bool:
        """Does a cycle of `cycle_s` seconds pass the stage's flash budget untouched?

        `curves` (D9b): fixture id to its profile's dimmer curve. Fixtures on a
        non-linear curve are judged on the light the curve sends; with none,
        this is the linear fit exactly as before.
        """
        cmap = fixture_curves(self.ids, curves)
        if cmap is not None and self.ids:
            key = ("curved", round(cycle_s, 4), allowed, round(window, 4), round(high, 4), round(low, 4),
                   int(rig_size), cmap)
            if key not in self._fit_cache:
                if len(self._fit_cache) > 256:
                    self._fit_cache.clear()
                self._fit_cache[key] = self._curved_fits(cmap, cycle_s, allowed, window, high, low, rig_size)
            return self._fit_cache[key]
        span = max(0.0, high - low)
        if span < STAGE_FLASH_RISE or not self.ids:
            return True
        key = (round(cycle_s, 4), allowed, round(window, 4), round(span, 4), int(rig_size))
        if key in self._fit_cache:
            return self._fit_cache[key]
        if not self.smooth and allowed <= 0:
            ok = False  # a full snap with no budget never passes
        else:
            ok = self._passes(self._fixture_curve(), span, cycle_s, allowed, window)
            units = max(int(rig_size), len(self.ids), 1)
            if ok and span * len(self.ids) / units >= STAGE_FLASH_RISE:
                ok = self._passes(self._rig_curve(), span / units, cycle_s, allowed, window)
        if len(self._fit_cache) > 256:
            self._fit_cache.clear()
        self._fit_cache[key] = ok
        return ok

    def reset_fits(self, x_from: float, x_to: float, cycle_s: float, allowed: int, window: float,
                   high: float, low: float, rig_size: int, headroom: float = 0.95,
                   curves: Optional[Mapping[Hashable, str]] = None) -> bool:
        """May the wave jump from cycle position `x_from` to `x_to` (a phase reset, D6)?

        Each side of the jump on its own is the wave `fits` passed; only the
        join can add a flash.

        * A smooth shape (sine, saw, ramp) never jumps up: a swell that snaps
          is not a reset, it is a mistake. Every fixture must land no higher
          than it was (a jump through the bottom reads exactly `low` on the
          frame, as any bottom does), and the wave must be gentle enough that
          its own rises need no flash at all, so landing early on a rise can
          spend nothing.
        * A square or pulse may switch on at the line: that is the restart. Its
          spliced curve is played through the stage's own rule (`stage_passes`),
          per distinct phase and for the group's share of the rig, as `fits`
          plays the steady one. More than RESET_SIM_MAX distinct phases is
          refused rather than timed: the reset waits for a line where it
          costs nothing.

        `curves` (D9b): as for `fits`. A curve never changes which way a
        level moves, so only the flash rule's side of the join changes.
        """
        cmap = fixture_curves(self.ids, curves)
        if cmap is not None and self.ids:
            return self._curved_reset_fits(cmap, x_from, x_to, cycle_s, allowed, window, high, low,
                                           rig_size, headroom)
        span = max(0.0, high - low)
        if span < STAGE_FLASH_RISE or not self.ids:
            return True
        every = self.bottom_every
        rises = False
        for offset in set(self.offsets):
            a, b = x_from - offset, x_to - offset
            before = self.value(a) if a >= 0.0 else 0.0
            if b < -_EPS:
                after = 0.0
            elif self.smooth and math.floor((b + _EPS) / every) > math.floor((max(a, 0.0) + _EPS) / every):
                after = 0.0  # through the bottom
            else:
                after = self.value(max(0.0, b))
            if span * (after - before) > HALF_BYTE:
                rises = True
                if self.smooth:
                    return False
        if self.smooth:
            return self.fits(cycle_s * headroom, 0, window, high, low, rig_size)
        if not rises:
            return True
        if allowed <= 0:
            return False
        phases = sorted({round(o % self.period, 6) for o in self.offsets})
        if len(phases) > RESET_SIM_MAX:
            return False
        step_s = cycle_s * headroom
        warm = window + 0.25
        join = warm + 2.0 / ENGINE_FPS
        # Only the window after the join can hold a flash the join added;
        # past it the run is the steady one `fits` passed.
        seconds = join + window + 2.0 / ENGINE_FPS

        def spliced(offset: float, start: float) -> Callable[[float], float]:
            def curve(t: float) -> float:
                t = t + start - join
                u = (x_from + t / step_s if t < 0.0 else x_to + t / step_s) - offset
                return 0.0 if u < 0.0 else span * self.value(u)
            return curve

        for start in (0.0, 0.5 / ENGINE_FPS):
            for offset in phases:
                if not stage_passes(spliced(offset, start), seconds, allowed, window, warm):
                    return False
            units = max(int(rig_size), len(self.ids), 1)
            if span * len(self.ids) / units >= STAGE_FLASH_RISE:
                curves = [(spliced(o, start), n) for o, n in _count(self.offsets).items()]
                rig = lambda t, curves=curves: sum(c(t) * n for c, n in curves) / units  # noqa: E731
                if not stage_passes(rig, seconds, allowed, window, warm):
                    return False
        return True

    def _curved_reset_fits(self, cmap: Tuple[Optional[str], ...], x_from: float, x_to: float, cycle_s: float,
                           allowed: int, window: float, high: float, low: float, rig_size: int,
                           headroom: float) -> bool:
        """`reset_fits` on curved fixtures: the same join, judged on each fixture's curved light."""
        distinct = sorted(set(cmap), key=lambda c: c or "")
        if max(swing(c, high, low, m) for c in distinct for m in scales_for(c)) < STAGE_FLASH_RISE:
            return True
        span = max(0.0, high - low)
        every = self.bottom_every
        rises = False
        for offset in set(self.offsets):
            a, b = x_from - offset, x_to - offset
            before = self.value(a) if a >= 0.0 else 0.0
            if b < -_EPS:
                after = 0.0
            elif self.smooth and math.floor((b + _EPS) / every) > math.floor((max(a, 0.0) + _EPS) / every):
                after = 0.0  # through the bottom
            else:
                after = self.value(max(0.0, b))
            if span * (after - before) > HALF_BYTE:
                rises = True
                if self.smooth:
                    return False
        if self.smooth:
            return self.fits(cycle_s * headroom, 0, window, high, low, rig_size,
                             curves=dict(zip(self.ids, cmap)))
        if not rises:
            return True
        if allowed <= 0:
            return False
        combos = sorted({(round(o % self.period, 6), c) for o, c in zip(self.offsets, cmap)},
                        key=lambda oc: (oc[0], oc[1] or ""))
        if len(combos) > RESET_SIM_MAX:
            return False
        step_s = cycle_s * headroom
        warm = window + 0.25
        join = warm + 2.0 / ENGINE_FPS
        seconds = join + window + 2.0 / ENGINE_FPS

        def spliced(offset: float, curve: Optional[str], scale: float, start: float) -> Callable[[float], float]:
            base = light(curve, low, scale)

            def lit(t: float) -> float:
                t = t + start - join
                u = (x_from + t / step_s if t < 0.0 else x_to + t / step_s) - offset
                return 0.0 if u < 0.0 else light(curve, low + span * self.value(u), scale) - base
            return lit

        units = max(int(rig_size), len(self.ids), 1)
        counts = _count(zip(self.offsets, cmap))
        for start in (0.0, 0.5 / ENGINE_FPS):
            for offset, curve in combos:
                for scale in scales_for(curve):
                    if swing(curve, high, low, scale) < STAGE_FLASH_RISE:
                        continue
                    if not stage_passes(spliced(offset, curve, scale, start), seconds, allowed, window, warm):
                        return False
            for scale in group_scales(cmap):
                if sum(swing(c, high, low, scale) for c in cmap) / units < STAGE_FLASH_RISE:
                    continue
                parts = [(spliced(o, c, scale, start), n) for (o, c), n in counts.items()]
                rig = lambda t, parts=parts: sum(p(t) * n for p, n in parts) / units  # noqa: E731
                if not stage_passes(rig, seconds, allowed, window, warm):
                    return False
        return True

    def fit_multiplier(self, cycle_beats: float, bpm: float, allowed: int, window: float,
                       high: float = 1.0, low: float = 0.0, rig_size: int = 0,
                       headroom: float = 0.95, curves: Optional[Mapping[Hashable, str]] = None) -> Optional[int]:
        """The smallest of 1, 2, 4... times `cycle_beats` that fits the budget. None if none does."""
        beat_s = 60.0 / max(1.0, bpm if math.isfinite(bpm) else 120.0)
        multiplier = 1
        while multiplier <= MULTIPLIER_MAX:
            if self.fits(cycle_beats * multiplier * beat_s * headroom, allowed, window, high, low, rig_size,
                         curves=curves):
                return multiplier
            multiplier *= 2
        return None
