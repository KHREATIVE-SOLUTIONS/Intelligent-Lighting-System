"""
grandMA2 starter cue lists
==========================

Two small cue lists per fixture group, built on the starter presets
(starter_presets.py) and the groups the MA2 script stores (ma2.script_groups),
so a programmer has something on an executor on day one:

- Colour: one cue per colour in COLOUR_CHASE (Red, Amber, Green, Cyan, Blue,
  Magenta), each `At Preset 4.x`. No intensity is in these cues.
- Dimmer: one cue per level in DIMMER_CHASE (Full, 50, Out), each
  `At Preset 1.x`.

Numbering is fixed by the group's place in the script's group list (the i-th
group, counted from 0, is stored at Group first_group + i):

    colour: Sequence 101 + 2i on Executor 1.(101 + 2i)
    dimmer: Sequence 102 + 2i on Executor 1.(102 + 2i)

so Group 1 gets Sequence and Executor 101 and 102, Group 2 gets 103 and 104, and
a group that is skipped keeps its numbers empty. The MA2 script and the
starter presets store no sequences and no executors, so nothing here lands on
anything they store. Executors stop at 1.190 (LAST_EXECUTOR): a group past that
gets no cue lists and is listed with why.

A preset is used in a group's cue list only if it holds every fixture in the
group that takes that kind of preset at all; otherwise a fixture would keep
the last cue's value without anyone saying so. A cue list with fewer than two
cues is not stored. Every group, cue list and preset left out is named in the
notes with the reason.

`build_starter_cues` gives the plain table, which is what the tests read;
`starter_cues_script` writes it as grandMA2 command-line text. Not run on a
desk: docs/CONSOLE_EXPORT.md says what is unverified.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Sequence, Tuple

from .ma2 import _label, script_groups, selection
from .model import UNCONFIRMED_GROUP, ExportRig
from .starter_presets import COLOUR_POOL, DIMMER_POOL, StarterPreset, StarterPresets

COLOUR_CHASE: Tuple[str, ...] = ("Red", "Amber", "Green", "Cyan", "Blue", "Magenta")
DIMMER_CHASE: Tuple[str, ...] = ("Full", "50", "Out")

FIRST_SEQUENCE = 101
EXECUTOR_PAGE = 1
FIRST_EXECUTOR = 101
# The last executor number used. Not checked against a desk's executor range.
LAST_EXECUTOR = 190
# A cue list with fewer cues than this is not a chase and is not stored.
MIN_CUES = 2

KINDS: Tuple[Tuple[str, int, Tuple[str, ...]], ...] = (
    ("Colour", COLOUR_POOL, COLOUR_CHASE),
    ("Dimmer", DIMMER_POOL, DIMMER_CHASE),
)


# ---------------------------------------------------------------------------
# The table
# ---------------------------------------------------------------------------

@dataclass
class StarterCue:
    number: int
    preset: str          # "4.3"
    name: str            # "Red"


@dataclass
class StarterCueList:
    kind: str            # "Colour" or "Dimmer"
    group_slot: int
    group_name: str
    sequence: int
    executor: int        # on EXECUTOR_PAGE
    cues: List[StarterCue] = field(default_factory=list)
    # Presets in the chase that were not used, as (preset number, name, why).
    unused: List[Tuple[str, str, str]] = field(default_factory=list)
    # Group fixtures that take no preset of this kind, and why.
    left_out: Dict[int, str] = field(default_factory=dict)
    # Why the cue list is not stored at all; empty when it is.
    reason: str = ""

    @property
    def stored(self) -> bool:
        return not self.reason

    @property
    def executor_number(self) -> str:
        return f"{EXECUTOR_PAGE}.{self.executor}"

    @property
    def label(self) -> str:
        return f"{self.group_name} {self.kind}"


@dataclass
class StarterCues:
    cue_lists: List[StarterCueList]
    # Groups given no cue lists at all: {"group": slot, "name": ..., "reason": ...}.
    skipped_groups: List[Dict[str, Any]] = field(default_factory=list)

    def cue_list(self, group_name: str, kind: str) -> StarterCueList:
        return next(c for c in self.cue_lists if c.group_name == group_name and c.kind == kind)


def _pool(table: StarterPresets, pool: int) -> List[StarterPreset]:
    return [p for p in table.presets if p.pool == pool]


def _cue_list(kind: str, pool: int, chase: Sequence[str], members: Sequence[int],
              table: StarterPresets, base: StarterCueList) -> StarterCueList:
    presets = _pool(table, pool)
    takes = {n for n in members if any(n in p.values for p in presets)}
    for number in members:
        if number not in takes:
            # Every preset of the pool left it out; the first says why.
            why = next((p.skipped[number] for p in presets if number in p.skipped),
                       "it is in no starter preset")
            base.left_out[number] = why
    if not takes:
        base.reason = f"no fixture in the group is in any {kind.lower()} preset"
        return base
    for name in chase:
        preset = table.preset(name)
        missing = sorted(takes - set(preset.values))
        if missing:
            base.unused.append((preset.number, preset.name, f"fixture {selection(missing)} not in it"))
            continue
        base.cues.append(StarterCue(len(base.cues) + 1, preset.number, preset.name))
    if len(base.cues) < MIN_CUES:
        base.reason = (f"only {len(base.cues)} of its {kind.lower()} presets hold every fixture in the group "
                       f"that takes {kind.lower()}; a cue list needs {MIN_CUES}")
        base.cues = []
    return base


def build_starter_cues(rig: ExportRig, table: StarterPresets, first_group: int = 1) -> StarterCues:
    """The starter cue lists for each group the MA2 script stores, from the starter preset table."""
    first_group = max(1, int(first_group))
    out = StarterCues([])
    for index, group in enumerate(script_groups(rig)):
        slot = first_group + index
        sequence = FIRST_SEQUENCE + 2 * index
        executor = FIRST_EXECUTOR + 2 * index
        if group.name == UNCONFIRMED_GROUP:
            out.skipped_groups.append({"group": slot, "name": group.name,
                                       "reason": "it marks guessed positions; it is not a group to busk"})
            continue
        if executor + 1 > LAST_EXECUTOR:
            out.skipped_groups.append({
                "group": slot, "name": group.name,
                "reason": f"no executor left: cue lists stop at Executor {EXECUTOR_PAGE}.{LAST_EXECUTOR}"})
            continue
        for offset, (kind, pool, chase) in enumerate(KINDS):
            base = StarterCueList(kind, slot, group.name, sequence + offset, executor + offset)
            out.cue_lists.append(_cue_list(kind, pool, chase, group.numbers, table, base))
    return out


# ---------------------------------------------------------------------------
# As grandMA2 command-line text
# ---------------------------------------------------------------------------

def _sentence(text: str) -> str:
    return f"{text[:1].upper()}{text[1:]}."


def _reasons(left_out: Dict[int, str]) -> List[Tuple[str, str]]:
    by_reason: Dict[str, List[int]] = {}
    for number in sorted(left_out):
        by_reason.setdefault(left_out[number], []).append(number)
    return [(selection(numbers), why) for why, numbers in by_reason.items()]


def starter_cues_script(rig: ExportRig, cues: StarterCues, notes: bool = True) -> str:
    """The starter cue lists as grandMA2 command-line text, one command a line.

        ClearAll
        Group 1
        At Preset 4.3
        Store Sequence 101 Cue 1 /overwrite
        Label Sequence 101 Cue 1 "Red"
        ...
        Label Sequence 101 "Dance Floor Spots Colour"
        Assign Sequence 101 At Executor 1.101
    """
    out: List[str] = []

    def note(text: str = "") -> None:
        if notes:
            out.append(f"# {text}".rstrip())

    note(f"{rig.name}: grandMA2 starter cue lists (colour and dimmer, per group)")
    note("Exported by the Intelligent Lighting System. Not run on a desk: read before you paste.")
    if rig.disclaimer:
        note(rig.disclaimer)
    note("Lines starting with # are notes, not commands. Paste this after the MA2 script (it stores")
    note("the groups) and after the starter presets file (it stores the presets these cues use).")
    note("Numbering, for the i-th group of the script counted from 0:")
    note(f"  colour cue list at Sequence {FIRST_SEQUENCE} + 2i on Executor {EXECUTOR_PAGE}.{FIRST_EXECUTOR} + 2i,")
    note(f"  dimmer cue list at Sequence {FIRST_SEQUENCE + 1} + 2i on Executor "
         f"{EXECUTOR_PAGE}.{FIRST_EXECUTOR + 1} + 2i. Executors stop at {EXECUTOR_PAGE}.{LAST_EXECUTOR}.")
    note("Colour: " + ", ".join(COLOUR_CHASE) + f" (Preset {COLOUR_POOL}.x). Dimmer: "
         + ", ".join(DIMMER_CHASE) + f" (Preset {DIMMER_POOL}.x).")
    note("Colour cues carry no intensity: raise the dimmer cue list or a dimmer to see them.")
    note("Cues refer to the presets: change a preset and every cue that uses it changes.")
    note("Each cue is stored with /overwrite and replaces a cue already at that number; any other cue")
    note("already in these sequences stays. A sequence or executor already in use is taken over.")
    note("The executors run as cue lists stepped with Go. To run one as a chase, set it to Chaser in")
    note("its executor options on the desk: this file does not, as that command was not checked.")
    for item in cues.skipped_groups:
        note(f"Group {item['group']} {item['name']}: no cue lists. {_sentence(item['reason'])}")
    not_stored = [cl for cl in cues.cue_lists if not cl.stored]
    short = [cl for cl in cues.cue_lists if cl.stored and cl.unused]
    if not_stored or short:
        note("Left out (details under each cue list below):")
    for cl in not_stored:
        note(f"  Sequence {cl.sequence} {cl.label}: not stored. {_sentence(cl.reason)}")
    for cl in short:
        note(f"  Sequence {cl.sequence} {cl.label}: without " + ", ".join(name for _, name, _ in cl.unused) + ".")

    stored = False
    for cl in cues.cue_lists:
        note()
        head = f"Sequence {cl.sequence} {cl.label}, Executor {cl.executor_number}, Group {cl.group_slot}"
        if not cl.stored:
            note(f"{head}: not stored. {_sentence(cl.reason)}")
        else:
            note(f"{head}: " + ", ".join(f"cue {c.number} {c.name} ({c.preset})" for c in cl.cues) + ".")
        for sel, why in _reasons(cl.left_out):
            note(f"  fixture {sel} left out: {why}")
        for number, name, why in cl.unused:
            note(f"  Preset {number} {name} not used: {why}")
        if not cl.stored:
            continue
        stored = True
        for cue in cl.cues:
            out += [
                "ClearAll",
                f"Group {cl.group_slot}",
                f"At Preset {cue.preset}",
                f"Store Sequence {cl.sequence} Cue {cue.number} /overwrite",
                f'Label Sequence {cl.sequence} Cue {cue.number} "{_label(cue.name)}"',
            ]
        out += [
            f'Label Sequence {cl.sequence} "{_label(cl.label)}"',
            f"Assign Sequence {cl.sequence} At Executor {cl.executor_number}",
        ]
    if stored:
        out.append("ClearAll")
    out.append("")
    return "\n".join(out)
