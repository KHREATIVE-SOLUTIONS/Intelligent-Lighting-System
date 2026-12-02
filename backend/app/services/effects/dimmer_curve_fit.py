"""
Curve-aware flash fits (D9b)
============================

The D1-D6 flash fits decide how fast a bump, chase or wave may run by playing
its levels through the output stage's flash rule. Since D9 the stage applies
each fixture profile's dimmer curve *before* that rule (`OutputStage._process`:
master, curve, then the limiter), so the rule judges `curve(level x master)`,
not the level the effect asked for. A square-law or S-curve fixture is steeper
than linear over part of its range, and a wave or faded chase fitted on the
linear level could be softened into a fade there.

This module is the one place the fits read a fixture's curve:

* `fixture_curves` gives, aligned with a pattern's fixtures, the curve the
  stage will put on each one's bytes, or None when every fixture is linear (or
  raw), in which case the fits take exactly the path they took before D9b, so
  linear output is unchanged to the byte.
* `light` is what the stage sees for a level: the curve at `scale x level`.
* `scales_for` says which master scales are checked. A lower master only ever
  makes a linear or square-law rise smaller (`c(m x) = m^2 x^2`), so those are
  checked at full. An S-curve or inverse square is steepest somewhere inside
  its range, so a master below full can move a raised `low` or a swing near the
  top onto its steepest part. Those are also checked at 0.75 and 0.5 of full.

The lamp response (`rise_ms`, `fall_ms`) is not read: nothing on the wire
applies it (D9), so the stage never sees it.
"""

from __future__ import annotations

import math
from typing import Hashable, Mapping, Optional, Sequence, Tuple

import numpy as np

from ..dmx.fixture_realism import (
    CURVE_INVERSE_SQUARE, CURVE_LABELS, CURVE_S, CURVE_SQUARE, IDENTITY_CURVES, curve_value, normalise_curve,
)

# Master scales a curve whose steepest part is inside its range is checked at.
FIT_SCALES: Tuple[float, ...] = (1.0, 0.75, 0.5)
_FULL_ONLY: Tuple[float, ...] = (1.0,)
_INNER_STEEP = frozenset((CURVE_S, CURVE_INVERSE_SQUARE))

CurveMap = Optional[Tuple[Optional[str], ...]]


class _AllLinear(dict):
    """Every fixture linear, judged on the curved path's own rule (see ALL_LINEAR)."""


# Passed as `curves`, every fixture is treated as linear but judged the way a
# curved group is. The status compares the two to say whether the curve, rather
# than the effect itself, is what slowed it.
ALL_LINEAR = _AllLinear()


def fixture_curves(ids: Sequence[Hashable], curves: Optional[Mapping[Hashable, str]]) -> CurveMap:
    """Each fixture's non-linear curve (None for linear), aligned with `ids`.

    None overall when no fixture of `ids` has a non-linear curve: the fit then
    runs its linear path unchanged.
    """
    if curves is ALL_LINEAR:
        return tuple(None for _ in ids) if len(ids) else None
    if not curves:
        return None
    out = []
    curved = False
    for fid in ids:
        name = normalise_curve(curves.get(fid))
        if name is None or name in IDENTITY_CURVES:
            out.append(None)
        else:
            out.append(name)
            curved = True
    return tuple(out) if curved else None


def light(curve: Optional[str], level: float, scale: float = 1.0) -> float:
    """What the stage's flash rule sees for `level` at master `scale` on this curve."""
    x = scale * level
    return x if curve is None else curve_value(curve, x)


def light_array(curve: Optional[str], levels, scale: float = 1.0):
    """`light` over a numpy array of levels."""
    x = np.asarray(levels, dtype=float) * scale
    if curve is None:
        return x
    x = np.clip(x, 0.0, 1.0)
    if curve == CURVE_SQUARE:
        return x * x
    if curve == CURVE_INVERSE_SQUARE:
        return 1.0 - (1.0 - x) * (1.0 - x)
    if curve == CURVE_S:
        return x * x * (3.0 - 2.0 * x)
    return np.vectorize(lambda v: curve_value(curve, v))(x)


def frames_pass(levels, allowed: int, window: float, warm_s: float, fps: float = 60.0) -> bool:
    """The stage's flash rule (`dimmer_wave.stage_passes`) on a run of frames, cheaply.

    * No frame rises the stage's line over its look-back: nothing is ever a
      flash, so nothing can be refused. Answered without playing it.
    * A level held steady for longer than the window plus the attack leaves
      the rule in the same state however much longer it is held (every grant
      expired, the floor is that level, no flash open), so such a stretch is
      cut to that length. Exact, and a long mostly-dark chase lap plays in a
      few hundred frames.
    """
    from .dimmer_wave import STAGE_FLASH_ATTACK_S, STAGE_FLASH_RISE, STAGE_FLASH_WINDOW_S, stage_passes

    arr = np.asarray(levels, dtype=float)
    if arr.size < 2:
        return True
    back = int(math.ceil(STAGE_FLASH_WINDOW_S * fps)) + 2
    padded = np.concatenate((np.full(back, arr[0]), arr))
    views = np.lib.stride_tricks.sliding_window_view(padded[:-1], back)  # the `back` frames before each
    if not np.any(arr - views.min(axis=1) > STAGE_FLASH_RISE - 1e-9):
        return True
    keep = int(math.ceil((window + STAGE_FLASH_WINDOW_S + STAGE_FLASH_ATTACK_S) * fps)) + 2
    warm_frames = int(math.ceil(warm_s * fps))
    out = list(arr[:warm_frames])
    held = 0
    for j in range(warm_frames, arr.size):
        value = float(arr[j])
        held = held + 1 if out and value == out[-1] else 0
        if held < keep:
            out.append(value)
    frames = out
    return stage_passes(lambda t: frames[min(len(frames) - 1, int(round(t * fps)))],
                        (len(frames) - 1) / fps, allowed, window, warm_s, fps)


def swing(curve: Optional[str], high: float, low: float, scale: float = 1.0) -> float:
    """The full swing of one fixture from `low` to `high`, as the stage sees it."""
    return light(curve, high, scale) - light(curve, low, scale)


def scales_for(curve: Optional[str]) -> Tuple[float, ...]:
    return FIT_SCALES if curve in _INNER_STEEP else _FULL_ONLY


def group_scales(cmap: CurveMap) -> Tuple[float, ...]:
    """The scales a group's summed light (the rig limit) is checked at."""
    if cmap and any(c in _INNER_STEEP for c in cmap):
        return FIT_SCALES
    return _FULL_ONLY


def curve_labels(cmap: CurveMap) -> list:
    """The distinct curves in use, as labels, in a fixed order."""
    if not cmap:
        return []
    order = (CURVE_SQUARE, CURVE_S, CURVE_INVERSE_SQUARE)
    present = set(c for c in cmap if c)
    return [CURVE_LABELS[c] for c in order if c in present] + \
        sorted(CURVE_LABELS.get(c, c) for c in present if c not in order)
