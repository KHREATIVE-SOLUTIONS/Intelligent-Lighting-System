"""
grandMA2 starter effects
========================

Up to three effects per fixture group, stored in the Effects pool, so a
programmer has movement and a dimmer wave on day one. The shapes are the look
library's own (services/effects/live_looks.py and live_dimmer.py):

- Dimmer Wave: a sine on the dimmer, 0 to 100, phase spread 0 Thru 360 across
  the group, so the group reads as a chase (live_dimmer's chase: one pass
  every 4 beats). For every fixture in the group with a dimmer channel; a
  fixture with no DMX mode has a dimmer assumed, as in the starter presets.
- Circle: a sine on pan (+/- SWEEP_DEG) and a cosine on tilt (+/- TILT_DEG),
  every head together (the library's symmetric_circle is columns_circle_unison).
- Tilt Wave: a sine on tilt (+/- TILT_DEG), phase spread 0 Thru 180 across the
  group (the library's ripple, which spreads heads over half a cycle), a
  ballyhoo-style wave.

Circle and Tilt Wave are for fixtures whose profile has both a pan and a tilt
channel. A fixture with no DMX mode is not taken for a moving head: its
channels are not known.

Speed is in cycles a minute (EffectBPM): one cycle every CYCLE_BEATS beats at
REFERENCE_BPM, the library's chorus cycle. Sizes are degrees either side of the
position the programmer already holds.

Numbering is fixed by the group's place in the script's group list (the i-th
group, counted from 0, is stored at Group first_group + i):

    Dimmer Wave: Effect 101 + 3i
    Circle:      Effect 102 + 3i
    Tilt Wave:   Effect 103 + 3i

so Group 1 gets Effect 101 to 103, Group 2 gets 104 to 106, and an effect or
group that is skipped keeps its numbers empty. The MA2 script, the starter
presets and the starter cues store no effects, so nothing here lands on
anything they store. Effects stop at LAST_EFFECT. No effect is put on an
executor: the cue lists hold Executor 1.101 to 1.190 and the ten left on the
page are too few for one per effect.

Effects select fixtures by number and refer to no preset, so this file does
not need the starter presets.

`build_starter_effects` gives the plain table, which is what the tests read;
`starter_effects_script` writes it as grandMA2 command-line text. Not run on a
desk, and the effect keywords were not checked against the grandMA2 help:
docs/CONSOLE_EXPORT.md says what is unverified.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .ma2 import _label, _number, script_groups, selection
from .model import UNCONFIRMED_GROUP, ExportRig
from .starter_presets import MA2_ATTRIBUTES, NO_MODE, _profile

# The look library's sizes and timing, copied so this writer does not load the
# effects engine. tests/unit/test_console_export_starter_effects.py holds them
# to the library's values.
TILT_DEG = 18.0          # live_looks.TILT_DEG
SWEEP_DEG = 28.0         # live_looks.SWEEP_DEG
CYCLE_BEATS = 4.0        # live_looks.SECTION_MOTION["chorus"].cycle_beats, live_dimmer chase beats
RIPPLE_SPREAD_DEG = 180.0  # live_looks._phase: a ripple spreads the heads over pi
REFERENCE_BPM = 128.0    # the tempo live_dimmer reasons at
EFFECT_BPM = REFERENCE_BPM / CYCLE_BEATS   # cycles a minute: 32

FIRST_EFFECT = 101
# The last effect number used. Not checked against a desk's pool size.
LAST_EFFECT = 999
PER_GROUP = 3

# The effect keywords and form names, one table so a desk that reads them
# otherwise is one edit. Not checked against the grandMA2 help or a desk.
MA2_EFFECT_KEYWORDS: Dict[str, str] = {
    "form": "EffectForm", "low": "EffectLow", "high": "EffectHigh",
    "bpm": "EffectBPM", "phase": "EffectPhase", "width": "EffectWidth",
}
MA2_FORMS: Dict[str, str] = {"sin": "Sin", "cos": "Cos"}
PAN_ATTRIBUTE = "Pan"
TILT_ATTRIBUTE = "Tilt"


# ---------------------------------------------------------------------------
# The table
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class EffectLine:
    """One attribute's part of an effect."""

    attribute: str       # the MA2 attribute name, e.g. "Pan"
    form: str            # a key of MA2_FORMS
    low: float
    high: float
    phase: Tuple[float, float]   # (from, to) across the selection; equal for no spread
    width: float = 100.0


@dataclass(frozen=True)
class EffectShape:
    name: str
    needs: Tuple[str, ...]       # channel types every fixture in it must have
    lines: Tuple[EffectLine, ...]


DIMMER_WAVE = EffectShape("Dimmer Wave", ("dimmer",), (
    EffectLine(MA2_ATTRIBUTES["dimmer"], "sin", 0.0, 100.0, (0.0, 360.0)),
))
CIRCLE = EffectShape("Circle", ("pan", "tilt"), (
    EffectLine(PAN_ATTRIBUTE, "sin", -SWEEP_DEG, SWEEP_DEG, (0.0, 0.0)),
    EffectLine(TILT_ATTRIBUTE, "cos", -TILT_DEG, TILT_DEG, (0.0, 0.0)),
))
TILT_WAVE = EffectShape("Tilt Wave", ("pan", "tilt"), (
    EffectLine(TILT_ATTRIBUTE, "sin", -TILT_DEG, TILT_DEG, (0.0, RIPPLE_SPREAD_DEG)),
))
SHAPES: Tuple[EffectShape, ...] = (DIMMER_WAVE, CIRCLE, TILT_WAVE)


@dataclass
class StarterEffect:
    shape: EffectShape
    group_slot: int
    group_name: str
    number: int
    # Fixtures the effect runs on, in group order.
    fixtures: List[int] = field(default_factory=list)
    # Group fixtures it leaves out, and why.
    left_out: Dict[int, str] = field(default_factory=dict)
    # Fixtures in it on an assumption, and what was assumed.
    assumed: Dict[int, str] = field(default_factory=dict)
    # Why the effect is not stored at all; empty when it is.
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
class StarterEffects:
    effects: List[StarterEffect]
    # Groups given no effects at all: {"group": slot, "name": ..., "reason": ...}.
    skipped_groups: List[Dict[str, Any]] = field(default_factory=list)

    def effect(self, group_name: str, kind: str) -> StarterEffect:
        return next(e for e in self.effects if e.group_name == group_name and e.kind == kind)


def _why_not(shape: EffectShape, channels: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    """(why the fixture cannot take the shape, what is assumed if it can)."""
    if channels is None:
        if shape.needs == ("dimmer",):
            return "", NO_MODE + "; a dimmer is assumed"
        return NO_MODE + "; it is not taken for a moving head", ""
    missing = [t for t in shape.needs if t not in channels]
    if not missing:
        return "", ""
    if shape.needs == ("dimmer",):
        return "it has no dimmer channel", ""
    return "it has no " + " and no ".join(missing) + " channel", ""


def build_starter_effects(rows: Sequence[Any], export: ExportRig, first_group: int = 1) -> StarterEffects:
    """The starter effects for each group the MA2 script stores, from the fixtures' profile channels."""
    first_group = max(1, int(first_group))
    by_key = {f.key: f for f in export.fixtures}
    channels: Dict[int, Optional[Dict[str, Any]]] = {}
    for rf in rows:
        exported = by_key.get(f"fixture-{rf.id}")
        if exported is not None:
            channels[exported.number] = _profile(rf).channels
    out = StarterEffects([])
    for index, group in enumerate(script_groups(rig=export)):
        slot = first_group + index
        first = FIRST_EFFECT + PER_GROUP * index
        if group.name == UNCONFIRMED_GROUP:
            out.skipped_groups.append({"group": slot, "name": group.name,
                                       "reason": "it marks guessed positions; it is not a group to busk"})
            continue
        if first + PER_GROUP - 1 > LAST_EFFECT:
            out.skipped_groups.append({"group": slot, "name": group.name,
                                       "reason": f"no effect number left: effects stop at Effect {LAST_EFFECT}"})
            continue
        for offset, shape in enumerate(SHAPES):
            effect = StarterEffect(shape, slot, group.name, first + offset)
            for number in group.numbers:
                why, assumed = _why_not(shape, channels.get(number))
                if why:
                    effect.left_out[number] = why
                    continue
                effect.fixtures.append(number)
                if assumed:
                    effect.assumed[number] = assumed
            if not effect.fixtures:
                effect.reason = ("no fixture in the group has a dimmer channel" if shape is DIMMER_WAVE
                                 else "no fixture in the group is known to have pan and tilt channels")
            out.effects.append(effect)
    return out


# ---------------------------------------------------------------------------
# As grandMA2 command-line text
# ---------------------------------------------------------------------------

def _sentence(text: str) -> str:
    return f"{text[:1].upper()}{text[1:]}."


def _reasons(by_fixture: Dict[int, str]) -> List[Tuple[str, str]]:
    by_reason: Dict[str, List[int]] = {}
    for number in sorted(by_fixture):
        by_reason.setdefault(by_fixture[number], []).append(number)
    return [(selection(numbers), why) for why, numbers in by_reason.items()]


def _phase(phase: Tuple[float, float]) -> str:
    start, end = phase
    return _number(start) if start == end else f"{_number(start)} Thru {_number(end)}"


def _line_commands(line: EffectLine, bpm: float = EFFECT_BPM) -> List[str]:
    """One effect line's commands. `bpm` is cycles a minute; the starter effects all run at EFFECT_BPM."""
    k = MA2_EFFECT_KEYWORDS
    return [
        f'Attribute "{line.attribute}"',
        f'{k["form"]} "{MA2_FORMS[line.form]}"',
        f"{k['low']} {_number(line.low)}",
        f"{k['high']} {_number(line.high)}",
        f"{k['bpm']} {_number(bpm)}",
        f"{k['phase']} {_phase(line.phase)}",
        f"{k['width']} {_number(line.width)}",
    ]


def starter_effects_script(rig: ExportRig, effects: StarterEffects, notes: bool = True) -> str:
    """The starter effects as grandMA2 command-line text, one command a line.

        ClearAll
        Group 1
        Attribute "Dim"
        EffectForm "Sin"
        EffectLow 0
        EffectHigh 100
        EffectBPM 32
        EffectPhase 0 Thru 360
        EffectWidth 100
        Store Effect 101 /overwrite
        Label Effect 101 "Dance Floor Spots Dimmer Wave"

    A whole group is selected with `Group N`; an effect that leaves some of
    the group out selects the rest by fixture number, in group order.
    """
    out: List[str] = []

    def note(text: str = "") -> None:
        if notes:
            out.append(f"# {text}".rstrip())

    note(f"{rig.name}: grandMA2 starter effects (dimmer wave, circle, tilt wave, per group)")
    note("Exported by the Intelligent Lighting System. Not run on a desk: read before you paste.")
    if rig.disclaimer:
        note(rig.disclaimer)
    note("Lines starting with # are notes, not commands. Paste this after the MA2 script (it stores")
    note("the groups and patches the fixture ids). It uses no preset, so it does not need the starter")
    note("presets; paste it after the starter cues file if you use that too.")
    note("Numbering, for the i-th group of the script counted from 0:")
    note(f"  Dimmer Wave at Effect {FIRST_EFFECT} + 3i, Circle at Effect {FIRST_EFFECT + 1} + 3i, "
         f"Tilt Wave at Effect {FIRST_EFFECT + 2} + 3i.")
    note(f"  Effects stop at {LAST_EFFECT}. No effect is put on an executor: assign them on the desk.")
    note(f"Dimmer Wave: sine 0-100 on the dimmer, phase 0 Thru 360 across the group. Circle: sine on pan "
         f"+/-{_number(SWEEP_DEG)},")
    note(f"  cosine on tilt +/-{_number(TILT_DEG)}, every head together. Tilt Wave: sine on tilt "
         f"+/-{_number(TILT_DEG)}, phase 0 Thru {_number(RIPPLE_SPREAD_DEG)}.")
    note(f"Speed {_number(EFFECT_BPM)} cycles a minute: one cycle every {_number(CYCLE_BEATS)} beats at "
         f"{_number(REFERENCE_BPM)} BPM. Pan and tilt sizes are degrees either side")
    note("  of the position the fixtures hold, so set a position first. Circle and Tilt Wave are for")
    note("  fixtures with pan and tilt channels only.")
    note("Effect keywords used: " + ", ".join(MA2_EFFECT_KEYWORDS.values()) + ".")
    note("  Forms by name: " + ", ".join(f'"{v}"' for v in MA2_FORMS.values())
         + ". Not checked against the grandMA2 help or a desk:")
    note("  try one effect on your desk's software before you paste the rest.")
    note("Each effect is stored with /overwrite and replaces an effect already at that number.")
    for item in effects.skipped_groups:
        note(f"Group {item['group']} {item['name']}: no effects. {_sentence(item['reason'])}")
    not_stored = [e for e in effects.effects if not e.stored]
    if not_stored:
        note("Left out (details under each effect below):")
    for e in not_stored:
        note(f"  Effect {e.number} {e.label}: not stored. {_sentence(e.reason)}")

    stored = False
    for e in effects.effects:
        note()
        head = f"Effect {e.number} {e.label}, Group {e.group_slot}"
        if not e.stored:
            note(f"{head}: not stored. {_sentence(e.reason)}")
        else:
            whole = not e.left_out
            note(f"{head}: " + ("the whole group." if whole else f"fixture {selection(e.fixtures)}."))
        for sel, why in _reasons(e.left_out):
            note(f"  fixture {sel} left out: {why}")
        for sel, what in _reasons(e.assumed):
            note(f"  fixture {sel}: {what}")
        if not e.stored:
            continue
        stored = True
        out += ["ClearAll", f"Group {e.group_slot}" if not e.left_out else f"Fixture {selection(e.fixtures)}"]
        for line in e.shape.lines:
            out += _line_commands(line)
        out += [f"Store Effect {e.number} /overwrite", f'Label Effect {e.number} "{_label(e.label)}"']
    if stored:
        out.append("ClearAll")
    out.append("")
    return "\n".join(out)
