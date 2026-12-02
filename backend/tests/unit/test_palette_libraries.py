"""
D12b: palette libraries the automatic show recalls
==================================================

Colour schemes (pairs and triads), gobo/beam palettes and position palettes,
recalled per section under the D12 change governor. All three are off by
default and the default show is unchanged. docs/DIMMER_EFFECTS.md (D12b).
"""

import math
import statistics

import pytest

from app.services.demo.venue_presets import create_venue_rig
from app.services.effects import busking as B
from app.services.effects import live_roles
from app.services.effects import palettes as P

from .test_busking_parity import BAR_S, DT, FPS, Show

SONG = (("verse", 0.45), ("chorus", 0.65), ("verse", 0.45), ("chorus", 0.65))


def _play(show, plan, bars=8, at_bar=1, probe=None):
    """Play each (section, energy) for `bars` bars; `probe(engine)` one bar into each."""
    opened = []
    for section, energy in plan:
        for k in range(int(bars * BAR_S * FPS)):
            show.step(section, energy=energy)
            if probe is not None and k == int(at_bar * BAR_S * FPS):
                opened.append((section, probe(show.engine)))
    return opened


# --- settings ---------------------------------------------------------------------


def test_palette_settings_default_to_the_show_as_it_was_validate_and_are_remembered(tmp_path):
    s = P.PaletteSettings()
    assert s.as_dict() == {"colour": "designed", "gobo": "off", "position": "looks"}
    s.load(tmp_path)                                   # no file: the defaults
    assert s.as_dict() == P.DEFAULTS
    s.set(colour="library", gobo="auto", position="focus")
    again = P.PaletteSettings()
    again.load(tmp_path)
    assert again.as_dict() == {"colour": "library", "gobo": "auto", "position": "focus"}
    # One bad value and nothing changes.
    with pytest.raises(ValueError):
        again.set(colour="designed", gobo="sometimes")
    assert again.colour == "library"
    (tmp_path / P.FILENAME).write_text('{"colour": "plaid", "gobo": "auto"}')
    third = P.PaletteSettings()
    third.load(tmp_path)
    assert third.as_dict() == {"colour": "designed", "gobo": "auto", "position": "looks"}
    (tmp_path / P.FILENAME).write_text("not json")
    fourth = P.PaletteSettings()
    fourth.load(tmp_path)
    assert fourth.as_dict() == P.DEFAULTS


# --- colour schemes ------------------------------------------------------------------


def test_the_colour_library_is_pairs_and_triads_never_single_colours():
    assert len(P.COLOUR_SCHEMES) >= 6
    kinds = {s.kind for s in P.COLOUR_SCHEMES}
    assert kinds == {"pair", "triad"}
    for s in P.COLOUR_SCHEMES:
        assert 2 <= len(s.colours) <= 3
        assert len(set(s.colours)) == len(s.colours), s.name
        for turn in range(len(s.colours)):
            beams, bed, _bars = s.roles(turn)
            assert beams != bed, s.name
    # Every section and tier has a scheme made for it.
    for section in ("breakdown", "verse", "buildup", "chorus", "drop"):
        for tier in (0, 1, 2):
            assert P.choose_scheme(section, tier) is not None


def test_a_colour_change_point_turns_the_scheme():
    pair = P.SCHEMES_BY_NAME["purple_gold"]
    assert pair.roles(0)[:2] == (pair.colours[0], pair.colours[1])
    assert pair.roles(1)[:2] == (pair.colours[1], pair.colours[0])
    triad = P.SCHEMES_BY_NAME["neon"]
    assert triad.roles(0) == triad.colours
    assert triad.roles(1) == (triad.colours[1], triad.colours[2], triad.colours[0])


def _scheme_state(engine):
    return engine._scheme, engine._scheme_turn, engine._scheme_roles


def test_colour_library_a_returning_section_recalls_its_scheme_and_turn():
    manager, _ = create_venue_rig("club_night")
    show = Show(manager)
    show.engine.set_palettes(colour="library")
    (_, verse1), (_, chorus1), (_, verse2), (_, chorus2) = _play(show, SONG, probe=_scheme_state)
    assert verse1[0] in P.SCHEMES_BY_NAME and chorus1[0] in P.SCHEMES_BY_NAME
    assert verse1[0] != chorus1[0]            # each section its own scheme
    assert verse2 == verse1
    assert chorus2 == chorus1
    ident = show.engine.busk_governor.identities
    assert ident["verse"].scheme == verse1[0] and ident["chorus"].scheme == chorus1[0]


def test_colour_library_the_rig_shows_the_scheme_beams_first_colour_bed_second():
    manager, _ = create_venue_rig("club_night")
    show = Show(manager)
    engine = show.engine
    engine.set_palettes(colour="library")
    _play(show, [("verse", 0.45)], bars=2)
    beams, bed, bars = engine._scheme_roles
    roles = engine._rebuild_roles
    fixtures = engine.fixtures.fixtures
    checked = set()
    for fid, fixture in fixtures.items():
        role = roles.get(str(fid))
        if fid in engine.move_in_black.held:
            continue
        want = {live_roles.BED: bed, live_roles.WASH: bed, live_roles.BAR: bars,
                live_roles.BEAM: beams}.get(role)
        if want is None:
            continue
        got = (fixture.red, fixture.green, fixture.blue)
        # A white accent lifts every channel toward white by the same share.
        num = sum((g - c) * (1.0 - c) for g, c in zip(got, want))
        den = sum((1.0 - c) ** 2 for c in want)
        w = max(0.0, min(0.4, num / den)) if den > 1e-9 else 0.0
        lifted = tuple(c * (1.0 - w) + w for c in want)
        assert got == pytest.approx(lifted, abs=0.02), (fid, role, got, want)
        checked.add(role)
    assert {live_roles.BED, live_roles.BEAM} <= checked, checked


def _dims(engine):
    roles = engine._scheme_roles
    return (engine._rebuild_active_pattern, engine._rebuild_look_movement,
            None if roles is None else roles, engine._busk_density_speed,
            engine._beam_palette if engine.palette_settings.gobo_auto else None)


DIM_NAMES = ("look", "position", "colour", "density", "beam")


def _one_change_at_a_time(rig, **settings):
    manager, _ = create_venue_rig(rig)
    show = Show(manager)
    engine = show.engine
    engine.set_palettes(**settings)
    prev = None
    changes = []
    for k in range(int(48 * BAR_S * FPS)):
        show.step("verse", energy=0.5)
        state = _dims(engine)
        if prev is not None and state != prev:
            dims = [n for n, a, b in zip(DIM_NAMES, prev, state) if a != b]
            changes.append((show.bar(), dims))
        prev = state
    return engine, changes


def test_colour_library_one_primary_change_per_change_point_and_a_two_bar_hold():
    engine, changes = _one_change_at_a_time("club_night", colour="library")
    assert len(changes) >= 4, changes
    for _bar, dims in changes:
        # A new library look moves the position and may carry its own movement;
        # it is one change (position). Never a colour with it.
        assert not ("colour" in dims and len(dims) > 1), changes
    bars = [b for b, _ in changes]
    assert all(b - a >= 2 for a, b in zip(bars, bars[1:])), changes
    assert any(dims == ["colour"] for _b, dims in changes), changes
    assert engine.busk_governor.kinds == B.PRIMARY_CHANGES   # no gobo turn without gobo palettes


# --- the default is the show as it was -----------------------------------------------


def _wire_frames(manager_name, toggle=False, frames=int(24 * BAR_S * FPS)):
    manager, _ = create_venue_rig(manager_name)
    show = Show(manager)
    if toggle:
        # Switched on and back off before the show: nothing of it may remain.
        show.engine.set_palettes(colour="library", gobo="auto", position="focus")
        show.engine.set_palettes(colour="designed", gobo="off", position="looks")
    out = []
    for k in range(frames):
        section = ("verse", "chorus", "drop")[min(2, k // int(8 * BAR_S * FPS))]
        show.step(section, energy=0.5 if section != "drop" else 0.85)
        out.append(bytes(show.wire or b""))
    return show, out


def test_default_palette_settings_leave_the_show_output_unchanged():
    show, frames = _wire_frames("club_night")
    engine = show.engine
    assert engine.palette_settings.as_dict() == P.DEFAULTS
    assert engine._scheme_roles is None                      # the designed bed colour
    assert engine.busk_governor.kinds == B.PRIMARY_CHANGES   # the D12 rotation
    assert engine._beam_palette is None and engine._position_palette is None
    assert not engine.gobo_gate.target
    # Every gobo and prism channel sat at the profile's home on every frame.
    homes = []
    for f in engine.fixtures.fixtures.values():
        for name, offset in f.channels.items():
            if name in ("gobo", "prism", "gobo_rotation"):
                homes.append((f.dmx_address - 1 + offset, int((f.channel_defaults or {}).get(name, 0))))
    assert homes
    for frame in frames:
        for slot, home in homes:
            assert frame[slot] == home
    # Switching the libraries on and off before the show leaves no trace on the wire.
    _show2, toggled = _wire_frames("club_night", toggle=True)
    assert toggled == frames


# --- gobo / beam palettes --------------------------------------------------------------


def test_gobo_gate_a_lit_wheel_waits_and_changes_in_the_dark_or_on_a_phrase_start():
    gate = P.GoboGate()
    gate.aim({"a": (0.12, 0.0), "b": (0.42, 0.5)})
    assert gate.shown == {"a": P.OPEN_WHEEL, "b": P.OPEN_WHEEL}     # wheels start at home
    for _ in range(100):                                            # lit, mid-phrase: waits, however long
        assert gate.step({"a": 0.6, "b": 0.01}, phrase_start=False) == []
    assert sorted(gate.waiting()) == ["a", "b"]
    assert gate.step({"a": 0.0, "b": 0.3}, phrase_start=False) == ["a"]   # dark: a changes
    assert gate.shown["a"] == (0.12, 0.0) and gate.shown["b"] == P.OPEN_WHEEL
    assert gate.step({"a": 0.9, "b": 0.9}, phrase_start=True) == ["b"]    # a phrase start: b changes lit
    assert gate.settled and gate.changes_dark == 1 and gate.changes_phrase == 1


def test_gobo_texture_role_and_a_b_split_follow_selection_order_never_id():
    from app.services.effects.fixture_groups import Fixture

    def mover(fid, x):
        channels = {"dimmer": 0} if fid == "m9" else {"dimmer": 0, "gobo": 1, "prism": 2}
        return Fixture(id=fid, name=fid, dmx_address=1, x=x, fixture_type="spot", channels=channels)

    fixtures = [mover("m1", 0.0), mover("m2", 1.0), mover("m3", 2.0), mover("m9", 3.0)]
    order = P.gobo_fixtures(fixtures, ["m3", "m9", "m1", "m2"])
    assert order == ["m3", "m1", "m2"]                 # the selection's order; m9 has no wheel
    palette = P.BEAMS_BY_NAME["soft_texture"]
    wheels = [P.wheel_for(palette, place, True) for place in range(len(order))]
    assert wheels[0][0] == P.GOBO_SLOTS[palette.gobo_a]
    assert wheels[1][0] == P.GOBO_SLOTS[palette.gobo_b]
    assert wheels[2][0] == P.GOBO_SLOTS[palette.gobo_a]
    prism = P.BEAMS_BY_NAME["aerial_prism"]
    assert P.wheel_for(prism, 0, True)[1] == P.PRISM_IN
    assert P.wheel_for(prism, 0, False)[1] == 0.0      # no prism on the fixture: none asked for


def _gobo_slots(engine):
    """(fixture id, dimmer slot, gobo slot) for every universe-0 fixture with a gobo wheel."""
    out = []
    for fid in engine._gobo_order:
        f = engine.fixtures.fixtures[fid]
        if int(getattr(f, "universe", 0) or 0) != 0:
            continue
        base = f.dmx_address - 1
        out.append((fid, base + f.channels["dimmer"], base + f.channels["gobo"]))
    return out


@pytest.mark.parametrize("locked", [True, False], ids=["locked_clock", "no_phrase_grid"])
def test_gobo_changes_on_the_wire_only_at_intensity_0_or_on_a_phrase_start(locked):
    """Without a locked clock there are no phrase starts, so every gobo change must be dark."""
    manager, _ = create_venue_rig("club_night")
    show = Show(manager)
    show.locked = locked
    engine = show.engine
    engine.set_palettes(gobo="auto")
    plan = [("verse", 0.45, 16), ("buildup", 0.65, 8), ("drop", 0.85, 8), ("breakdown", 0.3, 8),
            ("chorus", 0.7, 16)]
    if not locked:
        # No phrase starts at all: a wheel waits for black. A bar of silence
        # after each section (the music stops: the rig is dark) gives it one.
        plan = [step for item in plan for step in (item, (item[0], 0.0, 1))]
    prev = None
    changed_dark = changed_phrase = 0
    slots = None
    for section, energy, bars in plan:
        for _ in range(int(bars * BAR_S * FPS)):
            show.step(section, energy=energy)
            wire = show.wire
            if wire is None:
                continue
            slots = slots or _gobo_slots(engine)
            if prev is not None:
                for fid, dim_slot, gobo_slot in slots:
                    if wire[gobo_slot] != prev[gobo_slot]:
                        if wire[dim_slot] == 0:
                            changed_dark += 1
                        else:
                            assert engine._palette_phrase_start, (fid, show.bar(), wire[dim_slot])
                            changed_phrase += 1
            prev = bytes(wire)
    assert slots, "club_night has movers with gobo wheels"
    assert changed_dark + changed_phrase >= len(slots), (changed_dark, changed_phrase)
    if not locked:
        assert changed_phrase == 0 and changed_dark >= len(slots)
    assert engine.busk_governor.kinds == B.PRIMARY_CHANGES + (B.BEAM,)


def test_gobo_palettes_a_returning_section_recalls_its_beam_palette():
    manager, _ = create_venue_rig("club_night")
    show = Show(manager)
    show.engine.set_palettes(gobo="auto")
    (_, v1), (_, c1), (_, v2), (_, c2) = _play(show, SONG, probe=lambda e: e._beam_palette)
    assert v1 in P.BEAMS_BY_NAME and c1 in P.BEAMS_BY_NAME and v1 != c1
    assert (v2, c2) == (v1, c1)
    assert show.engine.busk_governor.identities["chorus"].beam == c1


def test_gobo_palettes_one_primary_change_per_change_point_and_the_beam_takes_its_turn():
    engine, changes = _one_change_at_a_time("club_night", gobo="auto")
    bars = [b for b, _ in changes]
    assert all(b - a >= 2 for a, b in zip(bars, bars[1:])), changes
    beam_changes = [dims for _b, dims in changes if "beam" in dims]
    assert beam_changes and all(dims == ["beam"] for dims in beam_changes), changes


def test_gobo_palettes_on_a_rig_without_gobo_wheels_change_nothing():
    from .test_busking_parity import _wash_rig

    show = Show(_wash_rig())
    show.engine.set_palettes(gobo="auto")
    _play(show, [("verse", 0.5)], bars=10)
    assert show.engine._gobo_order == []
    assert show.engine.busk_governor.kinds == B.PRIMARY_CHANGES
    assert not show.engine.gobo_gate.target


def test_gobo_palettes_switched_off_send_the_wheels_home_under_the_same_rule():
    manager, _ = create_venue_rig("club_night")
    show = Show(manager)
    engine = show.engine
    engine.set_palettes(gobo="auto")
    _play(show, [("chorus", 0.7)], bars=10)
    assert any(w != P.OPEN_WHEEL for w in engine.gobo_gate.shown.values())
    engine.set_palettes(gobo="off")
    _play(show, [("chorus", 0.7)], bars=10)
    assert not engine.gobo_gate.target                 # all home, then released
    for fid in engine._gobo_order:
        assert engine.fixtures.fixtures[fid].gobo == 0.0
