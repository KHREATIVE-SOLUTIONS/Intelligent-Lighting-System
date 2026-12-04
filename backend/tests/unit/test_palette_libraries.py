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
    # #71: the cap (3 key colours) is on by default; the libraries stay off.
    assert s.as_dict() == {"colour": "designed", "gobo": "off", "position": "looks", "cap": "3"}
    s.load(tmp_path)                                   # no file: the defaults
    assert s.as_dict() == P.DEFAULTS
    s.set(colour="library", gobo="auto", position="focus")
    again = P.PaletteSettings()
    again.load(tmp_path)
    assert again.as_dict() == {"colour": "library", "gobo": "auto", "position": "focus", "cap": "3"}
    # One bad value and nothing changes.
    with pytest.raises(ValueError):
        again.set(colour="designed", gobo="sometimes")
    assert again.colour == "library"
    (tmp_path / P.FILENAME).write_text('{"colour": "plaid", "gobo": "auto"}')
    third = P.PaletteSettings()
    third.load(tmp_path)
    assert third.as_dict() == {"colour": "designed", "gobo": "auto", "position": "looks", "cap": "3"}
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


def test_colour_library_a_head_held_in_black_keeps_the_bed_that_went_with_its_colour():
    from app.services.effects.move_in_black import HeldLook

    manager, _ = create_venue_rig("club_night")
    show = Show(manager)
    engine = show.engine
    engine.set_palettes(colour="library")
    _play(show, [("verse", 0.45)], bars=2)
    beams, bed, bars = engine._scheme_roles
    fixture = next(iter(engine.fixtures.fixtures.values()))
    fid = str(fixture.id)
    # A colour off the scheme by a rounding error still finds its bed.
    held_colour = (beams[0] + 1e-9, beams[1], beams[2])
    engine.move_in_black.held[fid] = HeldLook(pattern=None, colour=held_colour, section="verse")
    try:
        engine._mib_colour(fixture, 0, live_roles.WASH, 0.0)
        assert (fixture.red, fixture.green, fixture.blue) == pytest.approx(bed, abs=1e-6)
        engine._mib_colour(fixture, 0, live_roles.BAR, 0.0)
        assert (fixture.red, fixture.green, fixture.blue) == pytest.approx(bars, abs=1e-6)
        # A designed colour (no scheme) keeps the derived bed, as before.
        engine.move_in_black.held[fid] = HeldLook(pattern=None, colour=(0.2, 0.4, 0.9), section="verse")
        engine._mib_colour(fixture, 0, live_roles.WASH, 0.0)
        derived = live_roles.secondary_colour(0.2, 0.4, 0.9, "verse")
        assert (fixture.red, fixture.green, fixture.blue) != pytest.approx(bed, abs=1e-3)
        assert engine._scheme_partner_of((0.2, 0.4, 0.9)) is None and derived is not None
    finally:
        engine.move_in_black.held.pop(fid, None)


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


def test_gobo_a_clock_that_locks_mid_phrase_is_not_a_phrase_start():
    """A lock picks its own origin; that first frame is no phrase line, so lit wheels keep waiting.
    Judged on the wire, not on the engine's own flag."""
    manager, _ = create_venue_rig("club_night")
    show = Show(manager)
    engine = show.engine
    engine.set_palettes(gobo="auto")
    show.locked = False
    _play(show, [("chorus", 0.7)], bars=6)
    assert engine.gobo_gate.waiting(), "lit wheels are waiting when the clock locks"
    slots = _gobo_slots(engine)
    show.locked = True
    prev = bytes(show.wire)
    lit_changes = []
    for _ in range(int(1 * BAR_S * FPS)):          # the first bar of the lock: no phrase line in it
        show.step("chorus", energy=0.7)
        wire = bytes(show.wire)
        for fid, dim_slot, gobo_slot in slots:
            if wire[gobo_slot] != prev[gobo_slot] and wire[dim_slot] != 0:
                lit_changes.append((fid, show.bar()))
        prev = wire
    assert lit_changes == []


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


# --- position palettes (focus points) ----------------------------------------------------


def _club_rig(anchors=None):
    from app.services.effects import live_looks as L

    manager, _ = create_venue_rig("club_night")
    movers = [f for f in manager.fixtures.values()
              if "pan" in f.channels and float(getattr(f, "pan_range", 0) or 0) > 0]
    return L, L.build_rig(movers, anchors)


def test_position_palettes_are_reachable_by_name_and_leave_the_library_looks_alone():
    from app.services.effects import live_looks as L

    assert not set(L.PALETTE_LOOKS) & set(L.LOOKS)
    assert set(L.POSITIONS) == {"centre", "columns", "fan", "cross"}   # unchanged
    for p in P.POSITION_PALETTES:
        name = P.palette_look_name(p.name, "columns_tilt_ripple")
        assert name in L.PALETTE_LOOKS, name
    # The ceiling sweep always sweeps; a fly-out holds on a palette.
    assert P.palette_look_name("ceiling", "centre_tilt_unison") == "pal_ceiling_sweep_unison"
    assert P.palette_look_name("floor", "centre_fly_fan") == "pal_floor_hold"
    assert P.palette_look_name("audience", "fan_circle_ripple") == "pal_audience_circle_ripple"


def test_position_palettes_aim_at_the_rooms_focus_targets_when_the_rig_has_a_room():
    from app.services.focus_presets.targets import default_targets

    shell = {"room": {"width": 16.0, "depth": 20.0},
             "risers": [{"kind": "stage", "is_dj_booth": True, "center_x": 0.0, "center_z": -8.0,
                         "width": 4.0, "depth": 2.0, "base_height": 0.0, "height": 1.0}],
             "dance_floor": {"center_x": 1.0, "center_z": 3.0, "radius": 4.0}}
    anchors = P.anchors_from_targets(default_targets(shell))
    assert set(anchors) == {"dj_booth", "floor", "audience"}
    assert anchors["floor"] == (1.0, 0.0, 3.0)
    L, rig = _club_rig(anchors)
    landed = 0
    for head in rig.heads:
        assert L.head_target("pal_floor_hold", head, rig, 0.0) == L._keep_in_front(head, (1.0, 0.0, 3.0))
        # Where the beam really lands, through pan and tilt: on the room's dance-floor
        # point, wherever the point is in front of the truss and inside the lean limit.
        dx, dz = 1.0 - head.x, 3.0 - head.z
        lean = math.degrees(math.atan2(math.hypot(dx, dz), head.y))
        if L._keep_in_front(head, (1.0, 0.0, 3.0)) != (1.0, 0.0, 3.0) or lean > L.LEAN_MAX_DEG:
            continue
        pan, tilt = L.head_pan_tilt("pal_floor_hold", head, rig, 0.0)
        x, _y, z = L.landing(head, pan, tilt)
        assert (x, z) == (pytest.approx(1.0, abs=0.01), pytest.approx(3.0, abs=0.01)), head.fid
        landed += 1
    assert landed >= 4
    # The audience line: heads spread along it by their place on the truss, mirrored.
    (ax, ay, az), (bx, _by, _bz) = anchors["audience"]
    for head in rig.heads:
        x, y, z = L.palette_audience(head, rig)
        assert y == pytest.approx(ay) and z == pytest.approx(az)
        assert x == pytest.approx(ax + (bx - ax) * (head.u + 1) / 2)
    # Without a room the rig's own geometry places the same palettes.
    _L, bare = _club_rig(None)
    assert L.palette_floor(bare.heads[0], bare) == bare.focus


def test_position_palette_ceiling_sweep_throws_high_and_stays_inside_the_lean_limit():
    L, rig = _club_rig()
    leans = []
    for head in rig.heads:
        for beats in (0.0, 1.0, 2.0, 3.0):
            pan, tilt = L.head_pan_tilt("pal_ceiling_sweep_unison", head, rig, beats)
            leans.append(abs(tilt))
    assert max(leans) <= L.LEAN_MAX_DEG + 1e-6
    assert statistics.mean(leans) > 55.0              # high and far: the most a look throws


def _position_state(engine):
    return engine._position_palette, engine._rebuild_look_movement


def test_position_palettes_a_returning_section_recalls_its_focus_point():
    manager, _ = create_venue_rig("club_night")
    show = Show(manager)
    show.engine.set_palettes(position="focus")
    (_, v1), (_, c1), (_, v2), (_, c2) = _play(show, SONG, probe=_position_state)
    assert v1[0] in P.POSITIONS_BY_NAME and c1[0] in P.POSITIONS_BY_NAME and v1[0] != c1[0]
    assert v1[1].startswith("pal_") and c1[1].startswith("pal_")
    assert (v2, c2) == (v1, c1)
    assert show.engine.busk_governor.identities["verse"].position == v1[0]


def test_position_palettes_one_primary_change_per_change_point():
    engine, changes = _one_change_at_a_time("club_night", position="focus")
    bars = [b for b, _ in changes]
    assert all(b - a >= 2 for a, b in zip(bars, bars[1:])), changes
    moves = [dims for _b, dims in changes if dims == ["position"]]
    assert moves, changes                       # the heads move to the next focus point, alone
    for _b, dims in changes[1:]:
        # Inside the section the library look (dimmer shape, strobe mode) stays: a
        # focus change is the position and nothing else.
        assert "look" not in dims, changes
        assert len(dims) == 1, changes
    assert engine._rebuild_look_movement.startswith("pal_")


def test_position_palettes_room_targets_come_with_the_rig_and_go_with_it():
    from app.services.focus_presets.targets import default_targets

    manager, _ = create_venue_rig("club_night")
    show = Show(manager)
    engine = show.engine
    engine.set_focus_targets(default_targets({"room": {"width": 12.0, "depth": 14.0}}))
    assert set(engine._focus_anchors) == {"floor", "audience"}         # no booth in that room
    assert engine.palettes_status()["position"]["room_targets"] == ["audience", "floor"]
    engine.set_fixture_manager(create_venue_rig("small_nightclub")[0])
    assert engine._focus_anchors is None                                # a new rig, a new room
    engine.set_focus_targets(None)
    assert engine._focus_anchors is None


# --- all three together ------------------------------------------------------------------


def test_all_palettes_together_one_change_at_a_time_and_a_frame_well_under_50_ms():
    engine, changes = _one_change_at_a_time("club_night", colour="library", gobo="auto", position="focus")
    for _b, dims in changes[1:]:
        assert len(dims) == 1, changes
    seen = {d[0] for _b, d in changes[1:]}
    assert {"position", "colour", "beam"} <= seen, changes
    status = engine.palettes_status()
    assert status["colour"]["scheme"] and status["gobo"]["palette"] and status["position"]["palette"]

    # Cost: 200 moving heads, every one with a gobo wheel and a prism, palettes on
    # against palettes off. The added cost per frame is the hard rule (< 50 ms);
    # it is far below that.
    def cost(**settings):
        show = Show(_mover_rig(200))
        show.engine.set_palettes(**settings)
        for _ in range(int(4 * BAR_S * FPS)):
            show.step("chorus", energy=0.7)
        return sorted(show.update_s[30:])

    off = cost()
    on = cost(colour="library", gobo="auto", position="focus")
    added = statistics.median(on) - statistics.median(off)
    assert added < 0.010, (statistics.median(off), statistics.median(on))
    # The 95th percentile, not the max: one scheduler stall under load is not the frame's cost.
    assert on[int(0.95 * len(on))] < 0.050


def _mover_rig(n):
    from app.services.demo.venue_presets import MOVER_CHANNELS
    from app.services.effects.fixture_groups import Fixture, FixtureGroupManager

    manager = FixtureGroupManager()
    per_universe = 512 // 16
    manager.add_fixtures([
        Fixture(id=f"mh{i}", name=f"Mover {i}", universe=i // per_universe,
                dmx_address=1 + 16 * (i % per_universe), x=float(i % 20) - 9.5, y=6.0,
                z=float(i // 20) - 4.5, fixture_type="spot", pan_range=540.0, tilt_range=270.0,
                channels=dict(MOVER_CHANNELS))
        for i in range(n)
    ])
    return manager
