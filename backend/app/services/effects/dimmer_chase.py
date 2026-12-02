"""
Intensity chases through the selection order (D3)
=================================================

The pattern half of the group dimmer's ``chase`` effect: which fixtures are
lit at a given step position, and how fast the chase may step before the
output stage's flash limit would start slowing it. Nothing here keeps time or
touches the engine; `group_dimmer` owns the beat clock and calls in here.

Slots
-----
The chase walks the group's ordered list (from `selection_order`: the order
the operator selected the fixtures in, or the group's stored order, never id
or DMX address). Two settings turn that list into *slots*, the things that
light one at a time:

* ``blocks``  adjacent fixtures that act as one: blocks 2 on 1-2-3-4-5-6
              gives the slots (1 2) (3 4) (5 6).
* ``wings``   the list is cut into this many equal parts that run together,
              every second one mirrored, MA style. Wings 2 on 1..8 gives the
              slots (1 8) (2 7) (3 6) (4 5): a forward chase runs from both
              ends to the middle.

Blocks are formed first, then the blocks are split into wings.

Directions
----------
The *head* is the slot (or slots) that lights on a step:

* ``forward``     slot 1, 2, ... N, then 1 again.
* ``reverse``     N ... 1.
* ``bounce``      1 ... N ... 2, so neither end lights twice in a row.
* ``centre_out``  the middle slot (or middle pair), then the pair around it,
                  and so on to the ends. Each step lights a ring.
* ``random``      a fixed permutation of the slots from `seed`, repeated
                  every lap. The same seed and selection always give the same
                  chase, and because it repeats, its flash spacing is known.

``width`` is how many steps a slot stays lit, so how many heads are on at
once (width 2 on a forward chase: 1+2, 2+3, 3+4...). It is clamped to the
lap length; at the full lap every slot is lit all the time.

Levels
------
A fixture is lit on step `k` when any of the last `width` heads lit its slot.
A lit fixture reads ``high``, an unlit one ``low`` (default 0.0, so the rest of
the group is exactly black). ``fade`` is the fraction of a step a change takes:
0 snaps, 0.5 crossfades over the first half of the step. A fixture that turns
on ramps up over that fraction while the one turning off ramps down over the
same time, and once the fraction is over the fixture reads exactly ``low``,
from an explicit branch, not from a ramp that gets close.

``phase_deg`` delays each slot by that much of a step behind the slot before
it (slot 1 is never delayed, so the first step still lands on the beat).

The flash limit
---------------
The output stage counts a rise of 0.18 of full or more within 100 ms as a flash. It
allows `floor(hz)` of those per slot, per fixture and per rig in any 1.1 s,
and slows any rise over that budget into a fade. A chase step is not a
whole-group flash: in a snap chase of steady width, one fixture goes dark in
the same frame the next one lights, so the rig's mean light does not move and
the rig limit never sees it. Each fixture does flash once per lap, though,
and that is the limit a fast chase on a short list runs into. Where the lit
count does change from step to step (centre-out rings of different sizes,
uneven wings, a phase offset), the group's own swing in the rig's mean light
is counted too, against the rig size the engine reports.

`fit_multiplier` finds the smallest of x1, x2, x4... on the chosen speed at
which no fixture, and not the rig, has more rises in any window than the stage
allows. It does this as D1 does for the bump: the chase slows down by doubling
and stays on the beat grid, and is never slowed into a smear by the stage. A
fade slow enough that the stage does not count it as a flash needs no slowing.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Callable, Dict, Hashable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from .dimmer_curve_fit import fixture_curves, frames_pass, group_scales, light, light_array, scales_for, swing

DIRECTIONS = ("forward", "reverse", "bounce", "centre_out", "random")
_DIRECTION_ALIASES = {
    "center_out": "centre_out", "centre-out": "centre_out", "center-out": "centre_out",
    "backward": "reverse", "backwards": "reverse", "ping_pong": "bounce", "pingpong": "bounce",
    "ping-pong": "bounce", "shuffle": "random",
}
# Beats per step. Always tied to the beat, never a fixed rate in Hz.
SPEEDS = (0.25, 0.5, 1.0, 2.0, 4.0)
WIDTH_MAX = 64
BLOCKS_MAX = 64
WINGS_MAX = 16
PHASE_MAX_DEG = 360.0

# The stage's flash test (services/dmx/output_stage.py): FLASH_FREE_RISE 0.18
# in FLASH_WINDOW_S. A little under, so a rise near the line counts.
FLASH_RISE = 0.15
STAGE_FLASH_WINDOW_S = 0.100
MULTIPLIER_MAX = 64
# Points along a curve where a bent fade's steepest 100 ms is looked for (D9b).
_RISE_SAMPLES = 32
# A curved fade is checked across its tempo headroom in steps of this size (D9b).
_BAND_STEP = 0.005

_EPS = 1e-9


def normalise_direction(direction: Optional[str]) -> str:
    key = str(direction or "forward").strip().lower()
    key = _DIRECTION_ALIASES.get(key, key)
    if key not in DIRECTIONS:
        raise ValueError(f"unknown chase direction {direction!r}; expected one of {', '.join(DIRECTIONS)}")
    return key


def normalise_speed(speed) -> float:
    """Beats per step, one of SPEEDS. Takes 0.25 or "1/4"."""
    try:
        if isinstance(speed, str) and "/" in speed:
            top, bottom = speed.split("/", 1)
            value = float(top) / float(bottom)
        else:
            value = float(speed)
    except (TypeError, ValueError, ZeroDivisionError):
        value = float("nan")
    for allowed in SPEEDS:
        if abs(value - allowed) < 1e-6:
            return allowed
    raise ValueError(f"chase speed {speed!r} is not one of {', '.join(str(s) for s in SPEEDS)} beats per step")


def build_slots(order: Sequence[Hashable], blocks: int = 1, wings: int = 1) -> List[Tuple[Hashable, ...]]:
    """The ordered fixtures grouped into blocks, then mirrored into wings. One tuple per slot."""
    ids = list(order)
    if not ids:
        return []
    blocks = max(1, min(int(blocks), len(ids)))
    units = [tuple(ids[i:i + blocks]) for i in range(0, len(ids), blocks)]
    wings = max(1, min(int(wings), len(units)))
    # Equal parts as near as can be: the earlier wings take the spare units.
    size, spare = divmod(len(units), wings)
    parts, start = [], 0
    for w in range(wings):
        end = start + size + (1 if w < spare else 0)
        part, start = units[start:end], end
        parts.append(part[::-1] if w % 2 else part)  # every second wing mirrored
    slots = []
    for k in range(max(len(p) for p in parts)):
        slot: Tuple[Hashable, ...] = ()
        for part in parts:
            if k < len(part):
                slot += part[k]
        slots.append(slot)
    return slots


def head_sequence(direction: str, n_slots: int, seed: int = 0) -> List[Tuple[int, ...]]:
    """One lap of heads: the slot indices lit on each step."""
    n = int(n_slots)
    if n <= 0:
        return []
    if direction == "reverse":
        return [(k,) for k in reversed(range(n))]
    if direction == "bounce":
        if n <= 2:
            return [(k,) for k in range(n)]
        return [(k,) for k in range(n)] + [(k,) for k in range(n - 2, 0, -1)]
    if direction == "centre_out":
        middle = (n - 1) / 2.0
        rings: Dict[int, List[int]] = {}
        for k in range(n):
            rings.setdefault(int(abs(k - middle) + _EPS), []).append(k)
        return [tuple(rings[r]) for r in sorted(rings)]
    if direction == "random":
        perm = list(range(n))
        random.Random(int(seed)).shuffle(perm)
        return [(k,) for k in perm]
    return [(k,) for k in range(n)]


def _min_span(times: Sequence[float], count: int, period: float) -> float:
    """Shortest stretch holding `count` of these cyclic event times (inf if none)."""
    if count <= 1:
        return 0.0 if times else math.inf
    n = len(times)
    if n == 0:
        return math.inf
    best = math.inf
    for i in range(n):
        j = i + count - 1
        span = times[j % n] + period * (j // n) - times[i]
        if span < best:
            best = span
    return best


@dataclass
class ChasePattern:
    """A chase's slots, heads and envelope, built once per configuration."""

    order: List[Hashable]
    direction: str = "forward"
    width: int = 1
    fade: float = 0.0
    blocks: int = 1
    wings: int = 1
    phase_deg: float = 0.0
    seed: int = 0
    slots: List[Tuple[Hashable, ...]] = field(default_factory=list)
    heads: List[Tuple[int, ...]] = field(default_factory=list)
    # D10: the steps, given rather than built from blocks and wings. A chase
    # linked to a movement steps through the heads in the order they reach
    # the top of the wave, heads at the same phase sharing a step.
    explicit_slots: Optional[List[Tuple[Hashable, ...]]] = None

    def __post_init__(self) -> None:
        if self.explicit_slots is not None:
            self.slots = [tuple(slot) for slot in self.explicit_slots if slot]
        else:
            self.slots = build_slots(self.order, self.blocks, self.wings)
        self.heads = head_sequence(self.direction, len(self.slots), self.seed)
        period = len(self.heads)
        self.width = max(1, min(int(self.width), max(1, period)))
        self.fade = min(1.0, max(0.0, float(self.fade)))
        self.ids: List[Hashable] = []
        slot_index: List[int] = []
        for s, slot in enumerate(self.slots):
            for fid in slot:
                self.ids.append(fid)
                slot_index.append(s)
        step_delay = float(self.phase_deg) / 360.0
        self.offsets: List[float] = [s * step_delay for s in slot_index]
        # on[f][p]: fixture f's slot is a head on lap step p.
        on = [[slot_index[f] in head for head in self.heads] for f in range(len(self.ids))]
        self._on = on
        # Lit in steady state (every one of the last `width` heads exists):
        # step p is lit if any of steps p-width+1..p is a head. Marked forward
        # from each head, so a wide chase on a big rig stays cheap to build.
        steady = []
        for row in on:
            lit = [False] * period
            for m, is_head in enumerate(row):
                if is_head:
                    for j in range(self.width):
                        lit[(m + j) % period] = True
            steady.append(lit)
        self._steady = steady
        self._span_cache: Dict[Tuple[str, int], float] = {}
        self._curved_fit_cache: Dict[Tuple, bool] = {}
        self._layout_cache: Dict[Tuple, Dict] = {}

    @property
    def period(self) -> int:
        return len(self.heads)

    def lit(self, f: int, k: int) -> bool:
        """Is fixture index `f` lit on step `k` (0 is the first step of the run)?"""
        if k < 0 or not self.heads:
            return False
        period = self.period
        if k >= self.width - 1:
            return self._steady[f][k % period]
        row = self._on[f]
        return any(row[m % period] for m in range(0, k + 1))

    def levels(self, x: Optional[float], high: float = 1.0, low: float = 0.0) -> Dict[Hashable, float]:
        """Every fixture's level at step position `x` (None or negative: before the first step)."""
        out: Dict[Hashable, float] = {}
        fade = self.fade
        span = high - low
        for f, fid in enumerate(self.ids):
            if x is None:
                out[fid] = low
                continue
            xf = x - self.offsets[f]
            if xf < -_EPS:
                out[fid] = low
                continue
            k = int(math.floor(xf + _EPS))
            frac = max(0.0, xf - k)
            # A ramp that is all but done is done, so the end of the fade is
            # exactly high or exactly low, never a float's width away.
            fading = fade > 0.0 and frac < fade * (1.0 - 1e-9)
            if self.lit(f, k):
                if fading and not self.lit(f, k - 1):
                    out[fid] = low + span * (frac / fade)
                else:
                    out[fid] = high
            elif fading and self.lit(f, k - 1):
                out[fid] = high - span * (frac / fade)
            else:
                out[fid] = low  # outside the fade window: exactly low
        return out

    def lit_at(self, x: Optional[float]) -> List[Hashable]:
        """The fixtures lit (past any fade) at step position `x`, in slot order."""
        if x is None:
            return []
        out = []
        for f, fid in enumerate(self.ids):
            xf = x - self.offsets[f]
            if xf >= -_EPS and self.lit(f, int(math.floor(xf + _EPS))):
                out.append(fid)
        return out

    # --- the flash budget ---------------------------------------------------

    def _fixture_rises(self, f: int) -> List[float]:
        row = self._steady[f]
        period = self.period
        return [float(p) for p in range(period) if row[p] and not row[p - 1]]

    def fixture_span(self, allowed: int) -> float:
        """G: the fewest steps that hold `allowed + 1` rises of any one fixture."""
        key = ("fixture", allowed)
        if key not in self._span_cache:
            best = math.inf
            for f in range(len(self.ids)):
                best = min(best, _min_span(self._fixture_rises(f), allowed + 1, self.period))
            self._span_cache[key] = best
        return self._span_cache[key]

    def rig_swings(self) -> List[Tuple[float, int]]:
        """(time in steps within a lap, net fixtures lit) where the lit count goes up."""
        period = self.period
        if not period:
            return []
        net: Dict[float, int] = {}
        for f in range(len(self.ids)):
            row = self._steady[f]
            for p in range(period):
                change = (1 if row[p] and not row[p - 1] else -1 if row[p - 1] and not row[p] else 0)
                if change:
                    t = round((p + self.offsets[f]) % period, 6)
                    net[t] = net.get(t, 0) + change
        return sorted((t, n) for t, n in net.items() if n > 0)

    def rig_span(self, allowed: int, min_net: int) -> float:
        key = (f"rig{min_net}", allowed)
        if key not in self._span_cache:
            times = [t for t, n in self.rig_swings() if n >= min_net]
            self._span_cache[key] = _min_span(times, allowed + 1, self.period)
        return self._span_cache[key]

    # --- D9b: the fit on the light each fixture's curve really sends ----------

    def _curved_rise(self, cmap: Tuple[Optional[str], ...], step_s: float, high: float, low: float) -> float:
        """The largest rise one fixture's change makes inside the stage's window, on any curve and scale in use.

        A snap is the whole curved swing. A fade is a straight ramp in level,
        which a curve bends: its steepest 100 ms is found by sliding a window
        of the ramp's width along the curve.
        """
        span = max(0.0, high - low)
        part = span
        if self.fade > 0.0 and step_s > 0.0:
            part = span * min(1.0, STAGE_FLASH_WINDOW_S / (self.fade * step_s))
        worst = 0.0
        for curve in set(cmap):
            for scale in scales_for(curve):
                if part >= span - _EPS:
                    worst = max(worst, swing(curve, high, low, scale))
                    continue
                for i in range(_RISE_SAMPLES + 1):
                    x = low + (span - part) * i / _RISE_SAMPLES
                    worst = max(worst, light(curve, x + part, scale) - light(curve, x, scale))
        return worst

    def _step_states(self, row, xf):
        """Per frame at step positions `xf` (numpy): (lit, rising, falling, fade fraction or -1)."""
        period = self.period
        k = np.floor(xf + _EPS).astype(np.int64)
        frac = np.maximum(0.0, xf - k)
        now = row[k % period]
        before = row[(k - 1) % period]
        if self.fade > 0.0:
            fading = frac < self.fade * (1.0 - 1e-9)
            ramp = np.where(fading, frac / self.fade, -1.0)
        else:
            ramp = np.full(xf.shape, -1.0)
        return now, before, ramp

    def _fade_layout(self, cmap: Tuple[Optional[str], ...]) -> Dict:
        """What `_fade_passes` needs that depends only on the pattern and its curves, built once."""
        cached = self._layout_cache.get(cmap)
        if cached is not None:
            return cached
        period = self.period
        shapes, seen = [], set()
        sets: Dict[Tuple, int] = {}
        counts: Dict[Optional[str], int] = {}
        rise_times: List[float] = []
        for f, curve in enumerate(cmap):
            row = self._steady[f]
            counts[curve] = counts.get(curve, 0) + 1
            key = (round(self.offsets[f], 9), curve, tuple(row))
            sets[key] = sets.get(key, 0) + 1
            starts = [p for p in range(period) if row[p] and not row[p - 1]]
            rise_times.extend((p + self.offsets[f]) % period for p in starts)
            if not starts:
                continue  # never rises
            first = starts[0]
            shape = (tuple(row[first:] + row[:first]), curve)
            if shape not in seen:
                seen.add(shape)
                shapes.append((np.asarray(row, dtype=bool), first, curve))
        layout = {"shapes": shapes, "sets": sets, "curves": counts,
                  "rise_times": np.sort(np.asarray(rise_times, dtype=float))}
        if len(self._layout_cache) > 8:
            self._layout_cache.clear()
        self._layout_cache[cmap] = layout
        return layout

    def _fade_passes(self, cmap: Tuple[Optional[str], ...], step_s: float, allowed: int, window: float,
                     high: float, low: float, units: int, headroom: float, rig: bool = True) -> bool:
        """A faded chase on curved fixtures, played through the stage's own rule.

        A bent ramp can stay over the stage's line for longer than one granted
        attack, which a count of rises cannot see, and a crossfade on a curve
        no longer sums flat (x^2 + (1 - x)^2 dips to a half), so the rig's mean
        light can swing every step. So each fixture's lap, and the group's
        summed light, is played frame by frame, as the wave's fit does.
        """
        from .dimmer_wave import ENGINE_FPS, STAGE_FLASH_RISE  # the wave module imports this one

        step = step_s * headroom
        if step <= 0.0 or not self.ids:
            return True
        period = self.period
        lap_s = period * step
        warm = window + 0.25
        # Two steady laps after the warm-up: a flash refused while the budget
        # warms spends no grant, so one lap alone can look under budget when
        # the lap after it is not.
        seconds = warm + 2.0 * max(lap_s, window) + 2.0 / ENGINE_FPS
        times = np.arange(int(math.ceil(seconds * ENGINE_FPS)) + 1) / ENGINE_FPS
        span = high - low
        layout = self._fade_layout(cmap)

        def levels(now, before, ramp):
            up = np.where(ramp >= 0.0, low + span * np.maximum(ramp, 0.0), high)
            down = np.where(ramp >= 0.0, high - span * np.maximum(ramp, 0.0), low)
            return np.where(now, np.where(before, high, up), np.where(before, down, low))

        # One run per distinct lap shape and curve: a forward chase's fixtures
        # all make the same lap, shifted, so they share one.
        for row, first, curve in layout["shapes"]:
            for start in (0.0, 0.5 / ENGINE_FPS):
                level = levels(*self._step_states(row, first + (times + start) / step))
                for scale in scales_for(curve):
                    if not frames_pass(light_array(curve, level, scale), allowed, window, warm, ENGINE_FPS):
                        return False
        if not rig:
            return True
        scales = [s for s in group_scales(cmap)
                  if sum(swing(c, high, low, s) * n for c, n in layout["curves"].items()) / units >= FLASH_RISE]
        if not scales:
            return True
        # Within one look-back the group's light can rise by at most the
        # fixtures whose fade-up overlaps it, each by its largest swing:
        # falling and steady fixtures only take light away. Under the stage's
        # line, the sum can make no flash and is not played.
        reach = (STAGE_FLASH_WINDOW_S + 2.0 / ENGINE_FPS) / step + self.fade
        rises = layout["rise_times"]
        if rises.size:
            ends = np.concatenate((rises, rises + period))
            most = int((np.searchsorted(ends, rises + reach + 1e-9, side="right")
                        - np.arange(rises.size)).max())
        else:
            most = 0
        worst = max(swing(c, high, low, s) for c in layout["curves"] for s in scales_for(c))
        if most * worst / units <= STAGE_FLASH_RISE:
            return True
        # The group's summed light: fixtures that share an offset, a curve and
        # a lap make the same light at the same moment, so each such set is
        # worked out once and weighted by its size.
        sets = layout["sets"]
        for start in (0.0, 0.5 / ENGINE_FPS):
            x = (times + start) / step
            states = {}
            for (offset, curve, row), n in sets.items():
                states[(offset, curve, row)] = (levels(*self._step_states(np.asarray(row, dtype=bool), x - offset)), n)
            for scale in scales:
                total = np.zeros(times.shape)
                for (offset, curve, row), (level, n) in states.items():
                    total += n * light_array(curve, level, scale)
                if not frames_pass(total / units, allowed, window, warm, ENGINE_FPS):
                    return False
        return True

    def _curved_fits(self, cmap: Tuple[Optional[str], ...], step_s: float, allowed: int, window: float,
                     high: float, low: float, rig_size: int, headroom: float) -> bool:
        rise = self._curved_rise(cmap, step_s, high, low)
        if rise < FLASH_RISE:
            return True
        if allowed <= 0:
            return False
        if self.fixture_span(allowed) * step_s * headroom < window - _EPS:
            return False
        units = max(int(rig_size), len(self.ids), 1)
        min_net = max(1, int(math.ceil(FLASH_RISE * units / rise - _EPS)))
        if self.rig_span(allowed, min_net) * step_s * headroom < window - _EPS:
            return False
        if self.fade > 0.0:
            # A bent fade is not monotonic in its length: a slightly longer
            # one can stay steep past the stage's attack and need one more
            # grant. So it must pass across the whole band the headroom stands
            # for, not only at its fast end. Frames quantise the fade, so the
            # band is walked finely (0.5% steps).
            # The group's sum (many arrays on a big rig with phase offsets) is
            # checked at the ends and the middle of the band; each fixture's
            # lap (few, cheap) at every point of it.
            count = max(1, int(math.ceil((1.0 - headroom) / _BAND_STEP - 1e-9)))
            for i in range(count + 1):
                h = headroom + (1.0 - headroom) * i / count
                rig = i in (0, count, count // 2)
                if not self._fade_passes(cmap, step_s, allowed, window, high, low, units, h, rig=rig):
                    return False
        return True

    def fits(self, step_s: float, allowed: int, window: float, high: float, low: float,
             rig_size: int, headroom: float, curves: Optional[Mapping[Hashable, str]] = None) -> bool:
        """Does a step of `step_s` seconds stay inside the stage's flash budget?

        `curves` (D9b): fixture id to its profile's dimmer curve. Fixtures on a
        non-linear curve are judged on the light the curve sends; with none,
        this is the linear fit exactly as before.
        """
        cmap = fixture_curves(self.ids, curves)
        if cmap is not None:
            key = ("curved", round(step_s, 5), allowed, round(window, 4), round(high, 4), round(low, 4),
                   int(rig_size), round(headroom, 4), cmap)
            cached = self._curved_fit_cache.get(key)
            if cached is None:
                if len(self._curved_fit_cache) > 256:
                    self._curved_fit_cache.clear()
                cached = self._curved_fits(cmap, step_s, allowed, window, high, low, rig_size, headroom)
                self._curved_fit_cache[key] = cached
            return cached
        rise = max(0.0, high - low)
        if self.fade > 0.0 and step_s > 0.0:
            # A ramp spread over more than the stage's window climbs only part
            # of the way inside it.
            rise *= min(1.0, STAGE_FLASH_WINDOW_S / (self.fade * step_s))
        if rise < FLASH_RISE:
            return True
        if allowed <= 0:
            return False
        if self.fixture_span(allowed) * step_s * headroom < window - _EPS:
            return False
        units = max(int(rig_size), len(self.ids), 1)
        min_net = max(1, int(math.ceil(FLASH_RISE * units / rise - _EPS)))
        return self.rig_span(allowed, min_net) * step_s * headroom >= window - _EPS

    def reset_fits(self, x_from: float, x_to: float, step_s: float, allowed: int, window: float,
                   high: float, low: float, rig_size: int, headroom: float,
                   curves: Optional[Mapping[Hashable, str]] = None) -> bool:
        """Would jumping from step position `x_from` to `x_to` stay inside the flash budget? (D6)

        A phase reset splices two runs of the chase together: the steps up to
        `x_from`, then the steps from `x_to`. Each run alone is what `fits`
        passed, so only the splice can add a flash: a fixture that lights
        again sooner than a lap would have let it. This is `fits`' own test
        (no fixture, and not the rig, has `allowed + 1` rises inside
        `window`, with the same headroom), applied to the rises of the
        spliced run within reach of the jump.

        `curves` (D9b): the rise is the curved one, as in `fits`.
        """
        cmap = fixture_curves(self.ids, curves)
        if cmap is not None:
            rise = self._curved_rise(cmap, step_s, high, low)
        else:
            rise = max(0.0, high - low)
            if self.fade > 0.0 and step_s > 0.0:
                rise *= min(1.0, STAGE_FLASH_WINDOW_S / (self.fade * step_s))
        if rise < FLASH_RISE:
            return True
        if allowed <= 0 or step_s <= 0.0 or not self.ids:
            return False
        reach = int(math.ceil(window / (step_s * headroom))) + 2
        units = max(int(rig_size), len(self.ids), 1)
        min_net = max(1, int(math.ceil(FLASH_RISE * units / rise - _EPS)))
        need = window / (step_s * headroom) - _EPS  # in steps
        net: Dict[float, int] = {}
        for f, offset in enumerate(self.offsets):
            a = x_from - offset
            b = x_to - offset
            rises: List[float] = []

            def edge(t: float, now_lit: bool, was_lit: bool) -> None:
                if now_lit == was_lit:
                    return
                if now_lit:
                    rises.append(t)
                key = round(t, 6)
                net[key] = net.get(key, 0) + (1 if now_lit else -1)

            # Before the jump: step boundaries u = k, at k - a (< 0).
            for k in range(int(math.floor(a - reach)), int(math.ceil(a - _EPS))):
                edge(k - a, self.lit(f, k), self.lit(f, k - 1))
            # The jump itself.
            before = self.lit(f, int(math.floor(a - 1e-6)))
            after = self.lit(f, int(math.floor(b + _EPS)))
            edge(0.0, after, before)
            # After it: step boundaries u = k > b, at k - b.
            for k in range(int(math.floor(b + _EPS)) + 1, int(math.floor(b + reach)) + 1):
                edge(k - b, self.lit(f, k), self.lit(f, k - 1))
            if len(rises) > allowed:
                for i in range(len(rises) - allowed):
                    if rises[i + allowed] - rises[i] < need:
                        return False
        flashes = sorted(t for t, n in net.items() if n >= min_net)
        for i in range(len(flashes) - allowed):
            if flashes[i + allowed] - flashes[i] < need:
                return False
        return True

    def fit_multiplier(self, speed_beats: float, bpm: float, allowed: int, window: float,
                       high: float = 1.0, low: float = 0.0, rig_size: int = 0,
                       headroom: float = 0.95, curves: Optional[Mapping[Hashable, str]] = None) -> Optional[int]:
        """The smallest of 1, 2, 4... times `speed_beats` that fits the budget. None if none does."""
        beat_s = 60.0 / max(1.0, bpm if math.isfinite(bpm) else 120.0)
        multiplier = 1
        while multiplier <= MULTIPLIER_MAX:
            if self.fits(speed_beats * multiplier * beat_s, allowed, window, high, low, rig_size, headroom,
                         curves=curves):
                return multiplier
            multiplier *= 2
        return None


RESETS = ("none", "bar", "phrase")
_RESET_ALIASES = {"off": "none", "no": "none", "bars": "bar", "phrases": "phrase"}
# Beats between the lines a reset may land on: a bar, and a phrase of four bars.
RESET_BEATS = {"none": None, "bar": 4.0, "phrase": 16.0}
BEATS_PER_BAR = 4


def normalise_reset(reset: Optional[str], default: str = "phrase") -> str:
    key = str(reset or default).strip().lower()
    key = _RESET_ALIASES.get(key, key)
    if key not in RESETS:
        raise ValueError(f"unknown phase reset {reset!r}; expected one of {', '.join(RESETS)}")
    return key


def next_downbeat(beats: float, bar_offset: int = 0) -> float:
    """The first beat 1 of a bar at or after `beats` (a float's width early counts)."""
    bars = math.ceil((beats - 1e-6 - bar_offset) / BEATS_PER_BAR)
    return float(bars * BEATS_PER_BAR + bar_offset)


class ChaseClock:
    """Turns the beat clock into a chase step position that never jumps.

    Position is `anchor_step + (beats - anchor_beat) / step_len`. The first
    step starts on the next downbeat (beat 1 of a bar) after the chase starts
    (D6), or on an explicit `start_beat`. A new step length
    (a different speed, or the flash fit doubling it) is taken only on a step
    boundary that also lies on the new length's grid, so steps stay on the beat.
    The position never runs backwards. A beat source switch or a clock reset
    re-anchors: the current step holds and the next one starts on the next whole
    beat of the new clock.

    Phase reset (D6): on a bar or phrase line, a run whose lap does not start
    there jumps forward to the start of its next lap, so the chase or wave
    begins again with the music. Forward only, so the step count still never
    goes back. The caller's `reset_ok` vets each jump against the flash budget;
    a jump it refuses is skipped and the next line tries again.
    """

    HOLD = 1e-6

    def __init__(self, hold_in_place: bool = False) -> None:
        # A chase holds the step it shows by parking at the end of it. A wave
        # cannot: the end of a cycle is a different level, so it freezes where it is.
        self.hold_in_place = hold_in_place
        self.origin: Optional[float] = None
        self.anchor_beat: Optional[float] = None
        self.anchor_step = 0
        self.step_len: Optional[float] = None
        self.source: Optional[str] = None
        self.last_beats: Optional[float] = None
        self.last_x: Optional[float] = None
        self.dark_until_anchor = False
        # A whole beat the first step should start on, when the run was
        # started a moment after it (D5 lands changes on a bar line it has
        # just crossed). None: the first whole beat after the start.
        self.start_beat: Optional[float] = None
        # The step the run starts on. A chase `width` wide is full from step
        # `width - 1`; D5 starts there so a change lands with every head lit.
        self.start_step = 0
        # D6: the first step waits for beat 1 of a bar. Set to False for the
        # first whole beat instead.
        self.quantize_start = True
        # Waiting for the first step, and the bar offset its anchor was read with.
        self.awaiting_first = False
        self.first_offset = 0
        self.resets = 0
        self.resets_skipped = 0
        self.last_reset_beat: Optional[float] = None
        # Phrases are counted in bars from the run's first step, so a run's
        # phrase is its own (D5's begins on the bar it landed on).
        self.phrase_origin: Optional[float] = None

    def _anchor(self, beats: float, step: int, step_len: float) -> None:
        self.anchor_beat = float(math.ceil(beats - 1e-6))
        self.origin = self.anchor_beat
        self.anchor_step = step
        self.step_len = step_len

    def _anchor_first(self, beats: float, bar_offset: int) -> None:
        if self.quantize_start:
            self.anchor_beat = self.origin = next_downbeat(beats, bar_offset)
        self.phrase_origin = self.anchor_beat
        self.first_offset = bar_offset
        self.awaiting_first = True

    def position(self, beats: Optional[float], source: Optional[str], wanted_len: Optional[float],
                 bar_offset: int = 0, reset_beats: Optional[float] = None, lap: int = 1,
                 reset_ok: Optional[Callable[[float, int], bool]] = None,
                 ) -> Tuple[Optional[float], bool]:
        """(step position or None, whether a step boundary was crossed this frame).

        `bar_offset`: the beat index that is beat 1, mod 4. `reset_beats`: the
        bar (4) or phrase (16) lines to reset on, or None. `lap`: steps before
        the run repeats. `reset_ok(x_from, x_to)`: may the run jump so?
        """
        if beats is None or wanted_len is None or not math.isfinite(beats):
            self.source = None  # the next beat re-anchors
            return None, False
        bar_offset = int(bar_offset) % BEATS_PER_BAR
        last_beats = self.last_beats
        reanchored = False
        if self.anchor_beat is None:
            self._anchor(beats, max(0, int(self.start_step)), wanted_len)
            # Dark until the first step, as a run from step 0 is.
            self.dark_until_anchor = self.anchor_step > 0
            start = self.start_beat
            if start is not None and -1e-6 <= beats - start < BEATS_PER_BAR:
                # Started after its beat (within the bar): the grid begins on
                # that beat, and a run started late carries on in place.
                self.anchor_beat = self.origin = float(start)
            else:
                self._anchor_first(beats, bar_offset)
            self.phrase_origin = self.anchor_beat
            reanchored = True
        elif self.awaiting_first and bar_offset != self.first_offset and beats < self.anchor_beat - 1e-6:
            # The bar line moved before the first step: wait for the new beat 1.
            self._anchor_first(beats, bar_offset)
        elif self.source is None:
            # Back from a gap with no beat, when the group was held dark: stay
            # dark and carry on with the next step on the next whole beat.
            step = int(math.floor(self.last_x + _EPS)) + 1 if self.last_x is not None and self.last_x >= 0 \
                else self.anchor_step
            self._anchor(beats, step, wanted_len)
            self.last_x = None
            self.dark_until_anchor = True
        elif source != self.source or (self.last_beats is not None and beats < self.last_beats - 1.0):
            # Carry on from the step after the one shown, on the next whole beat.
            step = int(math.floor(self.last_x + _EPS)) + 1 if self.last_x is not None and self.last_x >= 0 \
                else self.anchor_step
            self._anchor(beats, step, wanted_len)
            reanchored = True
            if self.awaiting_first:
                self._anchor_first(beats, bar_offset)
        self.source = source
        self.last_beats = beats

        x = self.anchor_step + (beats - self.anchor_beat) / self.step_len
        last_k = None if self.last_x is None else int(math.floor(self.last_x + _EPS))
        k = int(math.floor(x + _EPS))
        crossed = x >= self.anchor_step and (last_k is None or k > last_k)
        if crossed and abs(wanted_len - self.step_len) > _EPS:
            boundary = self.anchor_beat + (k - self.anchor_step) * self.step_len
            grid = (boundary - self.origin) / wanted_len
            if abs(grid - round(grid)) < 1e-6:
                self.anchor_beat, self.anchor_step, self.step_len = boundary, k, wanted_len
                x = self.anchor_step + (beats - self.anchor_beat) / self.step_len

        if reset_beats and not reanchored and last_beats is not None and self.last_x is not None \
                and x >= self.anchor_step and abs(wanted_len - self.step_len) <= _EPS:
            jumped = self._phase_reset(beats, last_beats, bar_offset, float(reset_beats), max(1, int(lap)),
                                       reset_ok)
            if jumped is not None:
                x, crossed = jumped, True

        if x < self.anchor_step - _EPS:
            # Waiting for the anchor beat: before the first step, and after a
            # gap with no beat, everything is off; after a clock reset or a
            # source switch the current step holds.
            if self.anchor_step == 0 or self.dark_until_anchor:
                return None, False
            if self.hold_in_place and self.last_x is not None:
                return self.last_x, False
            x = self.anchor_step - self.HOLD
        else:
            self.dark_until_anchor = False
            self.awaiting_first = False
        if self.last_x is not None and x < self.last_x:
            x = self.last_x
        self.last_x = x
        return x, crossed

    def reset_interval(self, reset_beats: float, lap: int) -> float:
        """Beats between the lines a run resets on: the bar or phrase, doubled
        until a whole lap fits, so a long cycle is never cut short every line."""
        interval = float(reset_beats)
        lap_beats = lap * float(self.step_len or 1.0)
        while interval < lap_beats - 1e-9 and interval < 4096.0:
            interval *= 2.0
        return interval

    def _phase_reset(self, beats: float, last_beats: float, bar_offset: int, reset_beats: float, lap: int,
                     reset_ok: Optional[Callable[[float, int], bool]]) -> Optional[float]:
        """The position after a reset on a line crossed this frame, or None for no jump."""
        interval = self.reset_interval(reset_beats, lap)
        # The bar line crossed this frame, on the clock's live bar line.
        line = bar_offset + BEATS_PER_BAR * math.floor((beats - bar_offset) / BEATS_PER_BAR + 1e-9)
        if not (last_beats < line - 1e-9 and line <= beats + 1e-9) or line < self.anchor_beat - 1e-9:
            return None
        # A reset line every `interval` beats, in whole bars from the run's
        # start (rounded, so a bar line voted elsewhere still counts).
        origin = self.phrase_origin if self.phrase_origin is not None else self.anchor_beat
        bars_in = int(round((line - origin) / BEATS_PER_BAR))
        every = max(1, int(round(interval / BEATS_PER_BAR)))
        if bars_in <= 0 or bars_in % every:
            return None
        x_line = self.anchor_step + (line - self.anchor_beat) / self.step_len
        # Laps count from the step the run started on (a D5 chase starts full,
        # `width - 1` steps in), so a reset lands on the look it started with.
        first = max(0, int(self.start_step))
        nearest = round(x_line)
        if abs(x_line - nearest) < 1e-6 and (int(nearest) - first) % lap == 0:
            return None  # already starting a lap on the line
        target = first + ((int(math.floor(x_line + _EPS)) - first) // lap + 1) * lap
        if reset_ok is not None and not reset_ok(x_line, target):
            self.resets_skipped += 1
            return None
        self.anchor_beat = self.origin = float(line)
        self.anchor_step = target
        self.resets += 1
        self.last_reset_beat = float(line)
        return self.anchor_step + (beats - self.anchor_beat) / self.step_len
