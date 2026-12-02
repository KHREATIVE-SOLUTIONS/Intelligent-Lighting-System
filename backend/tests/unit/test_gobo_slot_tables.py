"""
D12c: per-fixture-profile gobo slot tables
==========================================

The D12b gobo/beam palettes pick a fixture's own static gobo slot by meaning
from its profile's table, never a shake or scroll byte, and keep the generic
values on a fixture without a table. With the gobo palette off nothing on the
wire changes. docs/DIMMER_EFFECTS.md (D12c).
"""

import io
import zipfile
from types import SimpleNamespace

import pytest

from app.services.demo.venue_presets import create_venue_rig
from app.services.effects import palettes as P
from app.services.effects.fixture_groups import Fixture, _render_fixture, _to_byte
from app.services.fixture_library.gdtf_parser import parse_gdtf
from app.services.fixture_library.gobo_wheel import (
    GoboWheelTable, byte_level, resolve_table, table_from_value_ranges, tag_for,
)
from app.services.rig.rig_loader import _gobo_table

from .test_busking_parity import BAR_S, FPS, Show

# A chart laid out the way club spots lay theirs out: open, seven static gobos,
# then shakes, then wheel rotation, exactly where the generic 0.82 and 0.92
# (bytes 209 and 234) would land.
CHART = [
    {"name": "Open", "min_value": 0, "max_value": 9},
    {"name": "Dots", "min_value": 10, "max_value": 19},
    {"name": "Star", "min_value": 20, "max_value": 29},
    {"name": "Spiral", "min_value": 30, "max_value": 39},
    {"name": "Leaves breakup", "min_value": 40, "max_value": 49},
    {"name": "Cone", "min_value": 50, "max_value": 59},
    {"name": "Tight beam reducer", "min_value": 60, "max_value": 69},
    {"name": "Gobo 7", "min_value": 70, "max_value": 79},
    {"name": "Gobo 1 shake slow->fast", "min_value": 80, "max_value": 119},
    {"name": "Gobo 7 shake slow->fast", "min_value": 120, "max_value": 159},
    {"name": "Wheel rotation CW fast->slow", "min_value": 160, "max_value": 207},
    {"name": "Wheel rotation CCW slow->fast", "min_value": 208, "max_value": 255},
]
PRISM_CHART = [
    {"name": "No prism (open)", "min_value": 0, "max_value": 19},
    {"name": "Prism in", "min_value": 20, "max_value": 127},
    {"name": "Prism rotation CW", "min_value": 128, "max_value": 255},
]


def _table():
    table = table_from_value_ranges(CHART, PRISM_CHART)
    assert table is not None
    return table


def _byte_of(level):
    return _to_byte(level)


# --- the table ------------------------------------------------------------------------


def test_a_chart_reads_as_open_static_slots_shakes_scrolls_and_a_prism():
    t = _table()
    assert t.open == (0, 9)
    assert [(s.name, s.tag, s.low, s.high) for s in t.slots] == [
        ("Dots", "dots", 10, 19), ("Star", "star", 20, 29), ("Spiral", "spiral", 30, 39),
        ("Leaves breakup", "breakup", 40, 49), ("Cone", "cone", 50, 59),
        ("Tight beam reducer", "sharp", 60, 69), ("Gobo 7", "texture", 70, 79),
    ]
    assert t.shake == ((80, 119), (120, 159))
    assert t.scroll == ((160, 207), (208, 255))
    assert t.prism_in == (20, 127) and t.prism_out == (0, 19)
    # Round trip through the stored (profile column) form.
    again = GoboWheelTable.from_dict(t.to_dict())
    assert again.to_dict() == t.to_dict()


def test_names_that_say_nothing_are_never_taken_for_a_slot():
    ranges = [{"name": "No function", "min_value": 0, "max_value": 9},
              {"name": "Reset", "min_value": 10, "max_value": 19},
              {"name": "Rainbow effect", "min_value": 20, "max_value": 255}]
    assert table_from_value_ranges(ranges) is None
    assert table_from_value_ranges(None) is None and table_from_value_ranges([]) is None
    assert tag_for("Bubbles") == "dots" and tag_for("Gobo 3") == "texture"


def test_a_stored_slot_inside_a_shake_or_scroll_range_is_dropped():
    t = GoboWheelTable.from_dict({
        "open": [0, 9], "shake": [[100, 150]], "scroll": [[200, 255]],
        "slots": [{"index": 1, "min": 10, "max": 19, "name": "Dots"},
                  {"index": 2, "min": 120, "max": 130, "name": "Bad"},
                  {"index": 3, "min": 210, "max": 220, "name": "Worse"},
                  {"index": 4, "min": 0, "max": 6, "name": "In open"},
                  {"index": 5, "min": 300, "max": 2, "name": "Not a byte"}],
    })
    assert [s.name for s in t.slots] == ["Dots"]
    assert GoboWheelTable.from_dict({"slots": []}) is None
    assert GoboWheelTable.from_dict("garbage") is None


def test_every_byte_survives_the_trip_through_a_channel_level():
    for byte in range(256):
        assert _to_byte(byte_level(byte)) == byte


# --- picking by meaning ------------------------------------------------------------------


def test_a_fixture_with_a_table_gets_the_named_slots_centre():
    t = _table()
    soft = P.BEAMS_BY_NAME["soft_texture"]            # dots / breakup_organic
    assert _byte_of(P.wheel_for(soft, 0, True, t)[0]) == 14     # Dots
    assert _byte_of(P.wheel_for(soft, 1, True, t)[0]) == 44     # Leaves breakup
    sharp = P.BEAMS_BY_NAME["sharp"]                  # sharp_cone / tight_spot
    assert _byte_of(P.wheel_for(sharp, 0, True, t)[0]) == 54    # Cone, not 209
    assert _byte_of(P.wheel_for(sharp, 1, True, t)[0]) == 64    # Tight beam reducer, not 234
    stars = P.BEAMS_BY_NAME["star_beams"]             # star / lines: no lines on this wheel
    assert _byte_of(P.wheel_for(stars, 0, True, t)[0]) == 24
    assert _byte_of(P.wheel_for(stars, 1, True, t)[0]) not in (0, 24)   # another static slot
    prism = P.BEAMS_BY_NAME["aerial_prism"]
    gobo, prism_level = P.wheel_for(prism, 0, True, t)
    assert _byte_of(gobo) == 24 and _byte_of(prism_level) == 73        # centre of "Prism in"
    assert P.wheel_for(prism, 0, False, t)[1] == 0.0                    # no prism channel
    assert P.wheel_for(P.BEAMS_BY_NAME["open"], 0, True, t) == P.OPEN_WHEEL
    assert P.slot_name(t, P.wheel_for(soft, 0, True, t)[0]) == "Dots"


def test_palette_values_never_fall_in_a_shake_or_scroll_range():
    t = _table()
    bare = GoboWheelTable.from_dict({     # unnamed slots and no prism: still safe
        "open": [0, 7], "shake": [[64, 127]], "scroll": [[128, 255]],
        "slots": [{"index": i, "min": 8 * i, "max": 8 * i + 7} for i in range(1, 8)],
    })
    for table in (t, bare):
        centres = {s.centre for s in table.slots}
        for palette in P.BEAM_PALETTES:
            for place in range(4):
                gobo, prism = P.wheel_for(palette, place, True, table)
                if palette.gobo_a == "open" and palette.gobo_b == "open":
                    assert gobo == 0.0
                    continue
                byte = _byte_of(gobo)
                assert byte in centres, (palette.name, place, byte)
                assert not table.unsafe(byte), (palette.name, place, byte)
                if palette.prism and table.prism_in is None:
                    assert prism == 0.0        # no prism the table can vouch for


def test_a_fixture_without_a_table_keeps_the_generic_values():
    for palette in P.BEAM_PALETTES:
        for place in range(3):
            assert P.wheel_for(palette, place, True, None) == P.wheel_for(palette, place, True)
    soft = P.BEAMS_BY_NAME["soft_texture"]
    assert P.wheel_for(soft, 0, True, None) == (P.GOBO_SLOTS["dots"], 0.0)


# --- the renderer: repeats of wheel 1 --------------------------------------------------


def test_a_tabled_fixture_holds_its_second_wheel_and_prism_rotation_at_home():
    def head(table):
        f = Fixture(id="h", name="h", dmx_address=1, fixture_type="spot",
                    channels={"dimmer": 0, "gobo": 1, "gobo_2": 2, "prism": 3, "prism_2": 4})
        f.channel_defaults = {"gobo_2": 0, "prism_2": 128}
        f.gobo_table = table
        f.dimmer = 1.0
        f.gobo = byte_level(14)
        f.prism = byte_level(73)
        return f

    plain = _render_fixture(head(None))
    assert plain["gobo_2"] == plain["gobo"] == 14       # unchanged without a table: mirrored
    assert plain["prism_2"] == plain["prism"] == 73
    tabled = _render_fixture(head(_table()))
    assert tabled["gobo"] == 14 and tabled["prism"] == 73
    assert tabled["gobo_2"] == 0 and tabled["prism_2"] == 128   # their homes
    # Gobo palette off (wheels uncommanded): the repeats render identically with or without a table.
    off_plain, off_tabled = head(None), head(_table())
    for f in (off_plain, off_tabled):
        f.gobo = f.prism = 0.0
    assert _render_fixture(off_plain) == _render_fixture(off_tabled)


# --- on the wire ---------------------------------------------------------------------------


def _club(tables):
    """club_night, every gobo head given the chart's table when `tables`."""
    manager, _ = create_venue_rig("club_night")
    heads = [f for f in manager.fixtures.values() if "gobo" in f.channels]
    assert heads
    if tables:
        for i, f in enumerate(heads):
            f.gobo_table = _table() if tables == "all" or i % 2 == 0 else None
    return manager


def _run(manager, gobo, frames=int(32 * BAR_S * FPS), statuses=None):
    show = Show(manager)
    if gobo:
        show.engine.set_palettes(gobo="auto")
    out = []
    sections = (("verse", 0.45), ("chorus", 0.7), ("drop", 0.9), ("breakdown", 0.3))
    for k in range(frames):
        section, energy = sections[min(3, k // int(8 * BAR_S * FPS))]
        show.step(section, energy=energy)
        out.append(bytes(show.wire or b""))
        if statuses is not None and k % int(BAR_S * FPS) == 0:
            statuses.append(show.engine.palettes_status()["gobo"])
    return show, out


def test_on_the_wire_a_tabled_head_shows_its_named_slots_and_never_a_shake_or_scroll():
    statuses = []
    show, frames = _run(_club("all"), gobo=True, statuses=statuses)
    engine = show.engine
    table = _table()
    centres = {s.centre for s in table.slots}
    seen = set()
    heads = [f for f in engine.fixtures.fixtures.values()
             if "gobo" in f.channels and int(f.universe or 0) == 0]
    for frame in frames:
        if not frame:
            continue
        for f in heads:
            byte = frame[f.dmx_address - 1 + f.channels["gobo"]]
            home = int((f.channel_defaults or {}).get("gobo", 0))
            if byte == home:
                continue
            assert byte in centres and not table.unsafe(byte), (f.id, byte)
            seen.add(byte)
    assert seen, "the palettes put the heads' own gobos on the wire"
    # The status names the fixtures' own slots on show (none while the palette is open beams).
    names = {s.name for s in table.slots}
    assert all(s["tabled"] == len(engine._gobo_order) for s in statuses)
    shown = [s["slots"] for s in statuses if s["slots"]]
    assert shown and all(set(slots) <= names for slots in shown)


def test_on_the_wire_a_head_without_a_table_keeps_the_generic_bytes():
    show, frames = _run(_club("half"), gobo=True)
    engine = show.engine
    generic = {_to_byte(v) for v in P.GOBO_SLOTS.values()}
    centres = {s.centre for s in _table().slots}
    saw_generic = saw_tabled = False
    for f in engine.fixtures.fixtures.values():
        if "gobo" not in f.channels or int(f.universe or 0) != 0:
            continue
        slot = f.dmx_address - 1 + f.channels["gobo"]
        bytes_seen = {frame[slot] for frame in frames if frame}
        if f.gobo_table is None:
            assert bytes_seen <= generic, (f.id, bytes_seen)
            saw_generic |= len(bytes_seen) > 1
        else:
            assert bytes_seen <= centres | {0}, (f.id, bytes_seen)
            saw_tabled |= len(bytes_seen) > 1
    assert saw_generic and saw_tabled


def test_with_the_gobo_palette_off_tables_change_no_byte():
    _, without = _run(_club(None), gobo=False)
    _, with_tables = _run(_club("all"), gobo=False)
    assert without and without == with_tables


# --- where a table comes from ---------------------------------------------------------------


def _gdtf_with_wheel(shake_suffix=" shake") -> bytes:
    sets = "".join(
        f'<ChannelSet Name="{n}" DMXFrom="{d}/1" WheelSlotIndex="{i}"/>'
        for n, d, i in (("Open", 0, 1), ("", 10, 2), ("", 20, 3), ("", 30, 4))
    )
    shake_sets = "".join(
        f'<ChannelSet Name="{n}{shake_suffix}" DMXFrom="{d}/1" WheelSlotIndex="{i}"/>'
        for n, d, i in (("Dots", 40, 2), ("Star", 70, 3), ("Breakup", 100, 4))
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?><GDTF DataVersion="1.2">'
        '<FixtureType Name="Club Spot" ShortName="CS" LongName="Club Spot" Manufacturer="Test"'
        ' Description="" FixtureTypeID="AAAA-1111" RefFT="">'
        '<AttributeDefinitions/>'
        '<Wheels><Wheel Name="Gobo1"><Slot Name="Open"/><Slot Name="Dots"/>'
        '<Slot Name="Star"/><Slot Name="Breakup"/></Wheel></Wheels>'
        '<PhysicalDescriptions/><Models/><Geometries/>'
        '<DMXModes><DMXMode Name="Std" Geometry="Base"><DMXChannels>'
        '<DMXChannel DMXBreak="1" Offset="1" Geometry="Head"><LogicalChannel Attribute="Dimmer">'
        '<ChannelFunction Name="Dimmer" Attribute="Dimmer" DMXFrom="0/1"/></LogicalChannel></DMXChannel>'
        '<DMXChannel DMXBreak="1" Offset="2" Geometry="Head"><LogicalChannel Attribute="Gobo1">'
        f'<ChannelFunction Name="Select" Attribute="Gobo1" DMXFrom="0/1" Wheel="Gobo1">{sets}</ChannelFunction>'
        f'<ChannelFunction Name="Shake" Attribute="Gobo1SelectShake" DMXFrom="40/1" Wheel="Gobo1">{shake_sets}'
        '</ChannelFunction>'
        '<ChannelFunction Name="Spin" Attribute="Gobo1WheelSpin" DMXFrom="128/1" Wheel="Gobo1"/>'
        '</LogicalChannel></DMXChannel>'
        '<DMXChannel DMXBreak="1" Offset="3" Geometry="Head"><LogicalChannel Attribute="Prism1">'
        '<ChannelFunction Name="Open" Attribute="NoFeature" DMXFrom="0/1"/>'
        '<ChannelFunction Name="Prism" Attribute="Prism1" DMXFrom="20/1"/>'
        '<ChannelFunction Name="Rot" Attribute="Prism1PosRotate" DMXFrom="128/1"/>'
        '</LogicalChannel></DMXChannel>'
        '</DMXChannels><Relations/></DMXMode></DMXModes>'
        '</FixtureType></GDTF>'
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("description.xml", xml)
    return buffer.getvalue()


def test_gdtf_import_fills_the_table_from_its_wheel_and_functions():
    parsed = parse_gdtf(_gdtf_with_wheel())
    stored = parsed["gobo_wheel"]
    assert stored["source"] == "gdtf"
    table = GoboWheelTable.from_dict(stored)
    assert table.open == (0, 9)
    assert [(s.index, s.name, s.tag, s.low, s.high) for s in table.slots] == [
        (1, "Dots", "dots", 10, 19), (2, "Star", "star", 20, 29), (3, "Breakup", "breakup", 30, 39),
    ]
    # The shake function's sets carry the slots' names, and are still shakes.
    assert table.shake == ((40, 127),)
    assert table.scroll == ((128, 255),)
    assert table.prism_in == (20, 127) and table.prism_out == (0, 19)
    # The generic sharp-beam bytes would have shaken or spun this wheel; the table's never do.
    assert table.unsafe(_to_byte(P.GOBO_SLOTS["sharp_cone"]))
    for palette in P.BEAM_PALETTES:
        for place in range(2):
            assert not table.unsafe(_to_byte(P.wheel_for(palette, place, True, table)[0]))


def test_gdtf_without_wheel_data_has_no_table():
    from .test_gdtf_parser import gdtf_archive
    plain = parse_gdtf(gdtf_archive([("Std", [{"offset": "1", "attribute": "Dimmer"},
                                              {"offset": "2", "attribute": "Gobo1"}])]))
    assert plain["gobo_wheel"] is None


def test_a_gdtf_profile_never_reads_a_table_from_its_flattened_set_names():
    """A GDTF's value_ranges flatten every function's ChannelSets, so a shake
    function's sets named like the slots ("Dots") would read as static slots.
    A GDTF profile with no stored table (imported before D12c) has none."""
    parsed = parse_gdtf(_gdtf_with_wheel(shake_suffix=""))
    gobo = [c for c in parsed["modes"][0]["channels"] if c["channel_type"] == "gobo"][0]
    names = [r["name"] for r in gobo["value_ranges"]]
    assert names.count("Dots") == 1 and any(r["min_value"] == 40 for r in gobo["value_ranges"])
    mode = SimpleNamespace(channels=[_channel(2, "gobo", "Gobo1", gobo["value_ranges"])])
    profile = SimpleNamespace(gobo_wheel=None, source="gdtf", manufacturer="T", model="M")
    assert _gobo_table(profile, mode) is None            # generic, not a misread shake
    profile.gobo_wheel = parsed["gobo_wheel"]
    table = _gobo_table(profile, mode)                  # the stored table, read by attribute
    for palette in P.BEAM_PALETTES:
        for place in range(2):
            byte = _to_byte(P.wheel_for(palette, place, True, table)[0])
            assert not 40 <= byte <= 255, (palette.name, place, byte)


def _ofl_static_bytes(raw_channel, wheels):
    """The bytes where an OFL channel holds one whole gobo still (ground truth)."""
    static = set()
    for cap in raw_channel.get("capabilities") or []:
        if cap.get("type") != "WheelSlot" or "slotNumber" not in cap:
            continue
        number = cap["slotNumber"]
        if not float(number).is_integer():
            continue                       # between two slots: half a gobo
        wheel = wheels.get(cap.get("wheel") or raw_channel.get("_key"), {})
        slots = wheel.get("slots") or []
        index = int(number) - 1
        if 0 <= index < len(slots) and str((slots[index] or {}).get("type")) == "Open":
            continue
        low, high = cap["dmxRange"]
        static.update(range(int(low), int(high) + 1))
    return static


def test_on_every_ofl_snapshot_wheel_a_table_slot_is_a_whole_still_gobo():
    """Ground truth from the local OFL snapshot: every slot the classifier accepts
    from a converted gobo channel's names sits on a WheelSlot capability with one
    whole slot number, so no pick can be a shake, a rotation or a half slot."""
    from app.services.fixture_library.ofl_snapshot import get_snapshot

    snapshot = get_snapshot()
    if not snapshot.available:
        pytest.skip("no OFL snapshot")
    fixtures = snapshot._data["fixtures"]
    tables = checked = 0
    wrong = []
    for key, raw in fixtures.items():
        manufacturer, _, model = key.partition("/")
        converted = snapshot.convert(manufacturer, model)
        if not converted:
            continue
        for mode in converted.get("modes", []):
            for ch in mode.get("channels", []):
                if ch.get("channel_type") != "gobo" or not ch.get("value_ranges"):
                    continue
                raw_channel = dict((raw.get("availableChannels") or {}).get(ch["name"]) or {})
                if not raw_channel:
                    continue
                raw_channel["_key"] = ch["name"]
                table = table_from_value_ranges(ch["value_ranges"])
                if table is None:
                    continue
                tables += 1
                static = _ofl_static_bytes(raw_channel, raw.get("wheels") or {})
                for palette in P.BEAM_PALETTES:
                    for place in range(2):
                        byte = _to_byte(P.wheel_for(palette, place, True, table)[0])
                        checked += 1
                        if byte and byte not in static:
                            wrong.append((key, ch["name"], palette.name, byte))
            break                          # one mode per fixture: the layouts repeat
    assert tables > 20, tables
    assert not wrong, wrong[:20]


def _channel(number, kind, name, ranges=None):
    return SimpleNamespace(channel_number=number, channel_type=kind, name=name,
                           is_fine=False, value_ranges=ranges)


def test_the_loader_takes_the_stored_table_else_the_gobo_channels_named_ranges():
    mode = SimpleNamespace(channels=[
        _channel(1, "dimmer", "Dimmer"),
        _channel(2, "gobo", "Gobo Wheel 1", CHART),
        _channel(3, "gobo", "Gobo Wheel 2", [{"name": "Gobo 1", "min_value": 100, "max_value": 110}]),
        _channel(4, "prism", "Prism", PRISM_CHART),
        _channel(5, "prism", "Prism Rotation", [{"name": "Prism in", "min_value": 200, "max_value": 255}]),
    ])
    profile = SimpleNamespace(gobo_wheel=None, manufacturer="T", model="M")
    derived = _gobo_table(profile, mode)
    assert derived is not None and derived.slots[0].name == "Dots"     # wheel 1, not wheel 2
    assert derived.prism_in == (20, 127)                                 # the prism, not its rotation
    stored = {"source": "manual", "slots": [{"index": 1, "min": 30, "max": 40, "name": "Flower"}]}
    profile.gobo_wheel = stored
    assert [s.name for s in _gobo_table(profile, mode).slots] == ["Flower"]
    profile.gobo_wheel = {"slots": "garbage"}
    assert _gobo_table(profile, mode).slots[0].name == "Dots"            # bad stored: ranges
    bare = SimpleNamespace(channels=[_channel(2, "gobo", "Gobo", None)])
    profile.gobo_wheel = None
    assert _gobo_table(profile, bare) is None                            # neither: generic


def test_the_importer_and_the_stored_form_carry_the_table():
    from app.services.fixture_library.importer import library_fixture

    row = library_fixture({"manufacturer": "T", "model": "M", "gobo_wheel": _table().to_dict()})
    assert resolve_table(row.gobo_wheel).to_dict() == _table().to_dict()
    assert library_fixture({"manufacturer": "T", "model": "M"}).gobo_wheel is None
