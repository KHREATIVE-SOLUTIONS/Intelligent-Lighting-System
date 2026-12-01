"""D7: intensity layers and masters for the group dimmer effects.

One place decides a fixture's intensity on each frame, just before the frame
is emitted to the G2 output stage. The layers, bottom to top:

    base      the running look (and the ambient hold or idle look on it)
    auto      the automatic dimmer layer (D5)
    operator  the operator's group dimmer effects (D1-D4, with D6 timing)
    safety    the stage's blackout latch and watchdog: always wins, not configurable

Each effect level is multiplied by its group level (operator groups; a fader,
default full) and by its layer's playback level (default full) before the
layers are combined. Then the audience cap. Then, in the G2 output stage and
nowhere else, the grand master, the blackout latch and the watchdog, and after
them the flash limit. The master is not applied here: the stage is the one
place that sees every writer (raw channel writes too), and applying it here as
well would square it.

`auto` and `operator` each combine with what is under them by one of:

    ltp  latest takes precedence: where the layer has a fixture, its level
         replaces what is below, so its 0 is exactly 0 (the default)
    htp  highest takes precedence: the higher of the layer and what is below;
         an effect's black then shows the layer underneath

Groups inside the operator layer always combine HTP with each other, as they
did before D7: a fixture in two running groups takes the higher level.

A level change glides (`LEVEL_GLIDE_PER_S`), so moving a level is never a flash.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, Hashable, Iterable, Mapping, Optional

LAYER_BASE = "base"
LAYER_AUTO = "auto"
LAYER_OPERATOR = "operator"
LAYER_SAFETY = "safety"
LAYER_ORDER = (LAYER_BASE, LAYER_AUTO, LAYER_OPERATOR, LAYER_SAFETY)
# The layers whose mode and playback level can be set.
MIXED_LAYERS = (LAYER_AUTO, LAYER_OPERATOR)

HTP = "htp"
LTP = "ltp"
MODES = (HTP, LTP)
DEFAULT_MODES = {LAYER_AUTO: LTP, LAYER_OPERATOR: LTP}

LAYER_NAMES = {
    LAYER_BASE: "Look",
    LAYER_AUTO: "Automatic dimmer (D5)",
    LAYER_OPERATOR: "Group dimmer effects (D1-D4)",
    LAYER_SAFETY: "Blackout and watchdog (output stage)",
}

# Full travel in 2 s: 0.05 of full per 100 ms, well under the output stage's
# flash line (a rise of 0.18 inside 100 ms), so a level move never needs a
# flash grant, even on top of an effect's own rise.
LEVEL_GLIDE_PER_S = 0.5

CHAIN = (
    "effect level x group level x layer level, layers combined HTP or LTP in order, "
    "then the audience cap; then, in the G2 output stage, x grand master x blackout "
    "and watchdog, then the flash limit"
)


def _unit(value, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number between 0 and 1")
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        raise ValueError(f"{name} must be a number between 0 and 1")
    return number


@dataclass
class LevelGlide:
    """A level that follows its target at `LEVEL_GLIDE_PER_S`."""

    target: float = 1.0
    value: float = 1.0

    def set(self, level: float, snap: bool = False) -> None:
        self.target = level
        if snap:
            self.value = level

    def advance(self, dt: float) -> float:
        step = max(0.0, dt) * LEVEL_GLIDE_PER_S
        if self.value < self.target:
            self.value = min(self.target, self.value + step)
        elif self.value > self.target:
            self.value = max(self.target, self.value - step)
        return self.value

    def status(self) -> Dict:
        return {"level": round(self.value, 4), "target": round(self.target, 4)}


class DimmerMixer:
    """The layer order, each layer's mode and level, and each group's level."""

    def __init__(self) -> None:
        self.modes: Dict[str, str] = dict(DEFAULT_MODES)
        self._layer_levels: Dict[str, LevelGlide] = {layer: LevelGlide() for layer in MIXED_LAYERS}
        self._group_levels: Dict[str, LevelGlide] = {}
        self._last_t: Optional[float] = None

    # --- settings ----------------------------------------------------------

    def set_mode(self, layer: str, mode: str) -> str:
        if layer not in MIXED_LAYERS:
            raise ValueError(f"layer must be one of {', '.join(MIXED_LAYERS)}")
        clean = str(mode).strip().lower()
        if clean not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        self.modes[layer] = clean
        return clean

    def mode(self, layer: str) -> str:
        return self.modes.get(layer, LTP)

    def set_layer_level(self, layer: str, level, snap: bool = False) -> float:
        if layer not in MIXED_LAYERS:
            raise ValueError(f"layer must be one of {', '.join(MIXED_LAYERS)}")
        value = _unit(level, "layer level")
        self._layer_levels[layer].set(value, snap)
        return value

    def layer_level(self, layer: str) -> float:
        glide = self._layer_levels.get(layer)
        return glide.value if glide is not None else 1.0

    def set_group_level(self, group: str, level, snap: bool = False) -> float:
        """A group's level (its fader). `snap` for a group that is not lit, so
        nothing on stage moves and the group starts at the level it was given."""
        value = _unit(level, "group level")
        glide = self._group_levels.get(str(group))
        if glide is None:
            # A group never given a level has been at full: it glides from there.
            self._group_levels[str(group)] = LevelGlide(target=value, value=value if snap else 1.0)
        else:
            glide.set(value, snap)
        return value

    def group_level(self, group: str) -> float:
        glide = self._group_levels.get(str(group))
        return glide.value if glide is not None else 1.0

    def reset(self, running_groups: Iterable[str] = ()) -> None:
        """Back to the defaults: LTP everywhere, every level full.

        Levels glide back like any other level move, so a running group at 20%
        is not snapped to full in one frame. A group that is not running is
        simply forgotten (it is at full from then on)."""
        self.modes = dict(DEFAULT_MODES)
        for glide in self._layer_levels.values():
            glide.set(1.0)
        running = {str(g) for g in running_groups}
        self._group_levels = {name: glide for name, glide in self._group_levels.items() if name in running}
        for glide in self._group_levels.values():
            glide.set(1.0)

    # --- per frame ---------------------------------------------------------

    def advance(self, now: float) -> None:
        """Move every level toward its target for the time since the last frame."""
        dt = 0.0 if self._last_t is None else max(0.0, min(0.25, float(now) - self._last_t))
        self._last_t = float(now)
        if dt <= 0.0:
            return
        for glide in self._layer_levels.values():
            glide.advance(dt)
        for glide in self._group_levels.values():
            glide.advance(dt)

    def operator_levels(self, groups: Mapping[str, Mapping[Hashable, float]]) -> Dict[Hashable, float]:
        """The operator layer: each group's levels x its group level x the layer
        level, then HTP across groups. Scaled before the compare, so a group at
        half level loses to a full group's lower step where it should."""
        layer = self.layer_level(LAYER_OPERATOR)
        out: Dict[Hashable, float] = {}
        for group, levels in groups.items():
            scale = self.group_level(group) * layer
            for fid, level in levels.items():
                # level x 1.0 is level exactly, and 0 x anything is exactly 0.
                value = level * scale if scale != 1.0 else level
                if value > out.get(fid, -1.0):
                    out[fid] = value
        return out

    def combine(self, below: float, level: float, layer: str, mix: float = 1.0) -> float:
        """One fixture: `level` of `layer` over `below`, `mix` in (the D5
        handover crossfade; 1 is the layer fully in)."""
        if self.mode(layer) == HTP:
            lit = level if mix >= 1.0 else level * mix
            return lit if lit > below else below
        if mix >= 1.0:
            return level  # exactly the layer's level, so its 0 is 0
        return level * mix + below * (1.0 - mix)

    def mix(self, base: Mapping[Hashable, float],
            auto: Optional[Mapping[Hashable, float]] = None, auto_mix: float = 1.0,
            operator: Optional[Mapping[Hashable, float]] = None) -> Dict[Hashable, float]:
        """Every fixture any layer above the look touches: its final level.

        `base` is the look's level for (at least) those fixtures. `auto` is the
        D5 layer's levels before its layer level; `operator` is the output of
        `operator_levels`, already scaled.
        """
        out: Dict[Hashable, float] = {}
        if auto:
            scale = self.layer_level(LAYER_AUTO)
            for fid, level in auto.items():
                value = level * scale if scale != 1.0 else level
                out[fid] = self.combine(float(base.get(fid, 0.0)), value, LAYER_AUTO, auto_mix)
        if operator:
            for fid, level in operator.items():
                below = out[fid] if fid in out else float(base.get(fid, 0.0))
                out[fid] = self.combine(below, level, LAYER_OPERATOR)
        return out

    # --- status ------------------------------------------------------------

    def status(self, *, grand_master: float = 1.0, blackout: bool = False,
               running_groups: Iterable[str] = (), audience_cap: float = 1.0) -> Dict:
        running = [str(g) for g in running_groups]
        groups = {name: glide.status() for name, glide in self._group_levels.items()}
        for name in running:
            groups.setdefault(name, LevelGlide().status())
        for name, row in groups.items():
            row["running"] = name in running
        layers = []
        for layer in LAYER_ORDER:
            row = {"layer": layer, "name": LAYER_NAMES[layer]}
            if layer in MIXED_LAYERS:
                row.update(mode=self.mode(layer), **self._layer_levels[layer].status(), configurable=True)
            elif layer == LAYER_BASE:
                row.update(mode="base", level=1.0, target=1.0, configurable=False)
            else:
                row.update(mode="stop", level=0.0 if blackout else 1.0, target=0.0 if blackout else 1.0,
                           configurable=False, blackout=bool(blackout))
            layers.append(row)
        return {
            "layers": layers,
            "groups": groups,
            "grand_master": round(float(grand_master), 4),
            "blackout": bool(blackout),
            "audience_cap": round(float(audience_cap), 4),
            "chain": CHAIN,
            "modes": list(MODES),
            "glide_per_s": LEVEL_GLIDE_PER_S,
        }
