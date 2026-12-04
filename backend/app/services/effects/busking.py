"""
D12: busking parity
===================

What a club operator does by habit, done by the automatic show. See
docs/BUSKING_PARITY.md for the audit this answers and docs/DIMMER_EFFECTS.md
(D12) for how it behaves on the rig. Everything here decides; nothing here
outputs. The renderer (`EffectsEngine._update_fixtures_rebuild`) asks and
applies, and every byte still goes through the G2 output stage.

* **The change governor** (`ChangeGovernor`). One primary change per change
  point: the look's **position** (a new library look: where the heads aim and
  how they move), its **colour**, or its movement **density** (the same look
  at half, normal or double speed, in beat divisions). Never two at once. A
  change point is a phrase line of the locked clock (the renderer's phrase,
  every 8 bars from the section's start); without a lock, every
  `min_hold_bars` bars. After any
  change nothing else changes for `min_hold_bars` (2) bars.

  A **section change** is the one bigger change: it lands the section's whole
  look identity at once, on the bar the detector committed it on, which is
  phrase 0 of the new section. It also waits out the hold on a locked clock,
  so a phrase change and a section change are never inside 2 bars of each
  other. Exempt: a **drop** never waits; without a locked clock (no bar grid)
  a section change lands at once; and a section committed in the same bar as
  a phrase change takes that change point over (one change point, not two).

* **Energy hysteresis** (`EnergyTier`). The mean energy of each whole bar is
  read as a tier, calm, mid or high, with D5's own thresholds
  (`dimmer_auto.tier_for`: up at 0.45 and 0.70, down at 0.35 and 0.58), so the
  look layer and the dimmer layer change tier on the same bar. The tier picks
  which way a density change goes and feeds the restraint budget.

* **Look-identity recall** (`ChangeGovernor.identities`). The first time a
  section is heard in a song, its opening look (library look, colour,
  density) is remembered. When the section returns, that identity is
  recalled instead of a new one being chosen, so the second chorus opens as
  the first did. Phrase changes inside the section vary one thing at a time
  and never overwrite it. Forgotten on a new song.

* **Restraint** (`RestraintBudget`). The big tools wait: blinders (D11's
  pops), the fastest chases and the double-speed movement, the snare strobe,
  and the wide half-rig chase and white lift ("full rig"). A budget from 0 to
  1 opens them one by one. It grows with the energy tier (with hysteresis)
  and with the time the song has been playing. A build opens it at least
  halfway, and the drop opens everything: the drop is where the reserve is
  spent.

* **Venue style** (`VenueStyle`). `club` (the default): full black is
  allowed, off is exactly 0, blackouts before a drop, no key-light rule.
  `stage` (stage or camera): every dimmer moves no faster than a full fade in
  `STAGE_FADE_S`, nothing strobes and no shutter effect runs (the engine's
  strobe predicate is closed), the show makes no blackout of its own, and the
  key light never falls below `STAGE_KEY_FLOOR`. Remembered across restarts
  like D8's switch.
"""

from __future__ import annotations

import json
import logging
import math
import os
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Deque, Dict, List, Mapping, Optional, Tuple

from .dimmer_auto import TIERS, tier_for

logger = logging.getLogger(__name__)

# --- the change governor -----------------------------------------------------

SECTION = "section"
POSITION, COLOUR, DENSITY = "position", "colour", "density"
PRIMARY_CHANGES = (POSITION, COLOUR, DENSITY)
# D12b: the gobo/beam palette, a primary change of its own. It joins the turns
# only on a rig with gobo wheels and with gobo palettes switched on
# (`ChangeGovernor.kinds`), so the default rotation is the three above.
BEAM = "beam"
MIN_HOLD_BARS = 2

# Movement density: the look's speed, as a multiple, in beat divisions.
DENSITY_SPEEDS = (0.5, 1.0, 2.0)
DENSITY_NAMES = ("half time", "normal", "double time")
DEFAULT_DENSITY = 1
# The density each tier leans to.
TIER_DENSITY = (0, 1, 2)


@dataclass(frozen=True)
class LookIdentity:
    """What a section looks like when it opens: recalled when it returns."""

    look: Optional[str]
    colour: Tuple[float, float, float]
    density: int = DEFAULT_DENSITY
    # D12b palettes (None while that palette library is off): the colour scheme
    # and the turn it opened on, the gobo/beam palette and the position palette.
    scheme: Optional[str] = None
    scheme_turn: int = 0
    beam: Optional[str] = None
    position: Optional[str] = None


@dataclass
class Change:
    kind: str                     # SECTION, or one of PRIMARY_CHANGES
    bar: int
    section: str
    t: float = 0.0
    recall: Optional[LookIdentity] = None
    density: int = DEFAULT_DENSITY
    reason: str = ""

    def as_dict(self, now: float) -> Dict[str, Any]:
        return {
            "kind": self.kind, "bar": self.bar, "section": self.section,
            "ago_s": round(max(0.0, float(now) - self.t), 2),
            "recalled": self.recall is not None, "reason": self.reason,
            "density": DENSITY_NAMES[self.density],
        }


class EnergyTier:
    """The mean energy of each whole bar, as a tier with hysteresis (D5's thresholds)."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.tier: Optional[int] = None
        self.bar_energy: Optional[float] = None
        self._bar: Optional[int] = None
        self._sum = 0.0
        self._n = 0

    def observe(self, bar: int, energy: float) -> int:
        e = float(energy) if math.isfinite(float(energy)) else 0.0
        e = max(0.0, min(1.0, e))
        if self._bar is not None and bar != self._bar and self._n:
            self.bar_energy = self._sum / self._n
            self._sum, self._n = 0.0, 0
            self.tier = tier_for(self.bar_energy, self.tier)
        self._bar = bar
        self._sum += e
        self._n += 1
        if self.tier is None:
            self.tier = tier_for(self._sum / self._n, None)
        return self.tier

    @property
    def name(self) -> str:
        return TIERS[self.tier] if self.tier is not None else "calm"


def next_density(current: int, tier: int, ceiling: int) -> int:
    """A density other than `current`, as close as it can be to the tier's own."""
    ceiling = max(0, min(len(DENSITY_SPEEDS) - 1, int(ceiling)))
    want = min(TIER_DENSITY[max(0, min(2, int(tier)))], ceiling)
    options = [d for d in range(ceiling + 1) if d != current]
    if not options:
        return min(current, ceiling)
    return min(options, key=lambda d: (abs(d - want), d))


class ChangeGovernor:
    """Decides, on each frame, whether the look changes, and what changes."""

    HISTORY_KEEP = 16

    def __init__(self, min_hold_bars: int = MIN_HOLD_BARS) -> None:
        self.min_hold_bars = max(1, int(min_hold_bars))
        # The primary changes that take turns. D12b adds BEAM while gobo
        # palettes run on a rig that has gobo wheels.
        self.kinds: Tuple[str, ...] = PRIMARY_CHANGES
        self.identities: Dict[str, LookIdentity] = {}
        self.history: Deque[Change] = deque(maxlen=self.HISTORY_KEEP)
        self.deferred = 0
        self.recalls = 0
        self.reset()

    def reset(self) -> None:
        """Nothing on stage (a new song or a new rig): the next frame lands a full look."""
        self.section: Optional[str] = None
        self.phrase: Optional[int] = None
        self.last: Optional[Change] = None
        self.density = DEFAULT_DENSITY
        self._rotation = 0
        self._tier_at_change: Optional[int] = None
        self._next_bar: Optional[int] = None
        self._waiting: Optional[Tuple[str, Optional[int]]] = None

    def forget(self) -> None:
        """A new song: its sections have looks of their own."""
        self.identities.clear()
        self.reset()

    # --- the decision ----------------------------------------------------------

    def held(self, bar: int) -> bool:
        """Is the last change still inside its hold?"""
        return self.last is not None and bar - self.last.bar < self.min_hold_bars

    def decide(self, *, section: str, phrase: Optional[int], bar: int, now: float,
               tier: int = 1, density_ceiling: int = len(DENSITY_SPEEDS) - 1) -> Optional[Change]:
        """The change that lands on this frame, or None.

        `phrase`: the phrase index of the locked clock, None without a lock.
        The caller applies the change and, for a section change, tells
        `remember` the identity it showed.
        """
        section = str(section or "verse").lower()
        locked = phrase is not None
        if self.section is None or self.last is None:
            return self._land(SECTION, section, phrase, bar, now, tier, "first look")
        if section != self.section:
            # A section committed in the same bar as a phrase-level change (the
            # detector commits up to an analysis block late) takes that change
            # point over: it is one change point, not two.
            supersedes = self.last.kind != SECTION and int(bar) == self.last.bar
            if section == "drop" or not locked or not self.held(bar) or supersedes:
                if supersedes and self.history and self.history[-1] is self.last:
                    self.history.pop()
                return self._land(SECTION, section, phrase, bar, now, tier,
                                  f"section {section}" + (", on the phrase line" if supersedes else ""))
            self._defer((section, phrase))
            return None
        if locked:
            if phrase == self.phrase:
                return None
            if self.held(bar):
                self._defer((section, phrase))
                return None
        else:
            if self._next_bar is not None and bar < self._next_bar:
                return None
        kind = self._next_primary(tier)
        change = self._land(kind, section, phrase, bar, now, tier, f"phrase {phrase}" if locked else "bars")
        if kind == DENSITY:
            change.density = self.density = next_density(self.density, tier, density_ceiling)
            change.reason += f" ({DENSITY_NAMES[change.density]})"
        return change

    def _defer(self, key: Tuple[str, Optional[int]]) -> None:
        if self._waiting != key:
            self._waiting = key
            self.deferred += 1

    def _next_primary(self, tier: int) -> str:
        """Energy moved since the last change: the density answers it. Otherwise, take turns."""
        if self._tier_at_change is not None and tier != self._tier_at_change:
            return DENSITY
        kinds = self.kinds or PRIMARY_CHANGES
        kind = kinds[self._rotation % len(kinds)]
        self._rotation += 1
        return kind

    def _land(self, kind: str, section: str, phrase: Optional[int], bar: int, now: float,
              tier: int, reason: str) -> Change:
        recall = None
        if kind == SECTION:
            recall = self.identities.get(section)
            if recall is not None:
                self.recalls += 1
                reason += ", recalled"
                self.density = recall.density
            else:
                # A section heard for the first time opens at the look's own speed.
                self.density = DEFAULT_DENSITY
            self._rotation = 0
        change = Change(kind=kind, bar=int(bar), section=section, t=float(now), recall=recall,
                        density=self.density, reason=reason)
        self.section = section
        self.phrase = phrase
        self.last = change
        self._tier_at_change = tier
        self._next_bar = int(bar) + self.min_hold_bars
        self._waiting = None
        self.history.append(change)
        return change

    def remember(self, section: str, identity: LookIdentity) -> None:
        """The look a section opened with, the first time it was heard in this song."""
        self.identities.setdefault(str(section or "verse").lower(), identity)

    def status(self, now: float, bar: Optional[int] = None) -> Dict[str, Any]:
        last = self.last
        holding = last is not None and bar is not None and self.held(bar)
        return {
            "state": "holding" if holding else ("waiting for a phrase line" if last is not None else "idle"),
            "min_hold_bars": self.min_hold_bars,
            "bars_since_change": (bar - last.bar) if (last is not None and bar is not None) else None,
            "last_change": last.as_dict(now) if last is not None else None,
            "density": DENSITY_NAMES[self.density],
            "deferred": self.deferred,
            "recalls": self.recalls,
            "identities": {name: ident.look for name, ident in self.identities.items()},
            "history": [c.as_dict(now) for c in list(self.history)[-8:]],
        }


# --- restraint -----------------------------------------------------------------

BLINDERS, FAST_CHASE, STROBE, FULL_RIG = "blinders", "fast_chase", "strobe", "full_rig"
RESERVE_TOOLS = (BLINDERS, FAST_CHASE, STROBE, FULL_RIG)
# The budget each tool needs. Blinders first, the full rig last.
# The strobe opens on the high tier at once (0.7): loud music may strobe from the
# start, under the accent governor's own per-song budget; calm and mid never do.
OPENS_AT: Dict[str, float] = {BLINDERS: 0.45, FAST_CHASE: 0.60, STROBE: 0.70, FULL_RIG: 0.85}
TIER_SHARE = 0.7            # of the budget, from the energy tier (calm 0, mid half, high all)
TIME_SHARE = 0.3            # and from how long the song has been playing
OPEN_AFTER_S = 180.0        # the time share is all there after this much music
SECTION_FLOOR: Dict[str, float] = {"buildup": 0.5, "drop": 1.0}


class RestraintBudget:
    """Keeps the big tools in reserve so the show can build."""

    def __init__(self) -> None:
        self.music_s = 0.0
        self.tier = 0
        self.section = ""
        self.withheld: Dict[str, int] = {tool: 0 for tool in RESERVE_TOOLS}

    def forget(self) -> None:
        """A new song builds from the start."""
        self.music_s = 0.0
        self.withheld = {tool: 0 for tool in RESERVE_TOOLS}

    def update(self, dt: float, *, tier: Optional[int], section: str, playing: bool) -> None:
        step = float(dt) if math.isfinite(float(dt)) else 0.0
        if playing:
            self.music_s += max(0.0, min(0.25, step))
        self.tier = 0 if tier is None else max(0, min(2, int(tier)))
        self.section = str(section or "").lower()

    @property
    def level(self) -> float:
        earned = TIER_SHARE * self.tier / 2.0 + TIME_SHARE * min(1.0, self.music_s / OPEN_AFTER_S)
        return max(0.0, min(1.0, max(earned, SECTION_FLOOR.get(self.section, 0.0))))

    def allows(self, tool: str) -> bool:
        return self.level + 1e-9 >= OPENS_AT[tool]

    def withhold(self, tool: str) -> None:
        self.withheld[tool] = self.withheld.get(tool, 0) + 1

    def status(self) -> Dict[str, Any]:
        level = self.level
        return {
            "level": round(level, 3),
            "open": [tool for tool in RESERVE_TOOLS if self.allows(tool)],
            "reserved": [tool for tool in RESERVE_TOOLS if not self.allows(tool)],
            "opens_at": dict(OPENS_AT),
            "music_s": round(self.music_s, 1),
            "energy_tier": TIERS[self.tier],
            "withheld": dict(self.withheld),
        }


# --- venue style -----------------------------------------------------------------

CLUB, STAGE = "club", "stage"
VENUE_STYLES = (CLUB, STAGE)
DEFAULT_STYLE = CLUB
FILENAME = "venue_style.json"
STAGE_FADE_S = 0.6          # a full 0-to-1 move takes at least this long in stage mode
STAGE_KEY_FLOOR = 0.3       # the key light never falls below this in stage mode


def parse_style(value: Any) -> str:
    style = str(value or "").strip().lower()
    if style == "camera":
        style = STAGE
    if style not in VENUE_STYLES:
        raise ValueError(f"venue style must be one of {', '.join(VENUE_STYLES)}")
    return style


def fade_step(previous: float, target: float, dt: float, fade_s: float = STAGE_FADE_S) -> float:
    """`target`, reached from `previous` no faster than a full fade in `fade_s`."""
    step = max(0.0, min(0.25, float(dt))) / max(1e-6, float(fade_s))
    if target > previous:
        return min(target, previous + step)
    return max(target, previous - step)


class VenueStyle:
    """Club or stage/camera. Club is the default; remembered across restarts."""

    def __init__(self, style: str = DEFAULT_STYLE) -> None:
        self.persist_dir: Optional[Path] = None   # None (every test): nowhere
        self.style = parse_style(style)

    @property
    def stage(self) -> bool:
        return self.style == STAGE

    def set_style(self, style: Any) -> str:
        """Raises ValueError for anything but club or stage (or camera, which is stage)."""
        self.style = parse_style(style)
        self.save()
        return self.style

    def status(self) -> Dict[str, Any]:
        stage = self.stage
        return {
            "style": self.style,
            "styles": list(VENUE_STYLES),
            "default": DEFAULT_STYLE,
            "full_black_allowed": not stage,
            "blackouts": not stage,
            "shutter_fx": not stage,
            "fade_s": STAGE_FADE_S if stage else 0.0,
            "key_floor": STAGE_KEY_FLOOR if stage else 0.0,
        }

    def save(self) -> None:
        """Best effort: a read-only disk must not stop the show."""
        if self.persist_dir is None:
            return
        path = Path(self.persist_dir) / FILENAME
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"style": self.style}))
            os.replace(tmp, path)
        except Exception as e:
            logger.warning("Could not save the venue style to %s: %s", path, e)

    def load(self, data_dir: Path) -> None:
        """Take the remembered style, and remember changes there from now on.
        A missing or unreadable file is the default, club."""
        self.persist_dir = None
        path = Path(data_dir) / FILENAME
        style = DEFAULT_STYLE
        try:
            raw = json.loads(path.read_text())
            if isinstance(raw, dict):
                try:
                    style = parse_style(raw.get("style"))
                except ValueError:
                    style = DEFAULT_STYLE
        except FileNotFoundError:
            pass
        except Exception as e:
            logger.warning("Ignoring an unreadable venue style at %s: %s", path, e)
        self.style = style
        self.persist_dir = Path(data_dir)


def stage_frame(levels: Mapping[Any, float], previous: Mapping[Any, float], key: Any, dt: float,
                fade_s: float = STAGE_FADE_S, floor: float = STAGE_KEY_FLOOR) -> Dict[Any, float]:
    """Stage mode on one frame: every level faded from the last one sent, and
    the key fixtures held at or above the floor. `key` is a set of fixture ids."""
    out: Dict[Any, float] = {}
    for fid, level in levels.items():
        target = max(0.0, min(1.0, float(level)))
        if fid in key:
            target = max(target, floor)
        prev = previous.get(fid)
        out[fid] = target if prev is None else fade_step(float(prev), target, dt, fade_s)
    return out
