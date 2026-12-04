"""
Fixture Grouping System
Manages fixture groups for applying effects (odd/even, left/right, etc.)
"""

from enum import Enum
from typing import Any, List, Dict, Optional, Callable
from dataclasses import dataclass, field
import math

from app.services.dmx.channel_ranges import ChannelRangeValues, conventional_ranges
from app.services.dmx.fixture_realism import IDENTITY_CURVES, normalise_curve
from app.services.dmx.output_stage import (
    ROLE_COLOUR, ROLE_COLOUR_INVERTED, ROLE_FIXED, ROLE_INTENSITY, ROLE_INTENSITY_INVERTED,
)


class GroupType(Enum):
    """Predefined group types for common fixture arrangements."""
    ALL = "all"
    ODD = "odd"
    EVEN = "even"
    LEFT = "left"
    RIGHT = "right"
    CENTER = "center"
    OUTER = "outer"
    FRONT = "front"
    BACK = "back"
    CUSTOM = "custom"


@dataclass
class Fixture:
    """Represents a single fixture with DMX addressing and position."""
    id: str
    name: str
    dmx_address: int
    universe: int = 0

    # Channel offsets within fixture
    channels: Dict[str, int] = field(default_factory=dict)

    # Physical position (for spatial effects)
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0

    # Fixture type for grouping
    fixture_type: str = "mover"  # mover, wash, bar, strobe

    # Which way the body is turned, in degrees about the vertical: 0 faces
    # downstage (+Z), +90 faces +X. The rig's `rotation_y`. Aiming a beam at a
    # point in the room has to take it off the pan, or a head hung turned
    # round points somewhere else.
    yaw: float = 0.0

    # Physical capability, read from the fixture profile
    pan_range: float = 540.0
    tilt_range: float = 270.0

    # Profile clamps: channel name -> (min_value, max_value)
    channel_limits: Dict[str, tuple] = field(default_factory=dict)

    # Profile homes: channel name -> the DMX value the profile parks it at
    channel_defaults: Dict[str, int] = field(default_factory=dict)

    # Profile value ranges: channel name -> ChannelRangeValues, for the shutter,
    # strobe and dimmer channels whose profile says which bytes open, close
    # and strobe. A channel missing from here is driven on fixed numbers.
    range_values: Dict[str, ChannelRangeValues] = field(default_factory=dict)

    # D9, fixture realism, from the profile (`fixture_realism.resolve_realism`).
    # The curve is applied in the output stage; the lamp's rise and fall are a
    # model for the previs, which nothing in the output path reads. The
    # defaults are an LED's and change no byte. `profile_id` is the library
    # row, so a profile edit reaches the fixtures built from it.
    dimmer_curve: str = "linear"
    lamp_type: str = "led"
    rise_ms: float = 0.0
    fall_ms: float = 0.0
    profile_id: Optional[int] = None

    # D12c: the profile's gobo wheel slot table (fixture_library.gobo_wheel.
    # GoboWheelTable), or None: the gobo palettes use their generic values.
    # With a table, a repeated gobo or prism channel (a second wheel or a prism
    # rotation typed alike) is held at its home rather than mirroring wheel 1.
    gobo_table: Optional[Any] = None

    # Current state
    pan: float = 0.0
    tilt: float = 0.0
    dimmer: float = 0.0
    red: float = 0.0
    green: float = 0.0
    blue: float = 0.0
    white: float = 0.0
    strobe: float = 0.0
    # D8: the fixture's own strobe as a rate in Hz, 0 for none. Set by the
    # engine's one strobe path (already clamped), cleared on every frame, and
    # mapped onto the shutter or strobe channel by `_render_fixture`.
    strobe_hz: float = 0.0
    amber: float = 0.0
    uv: float = 0.0
    lime: float = 0.0
    indigo: float = 0.0
    zoom: float = 0.5
    focus: float = 0.5
    gobo: float = 0.0
    gobo_rotation: float = 0.0
    gobo2: float = 0.0
    gobo2_rotation: float = 0.0
    animation: float = 0.0
    prism: float = 0.0
    color_wheel: float = 0.0
    # Mechanical flags carry the channel's own value, where 0 is iris open, frost
    # and framing out of the beam, and no colour correction.
    iris: float = 0.0
    frost: float = 0.0
    framing: float = 0.0
    cto: float = 0.0
    ctb: float = 0.0

    def has_channel(self, name: str) -> bool:
        """Check whether the fixture's profile declares a channel type."""
        return name in self.channels

    # Which slot the gobo engine has selected, 0 being open. The wheel's DMX value
    # is `gobo`; this is the engine-side index the selection logic reasons about.
    gobo_index: float = 0.0

    def get_channel_address(self, channel_name: str) -> Optional[int]:
        """Get absolute DMX address for a channel."""
        if channel_name in self.channels:
            return self.dmx_address + self.channels[channel_name]
        return None

    def set_color_rgb(self, r: float, g: float, b: float):
        """Set RGB color (0-1 range)."""
        self.red = max(0, min(1, r))
        self.green = max(0, min(1, g))
        self.blue = max(0, min(1, b))

    def set_color_hsv(self, h: float, s: float, v: float):
        """Set color from HSV (h: 0-360, s: 0-1, v: 0-1)."""
        h = h % 360
        c = v * s
        x = c * (1 - abs((h / 60) % 2 - 1))
        m = v - c

        if h < 60:
            r, g, b = c, x, 0
        elif h < 120:
            r, g, b = x, c, 0
        elif h < 180:
            r, g, b = 0, c, x
        elif h < 240:
            r, g, b = 0, x, c
        elif h < 300:
            r, g, b = x, 0, c
        else:
            r, g, b = c, 0, x

        self.red = r + m
        self.green = g + m
        self.blue = b + m


@dataclass
class FixtureGroup:
    """A group of fixtures that can be controlled together."""
    name: str
    group_type: GroupType
    fixture_ids: List[str] = field(default_factory=list)

    # Phase offset for chase effects (0-1 per fixture)
    phase_offsets: List[float] = field(default_factory=list)

    def __post_init__(self):
        # Auto-generate phase offsets if not provided
        if not self.phase_offsets and self.fixture_ids:
            count = len(self.fixture_ids)
            self.phase_offsets = [i / count for i in range(count)]

    def get_phase_offset(self, fixture_index: int) -> float:
        """Get phase offset for a fixture in this group."""
        if fixture_index < len(self.phase_offsets):
            return self.phase_offsets[fixture_index]
        return 0.0


COLOR_CHANNELS = ('red', 'green', 'blue', 'white', 'amber', 'uv', 'lime', 'indigo')
RGB_CHANNELS = ('red', 'green', 'blue')
# Subtractive mixing: each flag removes the additive component it is paired with.
CMY_CHANNELS = {'cyan': 'red', 'magenta': 'green', 'yellow': 'blue'}
COLOR_BEARING_CHANNELS = COLOR_CHANNELS + tuple(CMY_CHANNELS)
LEVEL_CHANNELS = (
    'zoom', 'focus', 'gobo', 'gobo_rotation', 'gobo2', 'gobo2_rotation',
    'animation', 'prism', 'color_wheel', 'iris', 'frost', 'framing', 'cto', 'ctb',
)
PASSIVE_CHANNELS = ('macro', 'effect', 'speed')


def _level(value, default: float = 0.0) -> float:
    """A state value as a float. Profiles and adapters may hand us None."""
    if value is None:
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    # NaN survived the clamps downstream as full on (max(0, min(1, nan)) is 1),
    # sending a dimmer to 255 and a head to its end stop; inf aborted the frame.
    return number if math.isfinite(number) else default


def _to_byte(value) -> int:
    """Scale a 0-1 state value to a DMX byte."""
    return max(0, min(255, int(_level(value) * 255)))


def canonical_channel_name(name: str) -> str:
    """The channel type a repeated-channel alias ("dimmer_2") stands for."""
    text = str(name)
    base, _, suffix = text.rpartition('_')
    return base if base and suffix.isdigit() else text


def profile_range_values(fixture, channel_name: str) -> Optional[ChannelRangeValues]:
    """What the fixture's profile says a shutter, strobe or dimmer channel's
    bytes mean, or None when it says nothing and the caller's fixed numbers
    stand. Set by adapters after construction, so anything may be in there."""
    ranges = getattr(fixture, 'range_values', None)
    if not isinstance(ranges, dict):
        return None
    values = ranges.get(channel_name)
    return values if isinstance(values, ChannelRangeValues) else None


STROBE_CHANNELS = ('shutter', 'strobe')


def strobe_ranges(fixture, channel_name: str) -> Optional[ChannelRangeValues]:
    """A shutter or strobe channel's bytes for D8: the profile's ranges, or
    the conventional reading of a channel whose profile carries none."""
    base = canonical_channel_name(channel_name)
    if base not in STROBE_CHANNELS:
        return None
    return profile_range_values(fixture, channel_name) or conventional_ranges(base)


def strobe_drive_channel(fixture, hz) -> Optional[str]:
    """The channel a strobe at `hz` is driven on: the fixture's shutter if its
    plain strobe range can run at that rate, else its strobe channel if that
    can. None: neither can (no such channel, no plain strobe range, or a rate
    below the range's slowest), and the strobe falls back to the dimmer."""
    channels = getattr(fixture, 'channels', None) or {}
    for name in STROBE_CHANNELS:
        if name not in channels:
            continue
        ranges = strobe_ranges(fixture, name)
        if ranges is not None and ranges.strobe_byte_for_hz(hz) is not None:
            return name
    return None


def fixture_shutter_guards(fixture) -> Dict[int, ChannelRangeValues]:
    """D8: the fixture's shutter and strobe slots (0-based), each with what
    reads its bytes, for the output stage's shutter guard."""
    base = int(getattr(fixture, 'dmx_address', 0) or 0) - 1
    if not 0 <= base < 512:
        return {}
    guards: Dict[int, ChannelRangeValues] = {}
    for name, offset in (getattr(fixture, 'channels', None) or {}).items():
        ranges = strobe_ranges(fixture, name)
        if ranges is None:
            continue
        try:
            slot = base + int(offset)
        except (TypeError, ValueError):
            continue
        if 0 <= slot < 512:
            guards[slot] = ranges
    return guards


def _render_fixture(fixture: Fixture, master: float = 1.0) -> Dict[str, int]:
    """Map a fixture's state onto the channel types its profile declares.

    ``master`` is the operator's grand master. It scales intensity only, the
    way a console's grand master does: the dimmer channel, or the colour
    values on a fixture whose intensity lives in its colour mix. Position,
    beam and wheel channels are untouched, so pulling the master down never
    moves a head.
    """
    values: Dict[str, int] = {}
    homes = fixture.channel_defaults or {}

    def home(name: str) -> int:
        """Where a channel the engine is not commanding parks.

        0 is not universally safe: on a blade or a wheel rotation it is a
        mechanical end stop, which is why profiles carry a default per channel.
        """
        try:
            return max(0, min(255, int(homes.get(name, 0))))
        except (TypeError, ValueError):
            return 0

    master = max(0.0, min(1.0, _level(master, 1.0)))
    dimmer = max(0.0, min(1.0, _level(fixture.dimmer))) * master

    has_dimmer = fixture.has_channel('dimmer')
    if has_dimmer:
        dimmer_range = profile_range_values(fixture, 'dimmer')
        values['dimmer'] = (
            dimmer_range.dimmer_byte(dimmer) if dimmer_range is not None else _to_byte(dimmer)
        )
        color_scale = 1.0
    elif any(fixture.has_channel(name) for name in COLOR_BEARING_CHANNELS):
        # No intensity channel: intensity has to live in the colour values.
        color_scale = dimmer
    else:
        color_scale = 1.0

    for name in COLOR_CHANNELS:
        if fixture.has_channel(name):
            values[name] = _to_byte(_level(getattr(fixture, name, 0.0)) * color_scale)

    # A fixture that also declares additive red/green/blue emitters mixes
    # additively, so its cyan/magenta/yellow are emitters of their own rather
    # than subtractive flags. Complementing those lights them fully at blackout.
    subtractive = not any(fixture.has_channel(name) for name in RGB_CHANNELS)

    # 0 is full open on a subtractive flag: intensity scales the additive component
    # before it is complemented, or a blackout would open every flag to white.
    for name, source in CMY_CHANNELS.items():
        if not fixture.has_channel(name):
            continue
        if subtractive:
            values[name] = 255 - _to_byte(_level(getattr(fixture, source, 0.0)) * color_scale)
        else:
            values[name] = home(name)

    # A pan_range of 0 marks a fixture that cannot move, so neither axis is driven.
    pan_range = _level(fixture.pan_range)
    tilt_range = _level(fixture.tilt_range)
    if pan_range > 0:
        if fixture.has_channel('pan'):
            pan_norm = max(0.0, min(1.0, (_level(fixture.pan) + pan_range / 2.0) / pan_range))
            if fixture.has_channel('pan_fine'):
                pan_16 = int(round(pan_norm * 65535.0))
                values['pan'] = (pan_16 >> 8) & 0xFF
                values['pan_fine'] = pan_16 & 0xFF
            else:
                values['pan'] = int(round(pan_norm * 255.0))

        if tilt_range > 0 and fixture.has_channel('tilt'):
            tilt_norm = max(0.0, min(1.0, (_level(fixture.tilt) + tilt_range / 2.0) / tilt_range))
            if fixture.has_channel('tilt_fine'):
                tilt_16 = int(round(tilt_norm * 65535.0))
                values['tilt'] = (tilt_16 >> 8) & 0xFF
                values['tilt_fine'] = tilt_16 & 0xFF
            else:
                values['tilt'] = int(round(tilt_norm * 255.0))

    strobe = max(0.0, min(1.0, _level(fixture.strobe)))
    # D8: a strobe asked for in Hz goes on one channel, at the byte its
    # profile gives for that rate; the fixture's other shutter and strobe
    # channels rest open. A rate nothing here can run is no strobe at all.
    strobe_hz = max(0.0, _level(getattr(fixture, 'strobe_hz', 0.0)))
    hz_channel = strobe_drive_channel(fixture, strobe_hz) if strobe_hz > 0.0 else None
    if strobe_hz > 0.0:
        strobe = 0.0
    # Which byte opens a shutter, and which rest a strobe channel, is the
    # profile's to say. 255 and 0 are only what is sent when it says nothing:
    # plenty of pars name 0 on their strobe channel "closed".
    if fixture.has_channel('shutter'):
        shutter_range = profile_range_values(fixture, 'shutter')
        if shutter_range is not None:
            values['shutter'] = shutter_range.strobe_byte(strobe)
        else:
            values['shutter'] = _to_byte(strobe) if strobe > 0 else 255
    if fixture.has_channel('strobe'):
        strobe_range = profile_range_values(fixture, 'strobe')
        if strobe_range is not None:
            values['strobe'] = strobe_range.strobe_byte(strobe)
        else:
            # A dedicated strobe channel rates the flash; 0 is "no strobe", not "closed".
            values['strobe'] = _to_byte(strobe)
    if hz_channel is not None:
        values[hz_channel] = strobe_ranges(fixture, hz_channel).strobe_byte_for_hz(strobe_hz)

    at_home = set()
    for name in LEVEL_CHANNELS + PASSIVE_CHANNELS:
        if fixture.has_channel(name):
            level = _level(getattr(fixture, name, 0.0))
            if level > 0.0:
                values[name] = _to_byte(level)
            else:
                values[name] = home(name)
                at_home.add(name)

    # Repeated channel types (per-cell dimmers, multi-zone colour) carry the same
    # value as the channel that owns the canonical name; leaving them at 0 puts a
    # cell fixture at a fraction of its output or blacks it out entirely. A
    # repeat that is only parked follows its own profile home instead.
    for name in fixture.channels:
        if name in values:
            continue
        base = canonical_channel_name(name)
        if base != name and base in values:
            # A repeat with ranges of its own answers in its own bytes: two
            # strobe channels on one fixture need not share a layout.
            own_range = profile_range_values(fixture, name)
            if base == hz_channel:
                # The repeat strobes with the channel it repeats, in its own bytes.
                repeat = strobe_ranges(fixture, name)
                own_byte = repeat.strobe_byte_for_hz(strobe_hz)
                values[name] = own_byte if own_byte is not None else repeat.open_byte()
            elif own_range is not None and base in ('shutter', 'strobe'):
                values[name] = own_range.strobe_byte(strobe)
            elif own_range is not None and base == 'dimmer':
                values[name] = own_range.dimmer_byte(dimmer)
            elif base in ('gobo', 'prism') and getattr(fixture, 'gobo_table', None) is not None:
                # D12c: wheel 1's slot byte means nothing on a second wheel or a
                # prism rotation typed alike; mirrored, it could shake or spin
                # them. A fixture without a table mirrors as it always did.
                values[name] = home(name)
            else:
                values[name] = home(name) if base in at_home else values[base]

    return values


# Channels that are never light, whatever value they hold. A fixture's own
# strobe lives here too: the output stage cannot rate it from a byte.
NON_LIGHT_CHANNELS = frozenset(
    ('pan', 'pan_fine', 'tilt', 'tilt_fine', 'dimmer_fine', 'shutter', 'strobe')
    + LEVEL_CHANNELS + PASSIVE_CHANNELS
)


POSITION_CHANNELS = frozenset(('pan', 'pan_fine', 'tilt', 'tilt_fine'))


def is_strobe_fixture(fixture: Fixture) -> bool:
    """A dedicated strobe, as opposed to a par, mover or batten that can strobe.

    It goes by what the fixture is, not by the channels it has: a batten has a
    strobe channel and a spot has a shutter, and neither is a strobe.
    """
    return str(getattr(fixture, 'fixture_type', '') or '').strip().lower() == 'strobe'


def fixture_strobe_slots(fixture: Fixture) -> List[int]:
    """The 0-based slots the output stage holds at zero while strobes are disabled.

    Empty for anything that is not a strobe fixture. For one that is, every
    slot but position: the dimmer and colour, and also the rate, shutter and
    macro channels, where a constant value flashes the fixture with no help
    from a writer. Position is left alone so that switching strobes off does
    not swing a moving strobe to its end stop.
    """
    if not is_strobe_fixture(fixture):
        return []
    base = int(getattr(fixture, 'dmx_address', 0) or 0) - 1
    if not 0 <= base < 512:
        return []
    slots: List[int] = []
    for name, offset in fixture.channels.items():
        if canonical_channel_name(name) in POSITION_CHANNELS:
            continue
        try:
            slot = base + int(offset)
        except (TypeError, ValueError):
            continue
        if 0 <= slot < 512:
            slots.append(slot)
    return slots


def fixture_light_roles(fixture: Fixture) -> Dict[int, str]:
    """What each of a fixture's slots is to the output stage, by 0-based slot.

    Follows `_render_fixture`: the grand master belongs on the dimmer, or on
    the colour values of a fixture that has none, and a subtractive flag is
    light upside down. A channel type nothing here recognises is called
    intensity, so that blackout and the flash limit still cover it.
    """
    base = int(getattr(fixture, 'dmx_address', 0) or 0) - 1
    if not 0 <= base < 512:
        return {}

    names = [canonical_channel_name(name) for name in fixture.channels]
    has_dimmer = 'dimmer' in names
    subtractive = not any(name in RGB_CHANNELS for name in names)

    roles: Dict[int, str] = {}
    for (_, offset), name in zip(fixture.channels.items(), names):
        try:
            slot = base + int(offset)
        except (TypeError, ValueError):
            continue
        if not 0 <= slot < 512:
            continue
        if name in NON_LIGHT_CHANNELS:
            role = ROLE_FIXED
        elif name in COLOR_CHANNELS or (name in CMY_CHANNELS and not subtractive):
            role = ROLE_COLOUR if has_dimmer else ROLE_INTENSITY
        elif name in CMY_CHANNELS:
            role = ROLE_COLOUR_INVERTED if has_dimmer else ROLE_INTENSITY_INVERTED
        else:
            role = ROLE_INTENSITY
        roles[slot] = role
    return roles


def fixture_dimmer_curve(fixture: Fixture) -> Optional[Dict[str, object]]:
    """D9: the fixture's dimmer curve as the output stage needs it, or None.

    A fixture with a dimmer channel is curved on that channel (and on every
    repeat of it, "dimmer_2" on a multi-cell bar), byte by byte. One without
    a dimmer is dimmed through its colours (the virtual dimmer of
    `_render_fixture`), so the same curve is put on its additive colour slots
    together, on the brightest of them, keeping the hue. Subtractive flags
    and everything that is not light are never curved. None for a linear or
    raw curve, which leave every byte as it is.
    """
    curve = normalise_curve(getattr(fixture, 'dimmer_curve', None))
    if curve is None or curve in IDENTITY_CURVES:
        return None
    base = int(getattr(fixture, 'dmx_address', 0) or 0) - 1
    if not 0 <= base < 512:
        return None
    dimmers: List[int] = []
    colours: List[int] = []
    for name, offset in fixture.channels.items():
        try:
            slot = base + int(offset)
        except (TypeError, ValueError):
            continue
        if not 0 <= slot < 512:
            continue
        kind = canonical_channel_name(name)
        if kind == 'dimmer':
            dimmers.append(slot)
        elif kind in COLOR_CHANNELS:
            colours.append(slot)
    if dimmers:
        return {"curve": curve, "dimmers": dimmers, "virtual": []}
    if colours:
        return {"curve": curve, "dimmers": [], "virtual": colours}
    return None


class FixtureGroupManager:
    """
    Manages fixtures and groups for effect application.
    """

    def __init__(self):
        self.fixtures: Dict[str, Fixture] = {}
        self.groups: Dict[str, FixtureGroup] = {}

        # Create default groups
        self._create_default_groups()

    def _create_default_groups(self):
        """Create standard group types."""
        self.groups = {
            GroupType.ALL.value: FixtureGroup(
                name="All Fixtures",
                group_type=GroupType.ALL
            ),
            GroupType.ODD.value: FixtureGroup(
                name="Odd Fixtures",
                group_type=GroupType.ODD
            ),
            GroupType.EVEN.value: FixtureGroup(
                name="Even Fixtures",
                group_type=GroupType.EVEN
            ),
            GroupType.LEFT.value: FixtureGroup(
                name="Left Side",
                group_type=GroupType.LEFT
            ),
            GroupType.RIGHT.value: FixtureGroup(
                name="Right Side",
                group_type=GroupType.RIGHT
            ),
            GroupType.CENTER.value: FixtureGroup(
                name="Center",
                group_type=GroupType.CENTER
            ),
            GroupType.OUTER.value: FixtureGroup(
                name="Outer",
                group_type=GroupType.OUTER
            )
        }

    def add_fixture(self, fixture: Fixture):
        """Add a fixture and auto-assign to groups."""
        self.fixtures[fixture.id] = fixture
        self._update_group_assignments()

    def add_fixtures(self, fixtures: List[Fixture]):
        """Add multiple fixtures."""
        for fixture in fixtures:
            self.fixtures[fixture.id] = fixture
        self._update_group_assignments()

    @staticmethod
    def _auto_group_keys() -> List[str]:
        """Keys of the groups this manager rebuilds automatically.

        Everything else in self.groups is caller-owned (custom groups) and is
        left untouched by _update_group_assignments.
        """
        return [gt.value for gt in GroupType if gt is not GroupType.CUSTOM]

    def _update_group_assignments(self):
        """Auto-assign fixtures to groups based on position and index."""
        fixture_list = list(self.fixtures.values())
        fixture_list.sort(key=lambda f: (f.x, f.z))  # Sort left-to-right, front-to-back

        # Clear existing assignments.
        # Only the auto-managed GroupType groups are rebuilt here; custom groups
        # are owned by whoever created them and must survive fixture adds.
        for key in self._auto_group_keys():
            group = self.groups.get(key)
            if group is None:
                continue
            group.fixture_ids = []
            group.phase_offsets = []

        # Calculate center point
        if fixture_list:
            center_x = sum(f.x for f in fixture_list) / len(fixture_list)
        else:
            center_x = 0

        for i, fixture in enumerate(fixture_list):
            fixture_id = fixture.id

            # All fixtures
            self.groups[GroupType.ALL.value].fixture_ids.append(fixture_id)

            # Odd/Even (1-indexed for user-friendliness)
            if (i + 1) % 2 == 1:
                self.groups[GroupType.ODD.value].fixture_ids.append(fixture_id)
            else:
                self.groups[GroupType.EVEN.value].fixture_ids.append(fixture_id)

            # Left/Right/Center based on X position
            if fixture.x < center_x - 0.5:
                self.groups[GroupType.LEFT.value].fixture_ids.append(fixture_id)
            elif fixture.x > center_x + 0.5:
                self.groups[GroupType.RIGHT.value].fixture_ids.append(fixture_id)
            else:
                self.groups[GroupType.CENTER.value].fixture_ids.append(fixture_id)

            # Outer (first and last quarter)
            if i < len(fixture_list) * 0.25 or i >= len(fixture_list) * 0.75:
                self.groups[GroupType.OUTER.value].fixture_ids.append(fixture_id)

        # Update phase offsets for the auto-managed groups only. Custom groups
        # may carry caller-supplied chase offsets, which this must not clobber.
        for key in self._auto_group_keys():
            group = self.groups.get(key)
            if group is None:
                continue
            count = len(group.fixture_ids)
            if count > 0:
                group.phase_offsets = [i / count for i in range(count)]

    def create_custom_group(
        self,
        name: str,
        fixture_ids: List[str],
        phase_offsets: Optional[List[float]] = None
    ) -> FixtureGroup:
        """Create a custom fixture group."""
        group = FixtureGroup(
            name=name,
            group_type=GroupType.CUSTOM,
            fixture_ids=fixture_ids,
            phase_offsets=phase_offsets or []
        )
        self.groups[name] = group
        return group

    def get_group(self, group_name: str) -> Optional[FixtureGroup]:
        """Get a group by name."""
        return self.groups.get(group_name)

    def get_fixtures_in_group(self, group_name: str) -> List[Fixture]:
        """Get all fixtures in a group."""
        group = self.groups.get(group_name)
        if not group:
            return []
        return [
            self.fixtures[fid]
            for fid in group.fixture_ids
            if fid in self.fixtures
        ]

    def get_fixture(self, fixture_id: str) -> Optional[Fixture]:
        """Get a single fixture by ID."""
        return self.fixtures.get(fixture_id)

    def apply_to_group(
        self,
        group_name: str,
        func: Callable[[Fixture, int, float], None]
    ):
        """
        Apply a function to all fixtures in a group.

        Args:
            group_name: Name of the group
            func: Function(fixture, index, phase_offset) to apply
        """
        group = self.groups.get(group_name)
        if not group:
            return

        for i, fixture_id in enumerate(group.fixture_ids):
            fixture = self.fixtures.get(fixture_id)
            if fixture:
                phase = group.get_phase_offset(i)
                func(fixture, i, phase)

    def get_universes(self) -> List[int]:
        """Sorted universes holding at least one fixture that can actually be driven.

        A fixture patched past the end of a universe renders nothing, so counting it
        here would put a permanently blank universe on the wire at frame rate.
        """
        return sorted({
            fixture.universe
            for fixture in self.fixtures.values()
            if 0 <= fixture.dmx_address - 1 < 512
        })

    def light_patch(self) -> Dict[int, List[Dict[int, str]]]:
        """The rig as the output stage needs it: per universe, each fixture's slot roles."""
        patch: Dict[int, List[Dict[int, str]]] = {}
        for fixture in self.fixtures.values():
            roles = fixture_light_roles(fixture)
            if roles:
                patch.setdefault(int(getattr(fixture, 'universe', 0) or 0), []).append(roles)
        return patch

    def strobe_patch(self) -> Dict[int, List[int]]:
        """Per universe, the slots of the rig's dedicated strobe fixtures."""
        patch: Dict[int, List[int]] = {}
        for fixture in self.fixtures.values():
            slots = fixture_strobe_slots(fixture)
            if slots:
                patch.setdefault(int(getattr(fixture, 'universe', 0) or 0), []).extend(slots)
        return patch

    def shutter_guard_patch(self) -> Dict[int, Dict[int, ChannelRangeValues]]:
        """D8: per universe, every shutter and strobe slot with what reads its bytes."""
        patch: Dict[int, Dict[int, ChannelRangeValues]] = {}
        for fixture in self.fixtures.values():
            guards = fixture_shutter_guards(fixture)
            if guards:
                patch.setdefault(int(getattr(fixture, 'universe', 0) or 0), {}).update(guards)
        return patch

    def dimmer_curve_patch(self) -> Dict[int, List[Dict[str, object]]]:
        """D9: per universe, each fixture's dimmer curve, for the output stage."""
        patch: Dict[int, List[Dict[str, object]]] = {}
        for fixture in self.fixtures.values():
            curve = fixture_dimmer_curve(fixture)
            if curve:
                patch.setdefault(int(getattr(fixture, 'universe', 0) or 0), []).append(curve)
        return patch

    def get_dmx_frames(self, master: float = 1.0) -> Dict[int, List[int]]:
        """
        Generate a DMX frame for every universe that holds fixtures.

        Args:
            master: Grand master, 0-1, applied to intensity only

        Returns:
            Mapping of universe number to 512-element list of DMX values
        """
        return {
            universe: self.get_dmx_frame(universe, master=master)
            for universe in self.get_universes()
        }

    def get_dmx_frame(self, universe: int = 0, master: float = 1.0) -> List[int]:
        """
        Generate DMX frame from current fixture states.

        Args:
            universe: Universe to render
            master: Grand master, 0-1, applied to intensity only

        Returns:
            512-element list of DMX values
        """
        frame = [0] * 512

        for fixture in self.fixtures.values():
            if fixture.universe != universe:
                continue

            base = fixture.dmx_address - 1  # DMX is 1-indexed
            if base < 0 or base >= 512:
                continue

            channel_values = _render_fixture(fixture, master)

            for channel_name, offset in fixture.channels.items():
                if channel_name not in channel_values:
                    continue
                addr = base + offset
                if not 0 <= addr < 512:
                    continue

                value = channel_values[channel_name]
                limits = (fixture.channel_limits or {}).get(channel_name)
                if isinstance(limits, (tuple, list)) and len(limits) >= 2:
                    low, high = limits[0], limits[1]
                    # A floor may not defeat blackout: 0 out stays 0 on the wire.
                    if low is not None and value > 0:
                        value = max(int(low), value)
                    if high is not None:
                        value = min(int(high), value)

                frame[addr] = max(0, min(255, value))

        return frame


def create_demo_rig() -> FixtureGroupManager:
    """Create the demo rig with 18 fixtures matching the visualizer."""
    manager = FixtureGroupManager()

    # Channel mapping for mover (16 channels)
    mover_channels = {
        'pan': 0, 'pan_fine': 1, 'tilt': 2, 'tilt_fine': 3,
        'speed': 4, 'dimmer': 5, 'shutter': 6,
        'red': 7, 'green': 8, 'blue': 9, 'white': 10,
        'color_wheel': 11, 'gobo': 12, 'gobo_rotation': 13,
        'prism': 14, 'focus': 15
    }

    # Channel mapping for wash (14 channels)
    wash_channels = {
        'pan': 0, 'pan_fine': 1, 'tilt': 2, 'tilt_fine': 3,
        'speed': 4, 'dimmer': 5, 'shutter': 6,
        'red': 7, 'green': 8, 'blue': 9, 'white': 10,
        'zoom': 11, 'other': 12, 'other_2': 13
    }

    # Channel mapping for LED bar (12 channels)
    bar_channels = {
        'dimmer': 0, 'strobe': 1,
        'red': 2, 'green': 3, 'blue': 4, 'white': 5,
        'amber': 6, 'uv': 7, 'macro': 8, 'speed': 9,
        'other': 10, 'other_2': 11
    }

    fixtures = []

    # Moving Heads - Upstage truss (single straight line)
    for i, (addr, x) in enumerate([(1, -6), (17, -4), (33, -2), (49, 0)]):
        fixtures.append(Fixture(
            id=f"mover_l{i+1}",
            name=f"Mover L{i+1}",
            dmx_address=addr,
            channels=mover_channels.copy(),
            x=x, y=5.2, z=-1.0,
            fixture_type="mover"
        ))

    # Moving Heads - Upstage truss continuation
    for i, (addr, x) in enumerate([(65, 2), (81, 4), (97, 6), (113, 8)]):
        fixtures.append(Fixture(
            id=f"mover_r{i+1}",
            name=f"Mover R{i+1}",
            dmx_address=addr,
            channels=mover_channels.copy(),
            x=x, y=5.2, z=-1.0,
            fixture_type="mover"
        ))

    # Washes - Downstage truss (single straight line)
    for i, (addr, x) in enumerate([(129, -5), (143, -3), (157, -1)]):
        fixtures.append(Fixture(
            id=f"wash_l{i+1}",
            name=f"Wash L{i+1}",
            dmx_address=addr,
            channels=wash_channels.copy(),
            x=x, y=4.6, z=1.0,
            fixture_type="wash"
        ))

    # Washes - Downstage truss continuation
    for i, (addr, x) in enumerate([(171, 1), (185, 3), (199, 5)]):
        fixtures.append(Fixture(
            id=f"wash_r{i+1}",
            name=f"Wash R{i+1}",
            dmx_address=addr,
            channels=wash_channels.copy(),
            x=x, y=4.6, z=1.0,
            fixture_type="wash"
        ))

    # LED Bars - mounted on rear of downstage truss
    for i, (addr, x) in enumerate([(213, -3), (225, -1), (237, 1), (249, 3)]):
        fixtures.append(Fixture(
            id=f"bar_{i+1}",
            name=f"Bar {i+1}",
            dmx_address=addr,
            channels=bar_channels.copy(),
            x=x, y=4.9, z=1.0,
            fixture_type="bar"
        ))

    manager.add_fixtures(fixtures)

    # Create fixture-type groups
    movers = [f.id for f in fixtures if f.fixture_type == "mover"]
    washes = [f.id for f in fixtures if f.fixture_type == "wash"]
    bars = [f.id for f in fixtures if f.fixture_type == "bar"]

    manager.create_custom_group("movers", movers)
    manager.create_custom_group("washes", washes)
    manager.create_custom_group("bars", bars)
    manager.create_custom_group("movers_washes", movers + washes)

    return manager
