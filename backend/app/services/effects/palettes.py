"""
D12b: palette libraries the automatic show recalls
==================================================

Three palette libraries, as a club operator keeps them, recalled by the
automatic look engine under the D12 change governor (one primary change per
change point, the 2-bar hold, energy hysteresis, a returning section recalls
its identity). Nothing here outputs; the renderer asks and applies, and every
byte still goes through the G2 output stage. docs/DIMMER_EFFECTS.md (D12b).

* **Colour schemes** (`COLOUR_SCHEMES`): designed pairs and triads, not single
  colours. A section takes a scheme that suits it and its energy tier; a
  colour change point turns the scheme (which colour the beams take and which
  the bed takes); a returning section recalls its scheme and the turn it
  opened on. The beams and bars take the first colour, the washes and pars
  the second, and a triad's third goes to the LED bars.

* **Gobo/beam palettes** (`BEAM_PALETTES`): open, textures, breakups, sharp
  and an aerial prism look, for fixtures with a gobo wheel (the texture role,
  `gobo_fixtures`). Chosen by section and energy tier. Neighbouring heads in
  selection order alternate between the palette's two gobos. A gobo is a
  mechanical wheel: it changes on a fixture only while that fixture is at
  intensity 0 (as move in black does) or on a phrase start, never lit in
  between (`GoboGate`).

* **Position palettes** (`POSITION_PALETTES`): the focus points (audience, DJ
  booth, dance floor) and an aerial "ceiling sweep", aimed per head from where
  it hangs, with the room's own focus targets when the rig has a room
  (`anchors_from_targets`). See `live_looks.PALETTE_POSITIONS`.

**Settings** (`PaletteSettings`), remembered in `palettes.json` next to the
database like the venue style. The defaults are the show as it was before:
colour `designed` (the palette and mood colour with the hue-turned bed),
gobo `off` (the wheels stay at their home), position `looks` (the look
library's own positions). A missing or unreadable file is the defaults.
#71 adds `cap` (2, 3 or off; default 3) to the same file: how many key colours
the rig shows at once (palette_cap.py). With the cap off the defaults are the
show before #71.
"""

from __future__ import annotations

import colorsys
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

RGBt = Tuple[float, float, float]

# --- settings --------------------------------------------------------------------

COLOUR_DESIGNED, COLOUR_LIBRARY = "designed", "library"
GOBO_OFF, GOBO_AUTO = "off", "auto"
POSITION_LOOKS, POSITION_FOCUS = "looks", "focus"
# #71: how many key colours the rig may show at once (palette_cap.py); off is the show before #71.
CAP_2, CAP_3, CAP_OFF = "2", "3", "off"
CAP_CHOICES: Tuple[str, ...] = (CAP_2, CAP_3, CAP_OFF)
CHOICES: Dict[str, Tuple[str, ...]] = {
    "colour": (COLOUR_DESIGNED, COLOUR_LIBRARY),
    "gobo": (GOBO_OFF, GOBO_AUTO),
    "position": (POSITION_LOOKS, POSITION_FOCUS),
    "cap": CAP_CHOICES,
}
DEFAULTS: Dict[str, str] = {"colour": COLOUR_DESIGNED, "gobo": GOBO_OFF, "position": POSITION_LOOKS,
                            "cap": CAP_3}
FILENAME = "palettes.json"


def parse_cap(value: Any) -> str:
    """#71: '2', '3' or 'off' (2 and 3 may come as numbers). Raises ValueError."""
    if isinstance(value, bool):
        raise ValueError("cap must be one of 2, 3, off")
    if isinstance(value, (int, float)) and float(value).is_integer():
        value = str(int(value))
    choice = str(value if value is not None else "").strip().lower()
    if choice not in CAP_CHOICES:
        raise ValueError("cap must be one of 2, 3, off")
    return choice


from .showstate import DEFAULT_ROLE as ROLE_DEFAULT, parse_role  # noqa: E402  (#72)


def _colour_source():
    """#73's modes (colour_source.py), imported late: it imports palette_cap, which imports this module."""
    from . import colour_source
    return colour_source


def cap_count(setting: str) -> Optional[int]:
    """#71: the number of key colours, or None when the cap is off."""
    return None if setting == CAP_OFF else int(setting)


def parse_choice(name: str, value: Any) -> str:
    if name == "cap":
        return parse_cap(value)
    choice = str(value or "").strip().lower()
    if name == "colour" and choice in ("default", "designed_bed"):
        choice = COLOUR_DESIGNED
    if choice not in CHOICES[name]:
        raise ValueError(f"{name} must be one of {', '.join(CHOICES[name])}")
    return choice


class PaletteSettings:
    """Which palette libraries the automatic show recalls (all off by default),
    and #71's cap on how many key colours the rig shows at once (3 by default)."""

    def __init__(self) -> None:
        self.persist_dir: Optional[Path] = None   # None (every test): nowhere
        self.colour = DEFAULTS["colour"]
        self.gobo = DEFAULTS["gobo"]
        self.position = DEFAULTS["position"]
        self.cap = DEFAULTS["cap"]
        # #73: where the palette's colours come from and what the tiers' energy leans
        # toward (colour_source.py). Saved in the same file; reported in their own
        # `source` block, not `as_dict`. #72's role (lead / follow) is read from them.
        cs = _colour_source()
        self.colour_source = cs.DEFAULT_COLOUR_SOURCE
        self.energy_source = cs.DEFAULT_ENERGY_SOURCE
        self.manual_colours: Tuple[str, ...] = cs.DEFAULT_MANUAL

    @property
    def role(self) -> str:
        """#72: follow while the colour source is the VJ app, else lead."""
        return "follow" if self.colour_source == _colour_source().FOLLOW_VJ else ROLE_DEFAULT

    @role.setter
    def role(self, value: str) -> None:
        """#72's role sets both sources: follow is the VJ app's colours and energy, lead neither."""
        self.colour_source, self.energy_source = _colour_source().role_sources(parse_role(value))

    def source_dict(self) -> Dict[str, Any]:
        """#73: the two source settings and the manual palette."""
        return {"colour_source": self.colour_source, "energy_source": self.energy_source,
                "manual_colours": list(self.manual_colours)}

    @property
    def cap_colours(self) -> Optional[int]:
        """#71: 2 or 3 key colours, or None when the cap is off."""
        return cap_count(self.cap)

    @property
    def colour_library(self) -> bool:
        return self.colour == COLOUR_LIBRARY

    @property
    def gobo_auto(self) -> bool:
        return self.gobo == GOBO_AUTO

    @property
    def position_focus(self) -> bool:
        return self.position == POSITION_FOCUS

    def as_dict(self) -> Dict[str, str]:
        return {"colour": self.colour, "gobo": self.gobo, "position": self.position, "cap": self.cap}

    def set(self, **changes: Any) -> Dict[str, str]:
        """Validates every value first: one bad value and nothing changes (ValueError).

        #72's `role` sets both sources (follow: follow_vj and follow_source; lead:
        lead and local). An `energy_source` sent with it wins over the role's. A
        `colour_source` sent with a role must agree with it."""
        cs = _colour_source()
        parsed: Dict[str, Any] = {}
        for name, value in changes.items():
            if value is None:
                continue
            if name == "role":
                parsed[name] = parse_role(value)
            elif name == "colour_source":
                parsed[name] = cs.parse_colour_source(value)
            elif name == "energy_source":
                parsed[name] = cs.parse_energy_source(value)
            elif name == "manual_colours":
                parsed[name] = cs.parse_manual_colours(value)
            elif name not in CHOICES:
                raise ValueError(f"unknown palette setting {name!r}")
            else:
                parsed[name] = parse_choice(name, value)
        if "role" in parsed and "colour_source" in parsed and \
                cs.role_sources(parsed["role"])[0] != parsed["colour_source"]:
            raise ValueError(f"role {parsed['role']} and colour_source {parsed['colour_source']} disagree "
                             f"(role follow is colour_source follow_vj; lead is lead)")
        changed = bool(parsed)
        if "role" in parsed:
            self.role = parsed.pop("role")           # both sources; an explicit one below wins
        for name, value in parsed.items():
            setattr(self, name, value)
        if changed:
            self.save()
        return self.as_dict()

    def file_dict(self) -> Dict[str, Any]:
        """What `palettes.json` holds: the settings, #72's role and #73's sources."""
        return {**self.as_dict(), "role": self.role, **self.source_dict()}

    def save(self) -> None:
        """Best effort: a read-only disk must not stop the show."""
        if self.persist_dir is None:
            return
        path = Path(self.persist_dir) / FILENAME
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.file_dict()))
            os.replace(tmp, path)
        except Exception as e:
            logger.warning("Could not save the palette settings to %s: %s", path, e)

    def load(self, data_dir: Path) -> None:
        """Take the remembered settings, and remember changes there from now on.
        A missing or unreadable file, or a bad value in it, is that setting's default."""
        cs = _colour_source()
        self.persist_dir = None
        values = dict(DEFAULTS)
        role = ROLE_DEFAULT
        colour_source = energy_source = None
        manual = cs.DEFAULT_MANUAL
        path = Path(data_dir) / FILENAME
        try:
            raw = json.loads(path.read_text())
            if isinstance(raw, dict):
                for name in CHOICES:
                    try:
                        values[name] = parse_choice(name, raw.get(name, DEFAULTS[name]))
                    except ValueError:
                        values[name] = DEFAULTS[name]
                try:
                    role = parse_role(raw.get("role", ROLE_DEFAULT))
                except ValueError:
                    role = ROLE_DEFAULT
                # #73: a file from before #73 has only the role, which gives both sources.
                try:
                    colour_source = cs.parse_colour_source(raw["colour_source"])
                except (KeyError, ValueError):
                    colour_source = None
                try:
                    energy_source = cs.parse_energy_source(raw["energy_source"])
                except (KeyError, ValueError):
                    energy_source = None
                try:
                    manual = cs.parse_manual_colours(raw["manual_colours"])
                except (KeyError, ValueError):
                    manual = cs.DEFAULT_MANUAL
        except FileNotFoundError:
            pass
        except Exception as e:
            logger.warning("Ignoring unreadable palette settings at %s: %s", path, e)
        self.colour, self.gobo, self.position = values["colour"], values["gobo"], values["position"]
        self.cap = values["cap"]
        self.role = role
        if colour_source is not None:
            self.colour_source = colour_source
        if energy_source is not None:
            self.energy_source = energy_source
        self.manual_colours = manual
        self.persist_dir = Path(data_dir)


# --- choosing from a library --------------------------------------------------------

CALM, MID, HIGH = 0, 1, 2
ALL_SECTIONS = ("intro", "verse", "buildup", "chorus", "drop", "breakdown", "bridge", "outro")


def _choose(entries: Sequence[Any], *, section: str, tier: int, avoid: Iterable[str]) -> Any:
    """The first entry made for this section and tier that is not one to avoid.

    Deterministic, so a show is repeatable: the library's own order is its
    preference. Falls back to the section alone, then the tier alone, then the
    whole library, and to an avoided entry only when nothing else is left.
    """
    avoid = set(avoid)
    section = str(section or "verse").lower()
    tier = max(CALM, min(HIGH, int(tier)))
    tiers = [
        [e for e in entries if section in e.sections and tier in e.tiers],
        [e for e in entries if section in e.sections],
        [e for e in entries if tier in e.tiers],
        list(entries),
    ]
    for pool in tiers:
        fresh = [e for e in pool if e.name not in avoid]
        if fresh:
            return fresh[0]
    for pool in tiers:
        if pool:
            return pool[0]
    return entries[0]


def _next_in(entries: Sequence[Any], current: Optional[str], *, section: str, tier: int,
             avoid: Iterable[str] = ()) -> Any:
    """For a change point inside a section: the next fitting entry after the current one."""
    section = str(section or "verse").lower()
    tier = max(CALM, min(HIGH, int(tier)))
    pool = [e for e in entries if section in e.sections and tier in e.tiers] or \
        [e for e in entries if section in e.sections] or list(entries)
    names = [e.name for e in pool]
    if current in names and len(pool) > 1:
        start = names.index(current) + 1
        ordered = pool[start:] + pool[:start]
        for e in ordered:
            if e.name != current and e.name not in set(avoid):
                return e
        return ordered[0] if ordered[0].name != current else ordered[1 % len(ordered)]
    return _choose(entries, section=section, tier=tier, avoid=set(avoid) | {current or ""})


# --- colour schemes ------------------------------------------------------------------


def _hsv(h: float, s: float = 1.0, v: float = 1.0) -> RGBt:
    r, g, b = colorsys.hsv_to_rgb((h % 360.0) / 360.0, s, v)
    return (round(r, 4), round(g, 4), round(b, 4))


@dataclass(frozen=True)
class ColourScheme:
    name: str
    label: str
    colours: Tuple[RGBt, ...]            # 2 (a pair) or 3 (a triad)
    sections: Tuple[str, ...]
    tiers: Tuple[int, ...]

    @property
    def kind(self) -> str:
        return "triad" if len(self.colours) >= 3 else "pair"

    def roles(self, turn: int) -> Tuple[RGBt, RGBt, RGBt]:
        """(beams, bed, bars) for a turn of the scheme. A colour change point
        turns it: the pair swaps which colour is on the beams and which on the
        bed; the triad moves every colour on by one."""
        n = len(self.colours)
        t = int(turn) % n
        beams = self.colours[t]
        bed = self.colours[(t + 1) % n]
        bars = self.colours[(t + 2) % n] if n >= 3 else beams
        return beams, bed, bars


# Designed schemes, in order of preference for the sections and tiers they name.
# Pairs sit a deliberate distance apart on the wheel (an analogous or split
# pair), triads are the classic three; none is a single colour.
COLOUR_SCHEMES: Tuple[ColourScheme, ...] = (
    ColourScheme("deep_blue_violet", "deep blue / violet", (_hsv(232), _hsv(275, 0.85)),
                 ("breakdown", "intro", "outro", "verse"), (CALM,)),
    ColourScheme("ocean", "ocean", (_hsv(200, 0.9), _hsv(180, 0.8, 0.9), _hsv(225, 1.0, 0.85)),
                 ("breakdown", "verse", "intro", "bridge"), (CALM, MID)),
    ColourScheme("teal_amber", "teal / amber", (_hsv(178, 0.9), _hsv(38)),
                 ("verse", "bridge", "chorus"), (CALM, MID)),
    ColourScheme("purple_gold", "purple / gold", (_hsv(280, 0.9), _hsv(45)),
                 ("verse", "chorus", "buildup"), (MID, HIGH)),
    ColourScheme("magenta_cyan", "magenta / cyan", (_hsv(310), _hsv(190)),
                 ("chorus", "buildup", "verse"), (MID, HIGH)),
    ColourScheme("neon", "neon", (_hsv(300), _hsv(180), _hsv(60)),
                 ("chorus", "drop"), (MID, HIGH)),
    ColourScheme("red_magenta", "red / magenta", (_hsv(0), _hsv(320)),
                 ("buildup", "drop"), (HIGH, MID)),
    ColourScheme("fire", "fire", (_hsv(0), _hsv(28), _hsv(48, 0.9)),
                 ("drop", "buildup"), (HIGH,)),
    ColourScheme("ice", "ice blue / white", (_hsv(195, 0.75), (0.92, 0.95, 1.0)),
                 ("drop", "chorus"), (HIGH,)),
)
SCHEMES_BY_NAME: Dict[str, ColourScheme] = {s.name: s for s in COLOUR_SCHEMES}


def choose_scheme(section: str, tier: int, avoid: Iterable[str] = ()) -> ColourScheme:
    """A section's scheme when it is first heard: one made for it, unlike the others in use."""
    return _choose(COLOUR_SCHEMES, section=section, tier=tier, avoid=avoid)


# --- gobo / beam palettes -----------------------------------------------------------

# Where a slot sits on a gobo wheel, as the channel's 0-1 value (from
# gobo_engine.GOBO_SLOTS). A typical wheel's layout, not a fixture's own: used
# only for a fixture whose profile has no gobo wheel table (D12c).
GOBO_SLOTS: Dict[str, float] = {
    "open": 0.0, "dots": 0.12, "star": 0.22, "spiral": 0.32, "breakup_organic": 0.42,
    "lines": 0.52, "grid": 0.62, "circle_breakup": 0.72, "sharp_cone": 0.82, "tight_spot": 0.92,
}
# A prism channel's value for "in" (a typical layout: the low range is out).
PRISM_IN = 0.5

# D12c: the meaning tags (fixture_library.gobo_wheel.TAGS) each palette gobo
# asks a fixture's own wheel for, most wanted first. A wheel with none of them
# still shows one of its static slots, never a shake or a scroll.
GOBO_MEANINGS: Dict[str, Tuple[str, ...]] = {
    "dots": ("dots", "texture"),
    "star": ("star", "sharp", "texture"),
    "spiral": ("spiral", "texture"),
    "breakup_organic": ("breakup", "texture"),
    "lines": ("lines", "grid", "texture"),
    "grid": ("grid", "lines", "texture"),
    "circle_breakup": ("breakup", "cone", "texture"),
    "sharp_cone": ("cone", "sharp"),
    "tight_spot": ("sharp", "cone"),
}
_GOBO_ORDER = tuple(GOBO_SLOTS)


@dataclass(frozen=True)
class BeamPalette:
    name: str
    label: str
    gobo_a: str                 # every other head in selection order takes a, the rest b
    gobo_b: str
    prism: bool
    sections: Tuple[str, ...]
    tiers: Tuple[int, ...]


BEAM_PALETTES: Tuple[BeamPalette, ...] = (
    BeamPalette("open", "open beams", "open", "open", False,
                ("breakdown", "intro", "outro"), (CALM,)),
    BeamPalette("soft_texture", "soft texture", "dots", "breakup_organic", False,
                ("verse", "breakdown", "intro", "bridge"), (CALM, MID)),
    BeamPalette("spiral_texture", "spiral texture", "spiral", "dots", False,
                ("verse", "chorus", "bridge"), (MID,)),
    BeamPalette("breakup", "breakups", "breakup_organic", "circle_breakup", False,
                ("buildup", "verse"), (MID, HIGH)),
    BeamPalette("star_beams", "star beams", "star", "lines", False,
                ("chorus", "buildup"), (MID, HIGH)),
    BeamPalette("sharp", "sharp beams", "sharp_cone", "tight_spot", False,
                ("drop", "chorus"), (HIGH,)),
    BeamPalette("aerial_prism", "aerial prism", "star", "star", True,
                ("drop", "chorus"), (HIGH,)),
)
BEAMS_BY_NAME: Dict[str, BeamPalette] = {p.name: p for p in BEAM_PALETTES}


def choose_beam(section: str, tier: int, avoid: Iterable[str] = ()) -> BeamPalette:
    return _choose(BEAM_PALETTES, section=section, tier=tier, avoid=avoid)


def next_beam(current: Optional[str], section: str, tier: int) -> BeamPalette:
    return _next_in(BEAM_PALETTES, current, section=section, tier=tier)


def _canonical(name: str) -> str:
    base, _, suffix = str(name).rpartition("_")
    return base if base and suffix.isdigit() else str(name)


def has_gobo(fixture: Any) -> bool:
    channels = getattr(fixture, "channels", None) or {}
    return any(_canonical(n) in ("gobo", "gobo2") for n in channels)


def has_prism(fixture: Any) -> bool:
    channels = getattr(fixture, "channels", None) or {}
    return any(_canonical(n) == "prism" for n in channels)


def gobo_fixtures(fixtures: Sequence[Any], selection: Sequence[Any]) -> List[str]:
    """The texture role: fixtures with a gobo wheel, in selection order (the
    order the rig's "all" group stores, never id or address). Fixtures the
    selection does not name follow, in the order given."""
    by_id = {str(getattr(f, "id", "")): f for f in fixtures}
    out: List[str] = []
    for fid in selection:
        fid = str(fid)
        if fid in by_id and fid not in out and has_gobo(by_id[fid]):
            out.append(fid)
    for fid, f in by_id.items():
        if fid not in out and has_gobo(f):
            out.append(fid)
    return out


Wheel = Tuple[float, float]           # (gobo value, prism value)
OPEN_WHEEL: Wheel = (0.0, 0.0)


def table_slot(table: Any, gobo: str, avoid: Optional[int] = None) -> Any:
    """D12c: the fixture's own static slot for a palette gobo, by meaning, or None for open."""
    if gobo == "open" or table is None:
        return None
    fallback = _GOBO_ORDER.index(gobo) if gobo in _GOBO_ORDER else 0
    return table.pick(GOBO_MEANINGS.get(gobo, ("texture",)), fallback=fallback, avoid=avoid)


def wheel_for(palette: Optional[BeamPalette], place: int, prism_ok: bool, table: Any = None) -> Wheel:
    """The (gobo, prism) levels a texture fixture's wheel is aimed at.

    Without a table (`gobo_table` on the fixture): the generic values, as in
    D12b. With one (D12c): the centre of the fixture's own static slot for the
    gobo's meaning, never a shake or scroll byte; the B gobo avoids the A
    gobo's slot so neighbours still differ; the prism goes in at the centre of
    the table's "in" range, and not at all when the table names none. Open is
    always `OPEN_WHEEL` (the profile home), whatever the table says."""
    if palette is None:
        return OPEN_WHEEL
    gobo = palette.gobo_a if place % 2 == 0 else palette.gobo_b
    want_prism = palette.prism and prism_ok
    if table is None:
        return (GOBO_SLOTS.get(gobo, 0.0), PRISM_IN if want_prism else 0.0)
    from app.services.fixture_library.gobo_wheel import byte_level

    avoid = None
    if place % 2 == 1 and palette.gobo_b != palette.gobo_a:
        first = table_slot(table, palette.gobo_a)
        avoid = first.index if first is not None else None
    slot = table_slot(table, gobo, avoid=avoid)
    gobo_level = byte_level(slot.centre) if slot is not None else 0.0
    prism_byte = table.prism_byte if want_prism else None
    return (gobo_level, byte_level(prism_byte) if prism_byte is not None else 0.0)


def slot_name(table: Any, level: float) -> Optional[str]:
    """D12c, for the status: the name of the slot a shown gobo level sits in."""
    if table is None or level <= 0.0:
        return None
    slot = table.slot_at(int(level * 255))
    return slot.name if slot is not None else None


class GoboGate:
    """The wheel each texture fixture shows, changed only in the dark or on a phrase start.

    `target` is what the palette asks for; `shown` is what goes out. A shown
    wheel takes its target on a frame where the fixture's final intensity is
    0 (after every dimmer layer; the move-in-black rule), or on the first
    frame of a phrase of the locked clock. Otherwise it waits, however long:
    a lit gobo never changes mid-phrase. Every wheel starts at its home (open),
    which is what the output sends while the engine does not command it.
    """

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.target: Dict[str, Wheel] = {}
        self.shown: Dict[str, Wheel] = {}
        self.changes_dark = 0
        self.changes_phrase = 0

    def aim(self, targets: Mapping[str, Wheel]) -> None:
        for fid, wheel in targets.items():
            self.target[str(fid)] = wheel
            self.shown.setdefault(str(fid), OPEN_WHEEL)

    @property
    def settled(self) -> bool:
        return all(self.shown.get(fid) == wheel for fid, wheel in self.target.items())

    @property
    def at_home(self) -> bool:
        return all(w == OPEN_WHEEL for w in self.shown.values())

    def waiting(self) -> List[str]:
        return [fid for fid, wheel in self.target.items() if self.shown.get(fid) != wheel]

    def step(self, levels: Mapping[str, float], phrase_start: bool) -> List[str]:
        """Apply the rule for one frame. `levels`: each fixture's final 0-1 intensity
        (0 when the master is 0). Returns the fixtures whose wheel changed."""
        changed = []
        for fid, wheel in self.target.items():
            if self.shown.get(fid) == wheel:
                continue
            dark = float(levels.get(fid, 1.0)) <= 0.0
            if dark or phrase_start:
                self.shown[fid] = wheel
                changed.append(fid)
                if dark:
                    self.changes_dark += 1
                else:
                    self.changes_phrase += 1
        return changed


# --- position palettes ---------------------------------------------------------------


@dataclass(frozen=True)
class PositionPalette:
    name: str                   # a key of live_looks.PALETTE_POSITIONS
    label: str
    sections: Tuple[str, ...]
    tiers: Tuple[int, ...]
    motion: Optional[str] = None   # forces the motion laid over it (the ceiling sweep sweeps)


POSITION_PALETTES: Tuple[PositionPalette, ...] = (
    PositionPalette("floor", "dance floor", ("breakdown", "verse", "intro", "outro"), (CALM, MID)),
    PositionPalette("dj_booth", "DJ booth", ("breakdown", "buildup", "intro", "verse"), (CALM, MID)),
    PositionPalette("audience", "audience", ("verse", "chorus", "drop"), (MID, HIGH)),
    PositionPalette("ceiling", "ceiling sweep", ("buildup", "chorus", "drop"), (MID, HIGH), motion="sweep"),
)
POSITIONS_BY_NAME: Dict[str, PositionPalette] = {p.name: p for p in POSITION_PALETTES}


def choose_position(section: str, tier: int, avoid: Iterable[str] = ()) -> PositionPalette:
    return _choose(POSITION_PALETTES, section=section, tier=tier, avoid=avoid)


def next_position(current: Optional[str], section: str, tier: int) -> PositionPalette:
    return _next_in(POSITION_PALETTES, current, section=section, tier=tier)


def palette_look_name(position: str, base_look: str) -> str:
    """The live_looks name of a position palette with a library look's motion
    and phase laid over it ("pal_audience_sweep_ripple"). A fly-out crosses
    between two of the looks' own positions, so on a palette it holds."""
    from . import live_looks

    palette = POSITIONS_BY_NAME.get(position)
    look = live_looks.look_of(base_look)
    motion = look.motion if look.motion in ("hold", "tilt", "sweep", "circle") else "hold"
    phase = look.phase
    if palette is not None and palette.motion:
        motion = palette.motion
    if motion == "hold":
        return f"pal_{position}_hold"
    return f"pal_{position}_{motion}_{phase}"


def anchors_from_targets(targets: Iterable[Any]) -> Dict[str, Any]:
    """The room's focus targets (focus_presets.targets.Target) the position
    palettes aim at: the DJ booth and dance floor points and the audience line.
    A target the room could not place is left out; the palette then uses the
    rig's own geometry."""
    out: Dict[str, Any] = {}
    for t in targets or ():
        if getattr(t, "skipped", ""):
            continue
        key = getattr(t, "key", "")
        if key == "dj_booth" and t.point:
            out["dj_booth"] = tuple(float(v) for v in t.point)
        elif key == "dance_floor" and t.point:
            out["floor"] = tuple(float(v) for v in t.point)
        elif key == "audience" and t.line:
            out["audience"] = (tuple(float(v) for v in t.line[0]), tuple(float(v) for v in t.line[1]))
    return out
