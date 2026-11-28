"""
grandMA2 look library effects (services/console_export/look_effects.py)
=======================================================================

Every library look is an effect or is listed with why not; speeds are held
under the library's head-speed limit and its flash limit, read off the printed
text; numbering is fixed, stops at the pool limit and never lands on a starter
effect; the same rig gives the same text. Rows are plain namespaces, as in
test_console_export_starter_effects.py: nothing touches a database, a desk or
the wire.
"""

import dataclasses
import math
from types import SimpleNamespace

from app.services.console_export.look_effects import (
    FIRST_LOOK_EFFECT, FLASH_LIMIT_PER_S, build_look_effects, look_effects_script, look_shapes, starter_numbers,
)
from app.services.console_export.model import TAG_UNCONFIRMED, UNCONFIRMED_GROUP, from_rig
from app.services.console_export.starter_effects import LAST_EFFECT, build_starter_effects, starter_effects_script
from app.services.console_export.starter_presets import NO_MODE
from app.services.effects import live_dimmer, live_looks, live_moves
from app.services.effects.live_library import look_named
from app.services.effects.look_library import LOOK_LIBRARY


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


def build(rows, looks=None):
    export = from_rig(SimpleNamespace(id=1, name="Effects"), rows)
    return export, build_look_effects(rows, export, looks=looks)


# Heads: two movers. Washes: two washes. Mixed: a mover and a wash. Booth: no DMX
# mode. Pixels: RGB only. Trio: three movers.
MIXED = [
    row(1, "Heads", mover()),
    row(2, "Heads", mover()),
    row(3, "Washes", wash()),
    row(4, "Washes", wash()),
    row(5, "Mixed", mover()),
    row(6, "Mixed", wash()),
    row(7, "Booth", None),
    row(8, "Pixels", [ch(1, "red"), ch(2, "green"), ch(3, "blue")]),
    row(9, "Trio", mover()),
    row(10, "Trio", mover()),
    row(11, "Trio", mover()),
]
NOT_EXPRESSIBLE = {"ethereal_flyout", "impact_blackout_flash", "predrop_freeze"}


def blocks(commands):
    """(attribute, {keyword: value}) for every effect line in the command text."""
    out, current = [], None
    for line in commands.splitlines():
        if line.startswith("Attribute "):
            current = (line.split('"')[1], {})
            out.append(current)
        elif current is not None and line.startswith("Effect"):
            key, _, value = line.partition(" ")
            current[1][key] = value
        elif line.startswith("Store "):
            current = None
    return out


def stored_numbers(text):
    return [int(line.split()[2]) for line in text.splitlines() if line.startswith("Store Effect ")]


# ---------------------------------------------------------------------------
# The mapping
# ---------------------------------------------------------------------------

def test_every_library_look_is_an_effect_or_listed_with_a_reason():
    shapes = look_shapes()
    assert [s.name for s in shapes] == [look.name for look in LOOK_LIBRARY]
    for shape in shapes:
        assert shape.expressible != bool(shape.reason), shape.name
        if shape.expressible:
            assert shape.movement or shape.dimmer, shape.name
    assert {s.name for s in shapes if not s.expressible} == NOT_EXPRESSIBLE
    # Slots run in library order with no gap, over the looks that are effects.
    assert [s.slot for s in shapes if s.expressible] == list(range(len(LOOK_LIBRARY) - len(NOT_EXPRESSIBLE)))
    assert all(s.slot == -1 for s in shapes if not s.expressible)

    export, effects = build(MIXED)
    header = look_effects_script(export, effects).split("\nClearAll\n", 1)[0]
    for shape in shapes:
        if shape.expressible:
            assert f"#   +{shape.slot} {shape.name}: " in header
        else:
            assert f"#   {shape.name}: Its movement flies from one position to another" in header
            assert "and its dimmer is level." in header


def test_movement_follows_the_renderer_size_and_speed():
    shapes = {s.name: s for s in look_shapes()}
    # Breakdown: size 0.5 x amplitude 1.3, a tilt of 18 x 0.65; 16 beats / speed 0.25 = 64 beats a cycle.
    deep = shapes["slow_breathe_deep"]
    assert deep.movement_name == "centre_tilt_unison"
    assert [(l.attribute, l.form, l.low, l.high, l.phase) for l in deep.movement] == [
        ("Tilt", "sin", -11.7, 11.7, (0.0, 0.0))]
    assert deep.movement_bpm == 2.0 and deep.dimmer is None
    # A circle: pan sine and tilt cosine, chorus size 1.0 x 1.1.
    circle = shapes["symmetric_circle_chorus"]
    assert [(l.attribute, l.form, l.high) for l in circle.movement] == [("Pan", "sin", 30.8), ("Tilt", "cos", 19.8)]
    assert circle.movement_bpm == 32.0
    # Ripple spreads the heads over half a cycle; rows (alternate trusses) is approximated as together.
    assert shapes["moonlight_drift"].movement[0].phase == (0.0, 180.0)
    assert shapes["cascade_verse"].movement[0].phase == (0.0, 0.0)
    assert any("alternate trusses" in a for a in shapes["cascade_verse"].approximations)
    # "predrop" has no section motion of its own: it moves as a verse does (size 0.7, 8 beats).
    narrow = shapes["predrop_narrow_focus"]
    assert narrow.movement[0].high == round(live_looks.TILT_DEG * 0.7 * 0.5, 2)
    assert narrow.movement_bpm == round(128.0 / (8.0 / 0.35), 2)


def test_tilt_is_capped_as_the_renderer_caps_it():
    big = dataclasses.replace(look_named("slow_breathe_deep"), name="huge", amplitude_factor=10.0)
    (shape,) = look_shapes([big])
    assert shape.movement[0].high == live_looks.TILT_MAX_DEG


def test_dimmer_shapes_and_alternation():
    shapes = {s.name: s for s in look_shapes()}
    chase = shapes["mirror_chase_verse"]
    assert (chase.dimmer.attribute, chase.dimmer.phase, chase.dimmer_bpm) == ("Dim", (0.0, 360.0), 32.0)
    # The spot (chase_width 0.22) is above half for over half the cycle: a full-width sine.
    assert chase.dimmer.width == 100.0
    assert shapes["drop_fast_chase"].dimmer.width == round(2 * 2.3548 * 0.10 * 100)

    export, effects = build(MIXED)
    odd_even = "symmetric_fan_verse"
    assert effects.effect("Heads", odd_even).lines[-1][0].phase == (0.0, 180.0)
    assert effects.effect("Trio", odd_even).lines[-1][0].phase == (0.0, 360.0)
    assert effects.effect("Heads", "kick_clap_symmetric_fan").lines[-1][0].phase == (180.0, 360.0)
    assert 'Attribute "Dim"\nEffectForm "Sin"\nEffectLow 0\nEffectHigh 100\nEffectBPM 64\nEffectPhase 0 Thru 360' \
        in look_effects_script(export, effects)


def test_strobe_blinder_and_colour_are_never_in_an_effect():
    shapes = {s.name: s for s in look_shapes()}
    assert "strobe mode eighth_note" in shapes["drop_strobe_eighth"].not_exported
    assert "blinder mode beat_slam" in shapes["drop_blinder_slam"].not_exported
    export, effects = build(MIXED)
    commands = look_effects_script(export, effects, notes=False)
    attributes = {attr for attr, _ in blocks(commands)}
    assert attributes == {"Pan", "Tilt", "Dim"}
    assert "Preset" not in commands and "Executor" not in commands and "Sequence" not in commands


# ---------------------------------------------------------------------------
# The limits, read off the printed text
# ---------------------------------------------------------------------------

def _too_fast():
    base = look_named("drop_fast_chase")
    return [
        dataclasses.replace(base, name="too_fast_circle", speed_factor=40.0, amplitude_factor=1.5, chase_beats=0.25),
        # Odd/even swaps every beat whatever its chase beats: this one is too fast in its movement.
        dataclasses.replace(look_named("drop_synth_strobe"), name="too_fast_swap", speed_factor=20.0),
        dataclasses.replace(look_named("drop_sweep_power"), name="too_fast_bounce", speed_factor=12.0,
                            chase_beats=0.25),
    ]


def test_a_look_faster_than_the_limits_is_slowed():
    shapes = look_shapes(_too_fast())
    allowed_pan = live_looks.SPEED_HEADROOM * live_moves.MAX_PAN_DEG_PER_S
    allowed_tilt = live_looks.SPEED_HEADROOM * live_moves.MAX_TILT_DEG_PER_S
    for shape in shapes:
        assert shape.slowed, shape.name
        hz = shape.movement_bpm / 60.0
        for line in shape.movement:
            peak = 2 * math.pi * hz * line.high
            assert peak <= (allowed_pan if line.attribute == "Pan" else allowed_tilt) + 0.5, shape.name
        assert shape.dimmer_bpm / 60.0 <= live_dimmer.RATE_HEADROOM * live_dimmer.MAX_CYCLES_PER_S
    # Asked for 40x a chorus circle: slowed, never quickened.
    assert shapes[0].movement_bpm < 128.0 * 40.0 / 4.0


def test_every_printed_speed_is_inside_the_limits():
    export, effects = build(MIXED, looks=list(LOOK_LIBRARY) + _too_fast())
    commands = look_effects_script(export, effects, notes=False)
    lines = blocks(commands)
    assert lines
    for attribute, values in lines:
        hz = float(values["EffectBPM"]) / 60.0
        if attribute == "Dim":
            assert hz <= live_dimmer.MAX_CYCLES_PER_S < FLASH_LIMIT_PER_S
        else:
            limit = live_moves.MAX_PAN_DEG_PER_S if attribute == "Pan" else live_moves.MAX_TILT_DEG_PER_S
            assert 2 * math.pi * hz * float(values["EffectHigh"]) <= limit


# ---------------------------------------------------------------------------
# Groups and numbering
# ---------------------------------------------------------------------------

def test_numbering_is_fixed_by_the_groups_place_and_the_looks_slot():
    _, effects = build(MIXED)
    stride = effects.stride
    assert stride == len(LOOK_LIBRARY) - len(NOT_EXPRESSIBLE)
    assert FIRST_LOOK_EFFECT == 501
    for e in effects.effects:
        assert e.number == FIRST_LOOK_EFFECT + stride * (e.group_slot - 1) + e.shape.slot
    assert effects.effect("Heads", "slow_breathe_deep").number == 501
    assert effects.effect("Washes", "slow_breathe_deep").number == 501 + stride


def test_numbers_never_overlap_the_starter_effects():
    export, effects = build(MIXED)
    look = stored_numbers(look_effects_script(export, effects))
    starter = stored_numbers(starter_effects_script(export, build_starter_effects(MIXED, export)))
    assert look and starter and not set(look) & set(starter)
    assert min(look) >= FIRST_LOOK_EFFECT and max(look) <= LAST_EFFECT


def test_groups_past_the_pool_limit_get_none():
    many = [row(n, f"G{n:02d}", wash()) for n in range(1, 10)]
    _, effects = build(many)
    stride = effects.stride
    fits = (LAST_EFFECT - FIRST_LOOK_EFFECT + 1) // stride
    assert fits == 7
    assert {e.group_name for e in effects.effects} == {f"G{n:02d}" for n in range(1, fits + 1)}
    assert [g["name"] for g in effects.skipped_groups] == ["G08", "G09"]
    assert effects.skipped_groups[0]["reason"] == "no effect number left: effects stop at Effect 999"
    assert max(e.number for e in effects.effects) <= LAST_EFFECT


def test_on_a_rig_whose_starter_effects_reach_501_the_look_effects_give_way():
    many = [row(n, f"G{n:03d}", mover()) for n in range(1, 141)]
    export, effects = build(many)
    taken = starter_numbers(140)
    assert max(taken) == 101 + 3 * 140 - 1 == 520
    clashing = [e for e in effects.effects if e.number in taken]
    assert [e.number for e in clashing] == list(range(501, 521))
    assert all(not e.stored and "starter effect's number" in e.reason for e in clashing)
    look = stored_numbers(look_effects_script(export, effects, notes=False))
    starter = stored_numbers(starter_effects_script(export, build_starter_effects(many, export), notes=False))
    assert look and not set(look) & set(starter)


def test_the_mixed_group_rule():
    _, effects = build(MIXED)
    # A wash group: the dimmer part alone, the movement named as left out.
    washes = effects.effect("Washes", "circle_buildup")
    assert washes.stored and washes.fixtures == [3, 4]
    assert [line.attribute for line, _ in washes.lines] == ["Dim"]
    assert washes.dropped == ["movement: no fixture in the group is known to have pan and tilt channels"]
    # A movement-only look on a wash group is not stored.
    still = effects.effect("Washes", "slow_breathe_deep")
    assert not still.stored and still.reason == "no fixture in the group is known to have pan and tilt channels"
    # A mover and a wash: both selected, each line on the fixtures that have its attribute.
    mixed = effects.effect("Mixed", "circle_buildup")
    assert mixed.fixtures == [5, 6] and not mixed.left_out
    assert mixed.assumed == {6: "only the dimmer line acts on it: it has no pan and tilt"}
    assert [line.attribute for line, _ in mixed.lines] == ["Pan", "Tilt", "Dim"]
    assert effects.effect("Mixed", "slow_breathe_deep").fixtures == [5]
    assert effects.effect("Mixed", "slow_breathe_deep").left_out == {6: "it has no pan and no tilt channel"}
    # No DMX mode: a dimmer is assumed, it is not taken for a moving head.
    booth = effects.effect("Booth", "circle_buildup")
    assert booth.fixtures == [7] and booth.assumed == {7: NO_MODE + "; a dimmer is assumed"}
    assert not effects.effect("Booth", "slow_breathe_deep").stored
    # RGB only: nothing to take.
    pixels = effects.effect("Pixels", "circle_buildup")
    assert not pixels.stored
    assert pixels.reason == ("no fixture in the group is known to have pan and tilt channels; "
                             "no fixture in the group has a dimmer channel")


def test_the_unconfirmed_group_gets_none():
    _, effects = build([row(1, "Heads", mover(), tags=[TAG_UNCONFIRMED])])
    assert {e.group_name for e in effects.effects} == {"Heads"}
    assert effects.skipped_groups == [{"group": 2, "name": UNCONFIRMED_GROUP,
                                       "reason": "it marks guessed positions; it is not a group to busk"}]


def test_script_commands_and_notes():
    export, effects = build(MIXED)
    text = look_effects_script(export, effects)
    assert text.startswith("# Effects: grandMA2 look library effects")
    assert ('ClearAll\nGroup 1\nAttribute "Tilt"\nEffectForm "Sin"\nEffectLow -11.7\nEffectHigh 11.7\n'
            'EffectBPM 2\nEffectPhase 0\nEffectWidth 100\nStore Effect 501 /overwrite\n'
            'Label Effect 501 "Heads slow_breathe_deep"\n') in text
    # Part of a group: selected by fixture number.
    assert 'ClearAll\nFixture 5\nAttribute "Tilt"' in text
    assert "#   Group 2 Washes, Effect 565, 567, " in text
    assert "#   dimmer slowed to 128 cycles a minute from 256" in text
    assert "keep it under 180 BPM" in text
    assert text.endswith("ClearAll\n")
    commands = look_effects_script(export, effects, notes=False)
    assert not any(line.startswith("#") for line in commands.splitlines())


def test_the_same_rig_gives_the_same_text():
    export, effects = build(MIXED)
    again_export, again = build(list(reversed(MIXED)))
    assert look_effects_script(export, effects) == look_effects_script(again_export, again)
    assert look_effects_script(export, effects) == look_effects_script(*build(MIXED))


def test_a_rig_with_no_groups_stores_nothing():
    export, effects = build([row(1, "", mover())])
    assert effects.effects == [] and effects.skipped_groups == []
    text = look_effects_script(export, effects)
    assert "Store" not in text and "ClearAll" not in text
