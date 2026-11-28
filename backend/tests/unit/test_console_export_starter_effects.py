"""
grandMA2 starter effects (services/console_export/starter_effects.py)
=====================================================================

Fixed effect numbers per group, circle and tilt wave only for fixtures with pan
and tilt, groups and effects left out with why, the look library's sizes, and
the same text on every run. Rows are plain namespaces, as in
test_console_export_starter_cues.py: nothing touches a database, a desk or the
wire.
"""

from types import SimpleNamespace

from app.services.console_export.model import TAG_UNCONFIRMED, UNCONFIRMED_GROUP, from_rig
from app.services.console_export.starter_effects import (
    CYCLE_BEATS, EFFECT_BPM, FIRST_EFFECT, LAST_EFFECT, RIPPLE_SPREAD_DEG, SWEEP_DEG, TILT_DEG,
    build_starter_effects, starter_effects_script,
)
from app.services.console_export.starter_presets import NO_MODE


def ch(number, kind):
    return SimpleNamespace(channel_number=number, channel_type=kind, name=kind.title(),
                           value_ranges=None, is_fine=False)


def row(row_id, group, channels, tags=()):
    mode = SimpleNamespace(name="Std", channel_count=len(channels), channels=channels) if channels is not None else None
    return SimpleNamespace(
        id=row_id, fixture_number=row_id, name=f"Fixture {row_id}", universe=0, dmx_address=row_id * 20,
        position_x=0.0, position_y=5.0, position_z=0.0, rotation_x=0.0, rotation_y=0.0, rotation_z=0.0,
        group_name=group, tags=list(tags), is_active=True,
        fixture=SimpleNamespace(manufacturer="Acme", model=f"Type {row_id}", gdtf_file=None), mode=mode,
    )


def mover():
    return [ch(1, "pan"), ch(2, "tilt"), ch(3, "dimmer"), ch(4, "red"), ch(5, "green"), ch(6, "blue")]


def wash():
    return [ch(1, "dimmer"), ch(2, "red"), ch(3, "green"), ch(4, "blue")]


def build(rows, first_group=1):
    export = from_rig(SimpleNamespace(id=1, name="Effects"), rows)
    return export, build_starter_effects(rows, export, first_group)


# Heads: two movers. Washes: two static washes. Mixed: a mover and a wash.
# Booth: no DMX mode. Pixels: RGB, no dimmer, no pan or tilt. PanOnly: pan, no tilt.
MIXED = [
    row(1, "Heads", mover()),
    row(2, "Heads", mover()),
    row(3, "Washes", wash()),
    row(4, "Washes", wash()),
    row(5, "Mixed", mover()),
    row(6, "Mixed", wash()),
    row(7, "Booth", None),
    row(8, "Pixels", [ch(1, "red"), ch(2, "green"), ch(3, "blue")]),
    row(9, "PanOnly", [ch(1, "pan"), ch(2, "dimmer")]),
]


def test_numbering_is_fixed_by_the_groups_place():
    _, effects = build(MIXED)
    numbers = [(e.group_slot, e.group_name, e.kind, e.number) for e in effects.effects]
    assert numbers[:6] == [
        (1, "Heads", "Dimmer Wave", 101), (1, "Heads", "Circle", 102), (1, "Heads", "Tilt Wave", 103),
        (2, "Washes", "Dimmer Wave", 104), (2, "Washes", "Circle", 105), (2, "Washes", "Tilt Wave", 106),
    ]
    # Every group keeps three slots whether or not each effect is stored.
    assert [e.number for e in effects.effects] == list(range(101, 101 + 3 * 6))
    assert FIRST_EFFECT == 101


def test_a_group_stored_higher_selects_that_group_but_keeps_its_effect_numbers():
    export, effects = build(MIXED, first_group=11)
    heads = effects.effect("Heads", "Circle")
    assert (heads.group_slot, heads.number) == (11, 102)
    assert "ClearAll\nGroup 11\nAttribute \"Pan\"" in starter_effects_script(export, effects)


def test_movement_effects_only_for_fixtures_with_pan_and_tilt():
    _, effects = build(MIXED)
    for kind in ("Circle", "Tilt Wave"):
        assert effects.effect("Heads", kind).stored and effects.effect("Heads", kind).fixtures == [1, 2]
        washes = effects.effect("Washes", kind)
        assert not washes.stored and washes.fixtures == []
        assert washes.reason == "no fixture in the group is known to have pan and tilt channels"
        assert washes.left_out == {3: "it has no pan and no tilt channel", 4: "it has no pan and no tilt channel"}
        mixed = effects.effect("Mixed", kind)
        assert mixed.stored and mixed.fixtures == [5] and mixed.left_out == {6: "it has no pan and no tilt channel"}
        assert effects.effect("PanOnly", kind).left_out == {9: "it has no tilt channel"}
        # No mode: channels unknown, so not taken for a moving head.
        booth = effects.effect("Booth", kind)
        assert not booth.stored and booth.left_out == {7: NO_MODE + "; it is not taken for a moving head"}


def test_dimmer_wave_for_every_fixture_with_a_dimmer():
    _, effects = build(MIXED)
    assert effects.effect("Washes", "Dimmer Wave").fixtures == [3, 4]
    assert effects.effect("Mixed", "Dimmer Wave").fixtures == [5, 6]
    booth = effects.effect("Booth", "Dimmer Wave")
    assert booth.stored and booth.assumed == {7: NO_MODE + "; a dimmer is assumed"}
    pixels = effects.effect("Pixels", "Dimmer Wave")
    assert not pixels.stored and pixels.reason == "no fixture in the group has a dimmer channel"
    assert pixels.left_out == {8: "it has no dimmer channel"}


def test_the_shapes_are_the_look_librarys():
    from app.services.effects import live_dimmer, live_looks

    assert TILT_DEG == live_looks.TILT_DEG
    assert SWEEP_DEG == live_looks.SWEEP_DEG
    assert CYCLE_BEATS == live_looks.SECTION_MOTION["chorus"].cycle_beats == live_dimmer.DimmerLook().beats
    assert RIPPLE_SPREAD_DEG == 180.0
    assert EFFECT_BPM == 32.0


def test_script_commands():
    export, effects = build(MIXED)
    text = starter_effects_script(export, effects)
    assert text.startswith("# Effects: grandMA2 starter effects")
    assert ('ClearAll\nGroup 1\nAttribute "Dim"\nEffectForm "Sin"\nEffectLow 0\nEffectHigh 100\n'
            'EffectBPM 32\nEffectPhase 0 Thru 360\nEffectWidth 100\n'
            'Store Effect 101 /overwrite\nLabel Effect 101 "Heads Dimmer Wave"\n') in text
    assert ('ClearAll\nGroup 1\nAttribute "Pan"\nEffectForm "Sin"\nEffectLow -28\nEffectHigh 28\n'
            'EffectBPM 32\nEffectPhase 0\nEffectWidth 100\n'
            'Attribute "Tilt"\nEffectForm "Cos"\nEffectLow -18\nEffectHigh 18\n'
            'EffectBPM 32\nEffectPhase 0\nEffectWidth 100\n'
            'Store Effect 102 /overwrite\nLabel Effect 102 "Heads Circle"\n') in text
    assert ('Attribute "Tilt"\nEffectForm "Sin"\nEffectLow -18\nEffectHigh 18\nEffectBPM 32\n'
            'EffectPhase 0 Thru 180\nEffectWidth 100\nStore Effect 103 /overwrite') in text
    # A group with fixtures left out selects the rest by number.
    assert 'ClearAll\nFixture 5\nAttribute "Pan"' in text and "Store Effect 108 /overwrite" in text
    assert text.endswith("ClearAll\n")
    commands = starter_effects_script(export, effects, notes=False)
    assert not any(line.startswith("#") for line in commands.splitlines())
    # Movement effects for Heads and Mixed only; a dimmer wave wherever a dimmer is known or assumed.
    stored = [line for line in commands.splitlines() if line.startswith("Store Effect")]
    assert stored == [f"Store Effect {n} /overwrite" for n in (101, 102, 103, 104, 107, 108, 109, 110, 116)]
    assert "Preset" not in commands and "Executor" not in commands and "Sequence" not in commands


def test_effects_left_out_are_listed_before_the_first_command():
    export, effects = build(MIXED)
    text = starter_effects_script(export, effects)
    header = text.split("\nClearAll\n", 1)[0]
    assert ("#   Effect 105 Washes Circle: not stored. "
            "No fixture in the group is known to have pan and tilt channels.") in header
    assert "#   Effect 113 Pixels Dimmer Wave: not stored. No fixture in the group has a dimmer channel." in header
    assert "#   Effect 114 Pixels Circle: not stored." in header
    assert "#   Effect 116 PanOnly Dimmer Wave" not in header
    assert "#   fixture 6 left out: it has no pan and no tilt channel" in text
    assert f"#   fixture 7: {NO_MODE}; a dimmer is assumed" in text
    assert "Store Effect 105 " not in text and "Store Effect 114 " not in text


def test_the_unconfirmed_group_and_groups_past_the_last_effect_get_none():
    _, effects = build([row(1, "Heads", mover(), tags=[TAG_UNCONFIRMED])])
    assert {e.group_name for e in effects.effects} == {"Heads"}
    assert effects.skipped_groups == [{"group": 2, "name": UNCONFIRMED_GROUP,
                                       "reason": "it marks guessed positions; it is not a group to busk"}]

    many = [row(n, f"G{n:03d}", wash()) for n in range(1, 302)]
    _, effects = build(many)
    # G299 takes Effect 995 to 997; G300 would need 998 to 1000.
    assert LAST_EFFECT == 999
    assert effects.effects[-1].number == 997 and effects.effects[-1].group_name == "G299"
    assert [g["name"] for g in effects.skipped_groups] == ["G300", "G301"]
    assert "Effect 999" in effects.skipped_groups[0]["reason"]


def test_the_same_rig_gives_the_same_text():
    export, effects = build(MIXED)
    again_export, again = build(list(reversed(MIXED)))
    assert starter_effects_script(export, effects) == starter_effects_script(again_export, again)


def test_a_rig_with_no_groups_stores_nothing():
    export, effects = build([row(1, "", mover())])
    assert effects.effects == [] and effects.skipped_groups == []
    text = starter_effects_script(export, effects)
    assert "Store" not in text and "ClearAll" not in text
