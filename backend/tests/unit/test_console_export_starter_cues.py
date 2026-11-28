"""
grandMA2 starter cue lists (services/console_export/starter_cues.py)
====================================================================

Fixed sequence and executor numbers per group, only presets that hold every
fixture of the group that takes them, groups and cue lists left out with why,
and the same text on every run. Rows are plain namespaces, as in
test_console_export_starter_presets.py: nothing touches a database, a desk or
the wire.
"""

from types import SimpleNamespace

from app.services.console_export.model import TAG_UNCONFIRMED, UNCONFIRMED_GROUP, from_rig
from app.services.console_export.starter_cues import (
    COLOUR_CHASE, DIMMER_CHASE, FIRST_EXECUTOR, FIRST_SEQUENCE, LAST_EXECUTOR, build_starter_cues,
    starter_cues_script,
)
from app.services.console_export.starter_presets import NO_MODE, build_starter_presets

WHEEL = [
    {"name": "Open", "min_value": 0, "max_value": 9},
    {"name": "Red", "min_value": 10, "max_value": 19},
    {"name": "Blue", "min_value": 20, "max_value": 29},
    {"name": "Congo Blue", "min_value": 30, "max_value": 39},
    {"name": "Green", "min_value": 40, "max_value": 49},
]


def ch(number, kind, ranges=None):
    return SimpleNamespace(channel_number=number, channel_type=kind, name=kind.title(),
                           value_ranges=ranges, is_fine=False)


def row(row_id, group, channels, tags=()):
    mode = SimpleNamespace(name="Std", channel_count=len(channels), channels=channels) if channels is not None else None
    return SimpleNamespace(
        id=row_id, fixture_number=row_id, name=f"Fixture {row_id}", universe=0, dmx_address=row_id * 20,
        position_x=0.0, position_y=5.0, position_z=0.0, rotation_x=0.0, rotation_y=0.0, rotation_z=0.0,
        group_name=group, tags=list(tags), is_active=True,
        fixture=SimpleNamespace(manufacturer="Acme", model=f"Type {row_id}", gdtf_file=None), mode=mode,
    )


def rgb_dim():
    return [ch(1, "dimmer"), ch(2, "red"), ch(3, "green"), ch(4, "blue")]


def build(rows, first_group=1):
    export = from_rig(SimpleNamespace(id=1, name="Cues"), rows)
    table = build_starter_presets(rows, export)
    return export, build_starter_cues(export, table, first_group)


# Washes: two RGB washes. Spots: one wheel spot and one RGB (the wheel has no
# Amber, Cyan or Magenta). Booth: no DMX mode. Pixels: RGB with no dimmer.
MIXED = [
    row(1, "Washes", rgb_dim()),
    row(2, "Washes", rgb_dim()),
    row(3, "Spots", [ch(1, "dimmer"), ch(2, "color_wheel", WHEEL)]),
    row(4, "Spots", rgb_dim()),
    row(5, "Booth", None),
    row(6, "Pixels", [ch(1, "red"), ch(2, "green"), ch(3, "blue")]),
]


def test_numbering_is_fixed_by_the_groups_place():
    _, cues = build(MIXED)
    numbers = [(c.group_slot, c.group_name, c.kind, c.sequence, c.executor_number) for c in cues.cue_lists]
    assert numbers == [
        (1, "Washes", "Colour", 101, "1.101"), (1, "Washes", "Dimmer", 102, "1.102"),
        (2, "Spots", "Colour", 103, "1.103"), (2, "Spots", "Dimmer", 104, "1.104"),
        (3, "Booth", "Colour", 105, "1.105"), (3, "Booth", "Dimmer", 106, "1.106"),
        (4, "Pixels", "Colour", 107, "1.107"), (4, "Pixels", "Dimmer", 108, "1.108"),
    ]
    assert FIRST_SEQUENCE == FIRST_EXECUTOR == 101


def test_a_group_stored_higher_selects_that_group_but_keeps_its_sequences():
    export, cues = build(MIXED, first_group=11)
    washes = cues.cue_list("Washes", "Colour")
    assert (washes.group_slot, washes.sequence, washes.executor) == (11, 101, 101)
    assert "Group 11\nAt Preset 4.3\nStore Sequence 101 Cue 1 /overwrite" in starter_cues_script(export, cues)


def test_a_group_that_takes_every_preset_gets_every_cue():
    _, cues = build(MIXED)
    colour = cues.cue_list("Washes", "Colour")
    assert [(c.number, c.preset, c.name) for c in colour.cues] == [
        (1, "4.3", "Red"), (2, "4.5", "Amber"), (3, "4.7", "Green"),
        (4, "4.8", "Cyan"), (5, "4.10", "Blue"), (6, "4.12", "Magenta"),
    ]
    assert [c.name for c in colour.cues] == list(COLOUR_CHASE)
    dimmer = cues.cue_list("Washes", "Dimmer")
    assert [(c.preset, c.name) for c in dimmer.cues] == [("1.1", "Full"), ("1.3", "50"), ("1.5", "Out")]
    assert [c.name for c in dimmer.cues] == list(DIMMER_CHASE)


def test_only_presets_stored_for_every_fixture_of_the_group_are_used():
    _, cues = build(MIXED)
    spots = cues.cue_list("Spots", "Colour")
    assert [c.name for c in spots.cues] == ["Red", "Green", "Blue"]
    assert [c.number for c in spots.cues] == [1, 2, 3]
    assert spots.unused == [
        ("4.5", "Amber", "fixture 3 not in it"),
        ("4.8", "Cyan", "fixture 3 not in it"),
        ("4.12", "Magenta", "fixture 3 not in it"),
    ]


def test_cue_lists_with_nothing_to_use_are_not_stored_and_say_why():
    export, cues = build(MIXED)
    booth = cues.cue_list("Booth", "Colour")
    assert not booth.stored and booth.cues == []
    assert booth.reason == "no fixture in the group is in any colour preset"
    assert booth.left_out == {5: NO_MODE}
    # A fixture with no mode has a dimmer assumed in the presets, so it gets a dimmer cue list.
    assert cues.cue_list("Booth", "Dimmer").stored
    pixels = cues.cue_list("Pixels", "Dimmer")
    assert not pixels.stored and pixels.left_out == {6: "it has no dimmer channel"}
    assert cues.cue_list("Pixels", "Colour").stored

    text = starter_cues_script(export, cues)
    assert ("# Sequence 105 Booth Colour, Executor 1.105, Group 3: not stored. "
            "No fixture in the group is in any colour preset.") in text
    assert f"#   fixture 5 left out: {NO_MODE}" in text
    assert "#   fixture 6 left out: it has no dimmer channel" in text
    assert "Store Sequence 105 " not in text and "Store Sequence 108 " not in text
    assert "Assign Sequence 105" not in text and "Assign Sequence 108" not in text
    assert "Assign Sequence 106 At Executor 1.106" in text
    # The header lists every cue list left out, before the first command.
    header = text.split("\nClearAll\n", 1)[0]
    assert ("#   Sequence 105 Booth Colour: not stored. "
            "No fixture in the group is in any colour preset.") in header
    assert "#   Sequence 108 Pixels Dimmer: not stored. No fixture in the group is in any dimmer preset." in header
    assert "#   Sequence 103 Spots Colour: without Amber, Cyan, Magenta." in header


def test_a_cue_list_of_one_cue_is_not_stored():
    wheel = [{"name": "Open", "min_value": 0, "max_value": 9}, {"name": "Red", "min_value": 10, "max_value": 19}]
    _, cues = build([row(1, "Spots", [ch(1, "dimmer"), ch(2, "color_wheel", wheel)])])
    colour = cues.cue_list("Spots", "Colour")
    assert not colour.stored and colour.cues == []
    assert "only 1 of its colour presets" in colour.reason


def test_the_unconfirmed_group_and_groups_past_the_last_executor_get_none():
    rows = [row(1, "Washes", rgb_dim(), tags=[TAG_UNCONFIRMED])]
    _, cues = build(rows)
    assert [c.group_name for c in cues.cue_lists] == ["Washes", "Washes"]
    assert cues.skipped_groups == [{"group": 2, "name": UNCONFIRMED_GROUP,
                                    "reason": "it marks guessed positions; it is not a group to busk"}]

    many = [row(n, f"G{n:02d}", rgb_dim()) for n in range(1, 48)]
    _, cues = build(many)
    last = cues.cue_lists[-1]
    assert last.executor == LAST_EXECUTOR == 190 and last.group_name == "G45"
    assert [g["name"] for g in cues.skipped_groups] == ["G46", "G47"]
    assert "Executor 1.190" in cues.skipped_groups[0]["reason"]


def test_script_commands():
    export, cues = build(MIXED)
    text = starter_cues_script(export, cues)
    assert text.startswith("# Cues: grandMA2 starter cue lists")
    assert ('ClearAll\nGroup 1\nAt Preset 4.3\nStore Sequence 101 Cue 1 /overwrite\n'
            'Label Sequence 101 Cue 1 "Red"\n') in text
    assert ('Label Sequence 101 "Washes Colour"\nAssign Sequence 101 At Executor 1.101\n') in text
    assert 'Group 2\nAt Preset 1.5\nStore Sequence 104 Cue 3 /overwrite\nLabel Sequence 104 Cue 3 "Out"' in text
    assert text.endswith("ClearAll\n")
    commands = starter_cues_script(export, cues, notes=False)
    lines = commands.splitlines()
    assert not any(line.startswith("#") for line in lines)
    # Every Group line names a group the MA2 script stores; every preset is one the presets file stores.
    assert {line for line in lines if line.startswith("Group ")} == {"Group 1", "Group 2", "Group 3", "Group 4"}


def test_the_same_rig_gives_the_same_text():
    export, cues = build(MIXED)
    again_export, again = build(list(reversed(MIXED)))
    assert starter_cues_script(export, cues) == starter_cues_script(again_export, again)


def test_a_rig_with_no_groups_stores_nothing():
    export, cues = build([row(1, "", rgb_dim())])
    assert cues.cue_lists == [] and cues.skipped_groups == []
    text = starter_cues_script(export, cues)
    assert "Store" not in text and "ClearAll" not in text
