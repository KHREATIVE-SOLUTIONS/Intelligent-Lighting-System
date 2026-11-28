"""
grandMA2 look library effects
=============================

The app's own named looks (services/effects/look_library.py, as the live
renderer plays them through live_library.py, live_looks.py and live_dimmer.py)
as grandMA2 effects, one per look per group, so a programmer moving the show to
a desk gets "drop_fast_chase" and "moonlight_drift" by name and not only the
generic starter shapes.

What a look becomes
-------------------

An effect holds up to two parts of a look:

- Its movement, as the live renderer reads it (live_library.MOVEMENT_TO_LOOK
  into live_looks.LOOKS): a tilt is a sine on tilt, a sweep a sine on pan, a
  circle a sine on pan and a cosine on tilt. For fixtures with a pan and a tilt
  channel.
- Its dimmer effect (live_dimmer.dimmer_of): a chase, a circular chase or a ramp
  is a sine on the dimmer with its phase spread across the group; odd/even and
  kick/clap put neighbours half a cycle apart. For fixtures with a dimmer.

Sizes come from the look's amplitude times its section's size (the look's first
section; one the renderer has no motion for, such as "predrop", moves as a
verse does, as the renderer does), tilt capped at live_looks.TILT_MAX_DEG.
Speed is cycles a minute (EffectBPM) at REFERENCE_BPM: the look's speed over its
section's cycle for the movement, the look's chase beats for the dimmer.

Two limits, both the library's own, are applied before a number is written:

- No head is asked to turn faster than live_moves.MAX_PAN_DEG_PER_S and
  MAX_TILT_DEG_PER_S, with live_looks.SPEED_HEADROOM kept back: a movement that
  would is slowed (never quickened), as live_looks.speed_fit slows it live.
- No dimmer takes a fixture dark to bright and back more than
  live_dimmer.MAX_CYCLES_PER_S (2.5) times a second, with RATE_HEADROOM kept
  back: under the three flashes a second photosensitivity guidance draws its
  line at. Slowed by doubling its beats, as live_dimmer.fit_to_tempo does, then
  clamped where the number is written.

Never in an effect, on any look: brightness levels (base dimmer, chase
intensity), beat bumps, strobe and blinder modes (the app strobes only in the
first moments of a drop, under the venue's limit; a desk effect would strobe
for as long as it runs), colour (the library names how saturated and
contrasting a look is, and no colours, so there are no colour steps to write),
and fixture-group isolation.

A look with neither part (its movement flies between positions or holds one,
and its dimmer is level) cannot be an effect: it gets no number, and the file
header lists it with the reason.

Groups
------

An effect selects every fixture in the group that can take at least one of its
parts, in group order; each attribute line acts on the fixtures that have that
attribute. A group with no pan and tilt gets the dimmer part alone; one with no
dimmer the movement alone; an effect with nothing for the group is not stored.

Numbering
---------

The looks that can be effects are numbered in library order from 0 (their
slot); the i-th group of the MA2 script, counted from 0, is stored at

    Effect FIRST_LOOK_EFFECT + stride * i + slot     (501 + 64i + slot today)

where stride is the number of looks that can be effects. So Group 1 holds 501
to 564 and Group 2 565 to 628; an effect that is not stored keeps its number
empty. Effects stop at starter_effects.LAST_EFFECT (999): a group whose block
would pass it gets none, so seven groups get look effects today. The starter
effects run from Effect 101 up by three a group; on a rig with so many groups
that they reach 501, a look effect on a starter number is not stored. A change
to the library renumbers these: the header lists every slot.

`build_look_effects` gives the plain table, which is what the tests read;
`look_effects_script` writes it as grandMA2 command-line text. Not run on a
desk, and the keywords were not checked against the grandMA2 help:
docs/CONSOLE_EXPORT.md says what is unverified.
"""

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .ma2 import _label, _number, script_groups, selection
from .model import UNCONFIRMED_GROUP, ExportRig
from .starter_effects import (
    FIRST_EFFECT as STARTER_FIRST_EFFECT, LAST_EFFECT, MA2_EFFECT_KEYWORDS, MA2_FORMS, PAN_ATTRIBUTE,
    PER_GROUP as STARTER_PER_GROUP, REFERENCE_BPM, TILT_ATTRIBUTE, EffectLine, _line_commands, _phase,
    _reasons, _sentence,
)
from .starter_presets import MA2_ATTRIBUTES, NO_MODE, _profile

FIRST_LOOK_EFFECT = 501
DIMMER = MA2_ATTRIBUTES["dimmer"]
# The most a dimmer line may cycle, in flashes a second. The writer never goes past this.
FLASH_LIMIT_PER_S = 3.0

# How wide a dimmer pulse is (EffectWidth, a share of the cycle), against the
# library's chase spot. A Sin at width W is above half for W/2 of the cycle; the
# library's gaussian spot is above half for 2.355 x chase_width of the truss.
_SPOT_HALF_HEIGHT = 2.0 * math.sqrt(2.0 * math.log(2.0))
# The circular chase's (1 - |2w - 1|)^2 is above half for 1 - 1/sqrt(2) of the cycle.
_CIRCULAR_WIDTH = 100.0 * 2.0 * (1.0 - 1.0 / math.sqrt(2.0))

_FLY = ("its movement flies from one position to another; an MA2 effect moves around the "
        "position the fixtures hold and cannot cross to a new one")
_HOLD = "its movement holds a position; set that position on the desk"


def _library():
    """The look library and the live modules that read it. Imported here, not at the top:
    they load the effects engine, and a failure then leaves this one file out of the pack."""
    from app.services.effects import live_dimmer, live_library, live_looks, live_moves
    from app.services.effects.look_library import LOOK_LIBRARY
    return LOOK_LIBRARY, live_library, live_looks, live_dimmer, live_moves


# ---------------------------------------------------------------------------
# A look, as an effect, before any group
# ---------------------------------------------------------------------------

@dataclass
class LookShape:
    """What one library look becomes on a desk."""

    name: str
    slot: int = -1                       # place among the looks that can be effects; -1: none
    movement: Tuple[EffectLine, ...] = ()
    movement_bpm: float = 0.0
    movement_name: str = ""              # the live_looks movement, e.g. "columns_tilt_ripple"
    dimmer: Optional[EffectLine] = None
    dimmer_bpm: float = 0.0
    dimmer_name: str = ""                # e.g. "chase forward"
    # Neighbours half a cycle apart: the phase is start Thru start + 180 x (fixtures - 1).
    alternate_from: Optional[float] = None
    # How the effect differs from the live look, and parts of it left out of the effect.
    approximations: List[str] = field(default_factory=list)
    not_exported: List[str] = field(default_factory=list)
    slowed: List[str] = field(default_factory=list)
    reason: str = ""                     # why the look cannot be an effect at all

    @property
    def expressible(self) -> bool:
        return not self.reason


def _sine_peak_deg_per_s(bpm: float, amplitude_deg: float) -> float:
    """The fastest a sine of +/- amplitude turns a head, at bpm cycles a minute."""
    return 2.0 * math.pi * (bpm / 60.0) * abs(amplitude_deg)


def _movement(look: Any, shape: LookShape, live_library: Any, live_looks: Any, live_moves: Any) -> Optional[str]:
    """Fill in the movement part; return why there is none, or None."""
    name = live_library.MOVEMENT_TO_LOOK.get(look.movement_pattern)
    if name is None:
        return f"its movement '{look.movement_pattern}' is not one the app performs"
    motion_look = live_looks.LOOKS[name]
    shape.movement_name = name
    if motion_look.motion == "fly":
        return _FLY
    if motion_look.motion not in ("tilt", "sweep", "circle"):
        return _HOLD
    section = (look.sections or ["verse"])[0]
    motion = live_looks.SECTION_MOTION.get(section, live_looks.DEFAULT_MOTION)
    size = float(motion.size) * float(look.amplitude_factor)
    tilt = min(live_looks.TILT_MAX_DEG, live_looks.TILT_DEG * max(0.0, size))
    sweep = live_looks.SWEEP_DEG * max(0.0, size)
    cycle = max(0.5, float(motion.cycle_beats) / max(0.1, float(look.speed_factor)))
    bpm = REFERENCE_BPM / cycle

    # No head faster than it can turn: the same limit and headroom the renderer keeps.
    fit = 1.0
    uses = {"tilt": (False, True), "sweep": (True, False), "circle": (True, True)}[motion_look.motion]
    for used, amplitude, limit in ((uses[0], sweep, live_moves.MAX_PAN_DEG_PER_S),
                                   (uses[1], tilt, live_moves.MAX_TILT_DEG_PER_S)):
        asked = _sine_peak_deg_per_s(bpm, amplitude) if used else 0.0
        allowed = live_looks.SPEED_HEADROOM * float(limit)
        if asked > allowed > 0.0:
            fit = min(fit, allowed / asked)
    if fit < 1.0:
        shape.slowed.append(f"movement slowed to {_number(round(bpm * fit, 2))} cycles a minute from "
                            f"{_number(round(bpm, 2))} so no head turns faster than it can")
    shape.movement_bpm = round(bpm * fit, 2)

    spread = (0.0, 0.0)
    if motion_look.phase == "ripple":
        spread = (0.0, 180.0)
        shape.approximations.append("the library ripples each truss from its centre outward; here the half "
                                    "cycle runs across the group in its order")
    elif motion_look.phase == "rows":
        shape.approximations.append("the library puts alternate trusses half a cycle apart; here every head "
                                    "moves together (split the group by truss and add 180 to the second)")
    lines: List[EffectLine] = []
    if uses[0]:
        lines.append(EffectLine(PAN_ATTRIBUTE, "sin", -round(sweep, 2), round(sweep, 2), spread))
        shape.approximations.append("the library mirrors the two halves of a truss; here every head swings "
                                    "the same way")
    if uses[1]:
        lines.append(EffectLine(TILT_ATTRIBUTE, "cos" if motion_look.motion == "circle" else "sin",
                                -round(tilt, 2), round(tilt, 2), spread))
    shape.movement = tuple(lines)
    return None


def _dimmer(look: Any, shape: LookShape, live_dimmer: Any) -> Optional[str]:
    """Fill in the dimmer part; return why there is none, or None."""
    raw = str(getattr(look, "dimmer_effect", "") or "static").lower()
    if raw not in live_dimmer.EFFECTS:
        return f"its dimmer effect '{raw}' is not one the app performs"
    dl = live_dimmer.dimmer_of(look)
    if dl.effect == "static":
        return "its dimmer is level"
    fitted = live_dimmer.fit_to_tempo(dl, REFERENCE_BPM)
    bpm = REFERENCE_BPM * live_dimmer.cycles_per_beat(fitted)
    # The flash limit, held where the number is written, whatever came before.
    most = live_dimmer.RATE_HEADROOM * live_dimmer.MAX_CYCLES_PER_S * 60.0
    if fitted is not dl or bpm > most:
        shape.slowed.append(f"dimmer slowed to {_number(round(min(bpm, most), 2))} cycles a minute "
                            f"from {_number(round(REFERENCE_BPM * live_dimmer.cycles_per_beat(dl), 2))}: "
                            f"no fixture flashes more than {_number(live_dimmer.MAX_CYCLES_PER_S)} times a second")
    shape.dimmer_bpm = round(min(bpm, most), 2)
    effect, direction = dl.effect, dl.direction
    shape.dimmer_name = effect.replace("_", " ") + ("" if effect != "chase" else f" {direction.replace('_', ' ')}")

    width = 100.0
    spread = (0.0, 360.0)
    if effect == "chase":
        width = min(100.0, round(2.0 * _SPOT_HALF_HEIGHT * dl.width * 100.0))
        if direction == "bounce":
            shape.approximations.append("the library's chase bounces there and back; here it runs one way, "
                                        "as often past each fixture as the bounce")
        elif direction == "center_out":
            shape.approximations.append("the library's chase opens from the centre of each truss; here it "
                                        "runs from one end of the group to the other")
    elif effect == "circular":
        width = round(_CIRCULAR_WIDTH)
        shape.approximations.append("the library's circular chase goes round the whole rig; here it goes "
                                    "round the group in its order")
    elif effect == "ramp":
        spread = (0.0, 180.0)
        shape.approximations.append("the library's ramp is a soft bar sweeping across and back; here a sine "
                                    "runs half a cycle across the group")
    elif effect in ("odd_even", "kick_clap"):
        shape.alternate_from = 0.0 if effect == "odd_even" else 180.0
        shape.approximations.append("neighbours in group order swap; the library swaps neighbours along "
                                    "each truss, and with a crossing of a few frames, not a sine")
    elif effect == "left_right_kick":
        spread = (0.0, 180.0)
        shape.approximations.append("the library swaps the left and right halves of the rig; here the two "
                                    "ends of the group are half a cycle apart and the middle between")
    shape.dimmer = EffectLine(DIMMER, "sin", 0.0, 100.0, spread, width)
    return None


def look_shapes(looks: Optional[Sequence[Any]] = None) -> List[LookShape]:
    """Every library look as an effect, in library order, or why it cannot be one."""
    library, live_library, live_looks, live_dimmer, live_moves = _library()
    looks = library if looks is None else looks
    out: List[LookShape] = []
    slot = 0
    for look in looks:
        shape = LookShape(str(look.name))
        why_move = _movement(look, shape, live_library, live_looks, live_moves)
        why_dim = _dimmer(look, shape, live_dimmer)
        strobe = str(getattr(look, "strobe_mode", "") or "none").lower()
        if strobe != "none":
            shape.not_exported.append(f"strobe mode {strobe}")
        blinder = str(getattr(look, "blinder_mode", "") or "none").lower()
        if blinder != "none":
            shape.not_exported.append(f"blinder mode {blinder}")
        if why_move and why_dim:
            shape.reason = f"{why_move}, and {why_dim}"
            shape.approximations = []
        else:
            if why_move:
                shape.not_exported.append(f"movement: {why_move}")
            if why_dim and why_dim != "its dimmer is level":
                shape.not_exported.append(f"dimmer: {why_dim}")
            shape.slot = slot
            slot += 1
        out.append(shape)
    return out


# ---------------------------------------------------------------------------
# Per group
# ---------------------------------------------------------------------------

@dataclass
class LookEffect:
    shape: LookShape
    group_slot: int
    group_name: str
    number: int
    fixtures: List[int] = field(default_factory=list)
    lines: List[Tuple[EffectLine, float]] = field(default_factory=list)   # (line, cycles a minute)
    left_out: Dict[int, str] = field(default_factory=dict)
    assumed: Dict[int, str] = field(default_factory=dict)
    # A part of the look the group cannot take, and why.
    dropped: List[str] = field(default_factory=list)
    reason: str = ""

    @property
    def kind(self) -> str:
        return self.shape.name

    @property
    def stored(self) -> bool:
        return not self.reason

    @property
    def label(self) -> str:
        return f"{self.group_name} {self.shape.name}"


@dataclass
class LookEffects:
    shapes: List[LookShape]
    effects: List[LookEffect]
    stride: int
    skipped_groups: List[Dict[str, Any]] = field(default_factory=list)

    def effect(self, group_name: str, look: str) -> LookEffect:
        return next(e for e in self.effects if e.group_name == group_name and e.kind == look)

    @property
    def not_expressible(self) -> List[LookShape]:
        return [s for s in self.shapes if not s.expressible]


def starter_numbers(group_count: int) -> Set[int]:
    """The effect numbers the starter effects take on a rig with this many script groups."""
    taken: Set[int] = set()
    for index in range(group_count):
        first = STARTER_FIRST_EFFECT + STARTER_PER_GROUP * index
        if first + STARTER_PER_GROUP - 1 > LAST_EFFECT:
            break
        taken.update(range(first, first + STARTER_PER_GROUP))
    return taken


def _has_movement(channels: Optional[Dict[str, Any]]) -> bool:
    return channels is not None and "pan" in channels and "tilt" in channels


def _has_dimmer(channels: Optional[Dict[str, Any]]) -> bool:
    return channels is None or "dimmer" in channels


def _for_group(effect: LookEffect, members: Sequence[int], channels: Dict[int, Optional[Dict[str, Any]]]) -> None:
    shape = effect.shape
    movers = [n for n in members if _has_movement(channels.get(n))] if shape.movement else []
    dimmers = [n for n in members if _has_dimmer(channels.get(n))] if shape.dimmer else []
    if shape.movement and not movers:
        effect.dropped.append("movement: no fixture in the group is known to have pan and tilt channels")
    if shape.dimmer and not dimmers:
        effect.dropped.append("dimmer: no fixture in the group has a dimmer channel")
    if not movers and not dimmers:
        effect.reason = "; ".join(d.split(": ", 1)[1] for d in effect.dropped)
        return
    taking = set(movers) | set(dimmers)
    for number in members:
        if number not in taking:
            ch = channels.get(number)
            if ch is None:
                effect.left_out[number] = NO_MODE + "; it is not taken for a moving head"
            elif shape.movement and shape.dimmer:
                effect.left_out[number] = "it has no dimmer channel and no pan and tilt channels"
            elif shape.movement:
                missing = [t for t in ("pan", "tilt") if t not in ch]
                effect.left_out[number] = "it has no " + " and no ".join(missing) + " channel"
            else:
                effect.left_out[number] = "it has no dimmer channel"
            continue
        effect.fixtures.append(number)
        if channels.get(number) is None:
            effect.assumed[number] = NO_MODE + "; a dimmer is assumed"
        elif movers and dimmers and (number in movers) != (number in dimmers):
            effect.assumed[number] = ("only the dimmer line acts on it: it has no pan and tilt"
                                      if number in dimmers else "only the movement acts on it: it has no dimmer")
    if movers:
        effect.lines += [(line, shape.movement_bpm) for line in shape.movement]
    if dimmers:
        line = shape.dimmer
        if shape.alternate_from is not None:
            start = shape.alternate_from
            line = EffectLine(line.attribute, line.form, line.low, line.high,
                              (start, start + 180.0 * (len(effect.fixtures) - 1)), line.width)
        effect.lines.append((line, shape.dimmer_bpm))


def build_look_effects(
    rows: Sequence[Any], export: ExportRig, first_group: int = 1, looks: Optional[Sequence[Any]] = None,
) -> LookEffects:
    """The look library effects for each group the MA2 script stores. `looks` defaults to the library."""
    first_group = max(1, int(first_group))
    shapes = look_shapes(looks)
    usable = [s for s in shapes if s.expressible]
    stride = len(usable)
    by_key = {f.key: f for f in export.fixtures}
    channels: Dict[int, Optional[Dict[str, Any]]] = {}
    for rf in rows:
        exported = by_key.get(f"fixture-{rf.id}")
        if exported is not None:
            channels[exported.number] = _profile(rf).channels
    groups = script_groups(rig=export)
    starter = starter_numbers(len(groups))
    starter_last = max(starter) if starter else 0
    out = LookEffects(shapes, [], stride)
    if not stride:
        return out
    for index, group in enumerate(groups):
        slot = first_group + index
        first = FIRST_LOOK_EFFECT + stride * index
        if group.name == UNCONFIRMED_GROUP:
            out.skipped_groups.append({"group": slot, "name": group.name,
                                       "reason": "it marks guessed positions; it is not a group to busk"})
            continue
        if first + stride - 1 > LAST_EFFECT:
            out.skipped_groups.append({"group": slot, "name": group.name,
                                       "reason": f"no effect number left: effects stop at Effect {LAST_EFFECT}"})
            continue
        for shape in usable:
            effect = LookEffect(shape, slot, group.name, first + shape.slot)
            if effect.number in starter:
                effect.reason = (f"Effect {effect.number} is a starter effect's number on this rig "
                                 f"(starter effects run from Effect {STARTER_FIRST_EFFECT} to {starter_last})")
            else:
                _for_group(effect, group.numbers, channels)
            out.effects.append(effect)
    return out


# ---------------------------------------------------------------------------
# As grandMA2 command-line text
# ---------------------------------------------------------------------------

def _parts(shape: LookShape) -> str:
    parts = []
    if shape.movement:
        kinds = {PAN_ATTRIBUTE: "pan", TILT_ATTRIBUTE: "tilt"}
        parts.append(" and ".join(kinds[line.attribute] for line in shape.movement)
                     + f" ({shape.movement_name}) at {_number(shape.movement_bpm)}")
    if shape.dimmer:
        parts.append(f"dimmer {shape.dimmer_name} at {_number(shape.dimmer_bpm)}")
    return "; ".join(parts)


def _ranges(numbers: Sequence[int]) -> str:
    return selection(sorted(numbers)).replace(" + ", ", ")


def look_effects_script(rig: ExportRig, effects: LookEffects, notes: bool = True) -> str:
    """The look library effects as grandMA2 command-line text, one command a line.

        ClearAll
        Group 1
        Attribute "Tilt"
        EffectForm "Sin"
        EffectLow -11.7
        EffectHigh 11.7
        EffectBPM 2
        EffectPhase 0
        EffectWidth 100
        Store Effect 501 /overwrite
        Label Effect 501 "Dance Floor Spots slow_breathe_deep"

    A whole group is selected with `Group N`; an effect that leaves some of
    the group out selects the rest by fixture number, in group order.
    """
    out: List[str] = []

    def note(text: str = "") -> None:
        if notes:
            out.append(f"# {text}".rstrip())

    stride = effects.stride
    note(f"{rig.name}: grandMA2 look library effects (the app's own named looks, per group)")
    note("Exported by the Intelligent Lighting System. Not run on a desk: read before you paste.")
    if rig.disclaimer:
        note(rig.disclaimer)
    note("Lines starting with # are notes, not commands. Paste this after the MA2 script (it stores")
    note("the groups and patches the fixture ids), and after the starter effects file if you use it.")
    note("It uses no preset and no executor.")
    note(f"Numbering, for the i-th group of the script counted from 0: Effect {FIRST_LOOK_EFFECT} + {stride}i + slot,")
    note(f"  slots below. Effects stop at {LAST_EFFECT}, so "
         f"{max(0, (LAST_EFFECT - FIRST_LOOK_EFFECT + 1) // stride) if stride else 0} groups get them. "
         f"The starter effects are from {STARTER_FIRST_EFFECT}, three a group.")
    note(f"Speeds are cycles a minute at {_number(REFERENCE_BPM)} BPM. No head is asked to turn faster than it "
         "can, and no dimmer")
    live_dimmer = _library()[3]
    note(f"  flashes a fixture more than {_number(live_dimmer.MAX_CYCLES_PER_S)} times a second (the library's "
         f"limit, under {_number(FLASH_LIMIT_PER_S)}).")
    fastest = max((s.dimmer_bpm for s in effects.shapes if s.dimmer and s.expressible), default=0.0)
    if fastest:
        safe = FLASH_LIMIT_PER_S * 60.0 / fastest * REFERENCE_BPM
        note(f"  Run from a speed master, keep it under {_number(math.floor(safe))} BPM: above that the fastest "
             f"dimmer effect here passes {_number(FLASH_LIMIT_PER_S)} flashes a second.")
    note("Pan and tilt sizes are degrees either side of the position the fixtures hold: set a position first.")
    note("Never in an effect: brightness levels, beat bumps, strobe and blinder modes (the app strobes only")
    note("  at the front of a drop, under the venue's limit), colour (the library names saturation and")
    note("  contrast, not colours, so there are no colour steps), and which fixture groups a look lights.")
    note("Effect keywords used: " + ", ".join(MA2_EFFECT_KEYWORDS.values()) + ". Forms by name: "
         + ", ".join(f'"{v}"' for v in MA2_FORMS.values()) + ".")
    note("  Not checked against the grandMA2 help or a desk: try one effect on your desk's software first.")
    note("Each effect is stored with /overwrite and replaces an effect already at that number.")
    note("Slots (look: what it moves, cycles a minute):")
    for shape in effects.shapes:
        if shape.expressible:
            note(f"  +{shape.slot} {shape.name}: {_parts(shape)}")
    if effects.not_expressible:
        note("Looks that cannot be an MA2 effect (no number):")
    for shape in effects.not_expressible:
        note(f"  {shape.name}: {_sentence(shape.reason)}")
    for item in effects.skipped_groups:
        note(f"Group {item['group']} {item['name']}: no look effects. {_sentence(item['reason'])}")
    by_reason: Dict[Tuple[int, str, str], List[int]] = {}
    for e in effects.effects:
        if not e.stored:
            by_reason.setdefault((e.group_slot, e.group_name, e.reason), []).append(e.number)
    if by_reason:
        note("Not stored:")
    for (slot, name, why), numbers in by_reason.items():
        note(f"  Group {slot} {name}, Effect {_ranges(numbers)}: {why}.")

    stored = False
    for e in effects.effects:
        if not e.stored:
            continue
        stored = True
        note()
        whole = not e.left_out
        note(f"Effect {e.number} {e.label}, Group {e.group_slot}: "
             + ("the whole group." if whole else f"fixture {selection(e.fixtures)}."))
        for text in e.shape.approximations:
            note(f"  approximate: {text}")
        for text in e.shape.slowed:
            note(f"  {text}")
        for text in e.dropped:
            note(f"  left out, {text}")
        if e.shape.not_exported:
            note("  not in the effect: " + "; ".join(e.shape.not_exported))
        for sel, why in _reasons(e.left_out):
            note(f"  fixture {sel} left out: {why}")
        for sel, what in _reasons(e.assumed):
            note(f"  fixture {sel}: {what}")
        out += ["ClearAll", f"Group {e.group_slot}" if whole else f"Fixture {selection(e.fixtures)}"]
        for line, bpm in e.lines:
            out += _line_commands(line, bpm)
        out += [f"Store Effect {e.number} /overwrite", f'Label Effect {e.number} "{_label(e.label)}"']
    if stored:
        out.append("ClearAll")
    out.append("")
    return "\n".join(out)
