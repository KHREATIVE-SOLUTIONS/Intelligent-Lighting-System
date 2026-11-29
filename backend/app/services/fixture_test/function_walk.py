"""
Fixture Function Walk
=====================

Flash and the setup checks answer "is this the light at that address?". The
function walk answers the next question: "does the DMX mode we patched match
the mode the unit is set to?". A fixture patched in its 16-channel mode while
the unit sits in 12-channel mode lights, but its red is somebody's tilt.

For one fixture, or each fixture of a group in turn, the walk steps through
every function its patched mode has: intensity up and down, each colour (or
each colour wheel slot), shutter, strobe, a pan sweep, a tilt sweep, each gobo,
zoom and focus. Each step holds one clear look on that fixture until the
operator says Pass, Fail or Skip. A function the mode does not have is not a
step at all.

Output
------
Every value is written into the universe buffers like any other writer, so it
goes through the output stage on its way to the wire: the grand master, the
blackout latch and the flash limiter still apply. The flash limiter cannot see
a fixture's own strobe (a constant byte on a strobe channel), so the strobe
step holds that byte only when the profile rates its slowest flash at or under
the flash limit; otherwise it pulses the intensity in software, slowly, which
the limiter can see. With strobes switched off, or a flash limit of zero, the
strobe step is left out.

Movement and zoom steps are a pure function of the time since the step began
(``Step.values_at``), slow enough to watch: a pan sweep crosses about a tenth
of the travel either side of centre over ten seconds.

The rest of the room is either dark (the show parked, as the setup checks do)
or left at whatever the show is sending, with only the walked fixture taken
over. The operator chooses.

Release
-------
The walk lets go of the fixture, and the show gets it back, when the operator
stops, when the walk finishes, when the browser's socket closes, when
``/test/stop`` cancels it, and after ``IDLE_TIMEOUT_S`` with no answer. That
last one is deliberately on operator actions only: a browser that sends a
heartbeat from an abandoned tab is not someone looking at the light.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from app.services.dmx.channel_ranges import resolve_channel_ranges
from app.services.fixture_test.setup_check import (
    HOME_VALUE_TYPES,
    PAN_TILT_CENTRE,
    ShowSuspension,
    channel_type,
    patch_signature,
)

logger = logging.getLogger(__name__)

# Seconds between writes. Fast enough that a sweep reads as smooth.
TICK_S = 0.05
# No answer for this long and the walk lets go (dead-man).
IDLE_TIMEOUT_S = 120.0

# Gentle movement: amplitude in coarse DMX steps either side of centre, and the
# seconds one full sweep there and back takes.
PAN_SWEEP_AMPLITUDE = 32
TILT_SWEEP_AMPLITUDE = 24
SWEEP_PERIOD_S = 10.0
# Zoom and focus travel their whole range, slowly.
BEAM_SWEEP_PERIOD_S = 8.0

# The low-intensity step, as a fraction of the walk's level.
LOW_FRACTION = 0.25

# The strobe step never flashes faster than this, whatever the venue allows.
STROBE_MAX_HZ = 2.0
# The software pulse (when the profile does not rate its own strobe).
PULSE_MAX_HZ = 1.0
# The shutter step closes and opens once per this many seconds.
SHUTTER_PERIOD_S = 4.0

# A wheel with more named slots than this walks the first ones only.
MAX_WHEEL_SLOTS = 8
# A wheel whose profile names no slots steps through these positions, which on
# most wheels fall on whole slots in the lower half of the range.
UNNAMED_WHEEL_POSITIONS = (0, 16, 32, 48, 64, 80)
UNNAMED_WHEEL_DWELL_S = 2.5

OTHERS_DARK = "dark"
OTHERS_CURRENT = "current"
OTHERS_CHOICES = (OTHERS_DARK, OTHERS_CURRENT)

RESULT_PASS = "pass"
RESULT_FAIL = "fail"
RESULT_SKIP = "skip"
RESULTS = (RESULT_PASS, RESULT_FAIL, RESULT_SKIP)
NOTE_MAX = 500

STATUS_RUNNING = "running"
STATUS_COMPLETE = "complete"
STATUS_RELEASED = "released"

# Function groups a step belongs to.
F_INTENSITY = "intensity"
F_COLOUR = "colour"
F_COLOUR_WHEEL = "colour_wheel"
F_SHUTTER = "shutter"
F_STROBE = "strobe"
F_PAN = "pan"
F_TILT = "tilt"
F_GOBO = "gobo"
F_ZOOM = "zoom"
F_FOCUS = "focus"

# Emitters, in the order a person expects them, and what the beam looks like.
_EMITTERS = (
    ("red", "Red", "The beam turns red."),
    ("green", "Green", "The beam turns green."),
    ("blue", "Blue", "The beam turns blue."),
    ("white", "White", "The beam turns white (only the white emitters are lit)."),
    ("amber", "Amber", "The beam turns amber, a deep orange-yellow."),
    ("lime", "Lime", "The beam turns lime, a yellow-green."),
    ("uv", "UV", "The fixture glows violet. UV can look dim; it should not look white or blue."),
)
_SUBTRACTIVE = {"cyan": "red", "magenta": "green", "yellow": "blue"}
_WHEEL_SKIP_WORDS = (
    "rotat", "scroll", "spin", "rainbow", "random", "shake", "speed", "split",
    "half", "stop", "cw", "fast", "slow", "auto",
)
_HZ_SPAN = re.compile(r"(\d+(?:\.\d+)?)\s*hz\s*-+>?\s*(\d+(?:\.\d+)?)\s*hz", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Small readers
# ---------------------------------------------------------------------------


def _attr(channel: Any, name: str, default: Any = None) -> Any:
    if isinstance(channel, dict):
        return channel.get(name, default)
    return getattr(channel, name, default)


def _offset(channel: Any) -> int:
    return int(_attr(channel, "channel_number", 1) or 1) - 1


def _coarse(channels: Sequence[Any], ctype: str) -> Optional[Any]:
    for channel in channels:
        if channel_type(channel) == ctype and not _attr(channel, "is_fine", False):
            return channel
    return None


def _byte(value: float) -> int:
    return max(0, min(255, int(round(value))))


def _range_entries(channel: Any) -> List[Tuple[str, int, int]]:
    out = []
    for entry in _attr(channel, "value_ranges") or []:
        if not isinstance(entry, dict):
            continue
        try:
            low, high = int(entry.get("min_value", 0)), int(entry.get("max_value", 255))
        except (TypeError, ValueError):
            continue
        if 0 <= low <= high <= 255:
            out.append((str(entry.get("name") or "").strip(), low, high))
    return out


def wheel_slots(channel: Any) -> List[Tuple[str, int]]:
    """(name, byte) for each fixed slot the profile names on a wheel channel.

    Rotation, scroll, shake and split-colour ranges are not slots: what they
    look like depends on time, and a person cannot say pass or fail to them.
    """
    slots = []
    for name, low, high in _range_entries(channel):
        lowered = name.lower()
        if not name or any(word in lowered for word in _WHEEL_SKIP_WORDS):
            continue
        slots.append((name, (low + high) // 2))
    return slots


def strobe_rating(channel: Any) -> Optional[Tuple[int, float]]:
    """(byte, flashes a second) of the slowest steady strobe this channel names.

    Only a profile that says how fast in Hz ("Strobe 1Hz-20Hz") is rated. A
    range named "slow to fast" does not say how slow its slow end is.
    """
    ranges = resolve_channel_ranges(channel_type(channel), _attr(channel, "value_ranges"))
    if ranges is None or ranges.strobe is None:
        return None
    for name, _, _ in _range_entries(channel):
        if "strob" not in name.lower():
            continue
        match = _HZ_SPAN.search(name)
        if match:
            slowest_hz = min(float(match.group(1)), float(match.group(2)))
            if slowest_hz > 0:
                return ranges.strobe[0], slowest_hz
    return None


def _rest_value(channel: Any) -> int:
    """The value that leaves this channel doing nothing on its own."""
    ctype = channel_type(channel)
    if ctype in ("shutter", "strobe"):
        ranges = resolve_channel_ranges(ctype, _attr(channel, "value_ranges"))
        if ranges is not None:
            return ranges.open_byte()
        return 255 if ctype == "shutter" else 0
    if ctype in HOME_VALUE_TYPES:
        return _byte(_attr(channel, "default_value", 0) or 0)
    return 0


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------


@dataclass
class Motion:
    """One channel moving over time inside a step."""

    offset: int
    kind: str                 # "sine", "triangle", "pulse", "cycle"
    low: int = 0
    high: int = 255
    period: float = 1.0
    values: Tuple[int, ...] = ()

    def at(self, t: float) -> int:
        t = max(0.0, float(t))
        if self.kind == "sine":
            # Starts at centre and swings either side: no jump on entry.
            centre = (self.low + self.high) / 2.0
            half = (self.high - self.low) / 2.0
            return _byte(centre + half * math.sin(2.0 * math.pi * t / self.period))
        if self.kind == "triangle":
            phase = (t / self.period) % 1.0
            fraction = phase * 2.0 if phase < 0.5 else 2.0 - phase * 2.0
            return _byte(self.low + (self.high - self.low) * fraction)
        if self.kind == "pulse":
            # On for the first half of each period, off for the second.
            return self.high if (t / self.period) % 1.0 < 0.5 else self.low
        if self.kind == "cycle":
            index = int(t // self.period) % max(1, len(self.values))
            return self.values[index] if self.values else self.low
        return self.low


@dataclass
class Step:
    key: str
    function: str
    title: str
    expect: str
    values: Dict[int, int]
    motions: List[Motion] = field(default_factory=list)

    @property
    def moving(self) -> bool:
        return bool(self.motions)

    def values_at(self, t: float) -> Dict[int, int]:
        """Every channel of the fixture, ``t`` seconds into this step."""
        out = dict(self.values)
        for motion in self.motions:
            out[motion.offset] = motion.at(t)
        return out

    def describe(self) -> Dict[str, Any]:
        return {"key": self.key, "function": self.function, "title": self.title,
                "expect": self.expect, "moving": self.moving}


def build_steps(
    channels: Sequence[Any],
    ch_map: Dict[str, int],
    channel_count: int,
    level: int,
    *,
    flash_limit_hz: float = 3.0,
    strobe_allowed: bool = True,
) -> Tuple[List[Step], List[Dict[str, str]]]:
    """The steps this fixture's patched mode has, and the functions left out with why.

    ``level`` is the brightest the walk may light it (the venue intensity
    cap). Every step gives every channel of the fixture, so going from one
    step to the next is one write with no dark frame between.
    """
    left_out: List[Dict[str, str]] = []
    if not channels:
        return [], [{"function": F_INTENSITY,
                     "reason": "This light has no DMX mode set, so its channels are unknown."}]

    count = max(1, int(channel_count or 0), max(_offset(c) for c in channels) + 1)
    rest = {offset: 0 for offset in range(count)}
    for channel in channels:
        if not _attr(channel, "is_fine", False):
            rest[_offset(channel)] = _rest_value(channel)
    for axis in ("pan", "tilt"):
        if axis in ch_map:
            rest[ch_map[axis]] = PAN_TILT_CENTRE

    emitters = [name for name, _, _ in _EMITTERS if name in ch_map]
    cmy = all(flag in ch_map for flag in _SUBTRACTIVE)
    has_dimmer = "dimmer" in ch_map

    def lit(amount: int) -> Dict[int, int]:
        """The rest position with the light on at ``amount``, white where it can be."""
        values = dict(rest)
        if has_dimmer:
            values[ch_map["dimmer"]] = amount
        colour_level = level if has_dimmer else amount
        for name in ("red", "green", "blue", "white"):
            if name in ch_map:
                values[ch_map[name]] = colour_level
        if not has_dimmer and not any(n in ch_map for n in ("red", "green", "blue", "white")):
            # Amber, lime or UV only: those are its light.
            for name in emitters:
                values[ch_map[name]] = colour_level
        return values

    can_light = has_dimmer or bool(emitters)
    if not can_light:
        reason = ("This light's mode has no dimmer or colour channel, so the walk cannot "
                  "turn it on.")
        return [], [{"function": F_INTENSITY, "reason": reason}]

    full = lit(level)
    steps: List[Step] = [
        Step("intensity_full", F_INTENSITY, "Intensity: full",
             "The light comes on bright and stays steady.", full),
        Step("intensity_low", F_INTENSITY, "Intensity: low",
             "The light dims to about a quarter. It stays on and does not flicker.",
             lit(_byte(level * LOW_FRACTION))),
    ]

    # Colours: each emitter alone, or red, green and blue made with CMY flags.
    if emitters:
        for name, title, expect in _EMITTERS:
            if name not in ch_map:
                continue
            values = dict(full)
            for other in emitters:
                values[ch_map[other]] = level if other == name else 0
            if has_dimmer:
                values[ch_map["dimmer"]] = level
            steps.append(Step(f"colour_{name}", F_COLOUR, f"Colour: {title}", expect, values))
    elif cmy:
        for name, title, expect in _EMITTERS[:3]:
            values = dict(full)
            for flag, removes in _SUBTRACTIVE.items():
                values[ch_map[flag]] = 0 if removes == name else 255
            steps.append(Step(f"colour_{name}", F_COLOUR, f"Colour: {title}", expect, values))

    wheel = _coarse(channels, "color_wheel")
    if wheel is not None:
        offset = _offset(wheel)
        slots = wheel_slots(wheel)
        if slots:
            if len(slots) > MAX_WHEEL_SLOTS:
                left_out.append({"function": F_COLOUR_WHEEL, "reason": (
                    f"The colour wheel has {len(slots)} slots; the walk shows the first "
                    f"{MAX_WHEEL_SLOTS}.")})
            for index, (name, value) in enumerate(slots[:MAX_WHEEL_SLOTS]):
                values = dict(full)
                values[offset] = value
                lowered = name.lower()
                expect = ("The beam is plain white, with no colour in it."
                          if lowered in ("open", "white", "open/white", "no colour", "no color")
                          else f"The beam turns {name}.")
                steps.append(Step(f"colour_wheel_{index + 1}", F_COLOUR_WHEEL,
                                  f"Colour wheel: {name}", expect, values))
        else:
            steps.append(Step("colour_wheel", F_COLOUR_WHEEL, "Colour wheel",
                              "The beam changes colour every few seconds. This profile does not "
                              "name its wheel's colours, so judge only that it changes.",
                              dict(full),
                              [Motion(offset, "cycle", period=UNNAMED_WHEEL_DWELL_S,
                                      values=UNNAMED_WHEEL_POSITIONS)]))

    shutter = _coarse(channels, "shutter")
    if shutter is not None:
        ranges = resolve_channel_ranges("shutter", _attr(shutter, "value_ranges"))
        if ranges is not None and ranges.closed is not None and flash_limit_hz > 0:
            steps.append(Step("shutter", F_SHUTTER, "Shutter",
                              "The shutter closes and opens slowly, every two seconds. "
                              "Open, the beam is steady.", dict(full),
                              [Motion(_offset(shutter), "pulse", low=ranges.closed,
                                      high=ranges.open_byte(), period=SHUTTER_PERIOD_S)]))
        else:
            steps.append(Step("shutter", F_SHUTTER, "Shutter open",
                              "The beam is on and steady, with no flicker or strobing.", dict(full)))

    strobe_channel = _coarse(channels, "strobe")
    strobe_source = strobe_channel
    if strobe_source is None and shutter is not None:
        ranges = resolve_channel_ranges("shutter", _attr(shutter, "value_ranges"))
        if ranges is not None and ranges.strobe is not None:
            strobe_source = shutter
    if strobe_source is not None:
        limit = min(float(flash_limit_hz), STROBE_MAX_HZ)
        if not strobe_allowed:
            left_out.append({"function": F_STROBE, "reason": (
                "Strobes are switched off for this venue, so the strobe step was left out.")})
        elif limit <= 0:
            left_out.append({"function": F_STROBE, "reason": (
                "The flash limit is zero, so the strobe step was left out.")})
        else:
            rating = strobe_rating(strobe_source)
            if rating is not None and rating[1] <= limit:
                byte, hz = rating
                values = dict(full)
                values[_offset(strobe_source)] = byte
                steps.append(Step("strobe", F_STROBE, "Strobe",
                                  f"The fixture's own strobe flashes slowly, about {hz:g} "
                                  "times a second.", values))
            else:
                rate = min(PULSE_MAX_HZ, limit)
                pulse_slots = ([ch_map["dimmer"]] if has_dimmer
                               else [ch_map[n] for n in emitters])
                motions = [Motion(slot, "pulse", low=0, high=full[slot], period=1.0 / rate)
                           for slot in pulse_slots]
                steps.append(Step("strobe", F_STROBE, "Strobe (slow pulse)",
                                  f"The light flashes on and off slowly, about {rate:g} time"
                                  f"{'' if rate == 1 else 's'} a second. The profile does not "
                                  "say how slow its own strobe goes, so the walk pulses the "
                                  "intensity instead; this checks the light, not the strobe "
                                  "channel.", dict(full), motions))

    for axis, amplitude, title, expect in (
        ("pan", PAN_SWEEP_AMPLITUDE, "Pan sweep",
         "The head turns slowly left and right of centre, and back."),
        ("tilt", TILT_SWEEP_AMPLITUDE, "Tilt sweep",
         "The beam moves slowly up and down either side of centre, and back."),
    ):
        if axis in ch_map:
            steps.append(Step(f"{axis}_sweep", axis, title, expect, dict(full),
                              [Motion(ch_map[axis], "sine", low=PAN_TILT_CENTRE - amplitude,
                                      high=PAN_TILT_CENTRE + amplitude, period=SWEEP_PERIOD_S)]))

    for gobo_type, prefix in (("gobo", "Gobo"), ("gobo2", "Gobo 2")):
        gobo = _coarse(channels, gobo_type)
        if gobo is None:
            continue
        offset = _offset(gobo)
        slots = [(n, v) for n, v in wheel_slots(gobo) if n.lower() not in ("open", "no gobo")]
        if slots:
            if len(slots) > MAX_WHEEL_SLOTS:
                left_out.append({"function": F_GOBO, "reason": (
                    f"{prefix} wheel has {len(slots)} gobos; the walk shows the first "
                    f"{MAX_WHEEL_SLOTS}.")})
            for index, (name, value) in enumerate(slots[:MAX_WHEEL_SLOTS]):
                values = dict(full)
                values[offset] = value
                steps.append(Step(f"{gobo_type}_{index + 1}", F_GOBO, f"{prefix}: {name}",
                                  f"A pattern appears in the beam ({name}). Each gobo step "
                                  "should show a different one.", values))
        else:
            steps.append(Step(gobo_type, F_GOBO, f"{prefix} wheel",
                              "A pattern appears in the beam and changes every few seconds.",
                              dict(full),
                              [Motion(offset, "cycle", period=UNNAMED_WHEEL_DWELL_S,
                                      values=UNNAMED_WHEEL_POSITIONS[1:])]))

    for ctype, function, title, expect in (
        ("zoom", F_ZOOM, "Zoom", "The beam slowly gets wider, then narrower, and back."),
        ("focus", F_FOCUS, "Focus", "The edge of the beam (or the gobo) slowly goes sharp and soft."),
    ):
        channel = _coarse(channels, ctype)
        if channel is not None:
            steps.append(Step(ctype, function, title, expect, dict(full),
                              [Motion(_offset(channel), "triangle", low=0, high=255,
                                      period=BEAM_SWEEP_PERIOD_S)]))

    return steps, left_out


# ---------------------------------------------------------------------------
# Saved results
# ---------------------------------------------------------------------------


def fixture_record(walk_id: str, label: str, signature: str,
                   answers: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """What is kept on the rig for one fixture's last walk."""
    failed = [a["title"] for a in answers.values() if a.get("result") == RESULT_FAIL]
    return {
        "walk_id": walk_id,
        "walked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "label": label,
        "signature": signature,
        "results": {key: dict(value) for key, value in answers.items()},
        "failed": failed,
    }


def current_failures(record: Any, signature: str) -> List[str]:
    """The function titles this record says failed, if it is about the patch as it is now."""
    if not isinstance(record, dict) or record.get("signature") != signature:
        return []
    results = record.get("results")
    if not isinstance(results, dict):
        return []
    return [str(v.get("title") or k) for k, v in results.items()
            if isinstance(v, dict) and v.get("result") == RESULT_FAIL]


# ---------------------------------------------------------------------------
# Taking a fixture over while the show carries on
# ---------------------------------------------------------------------------


class ShowOverlay:
    """The show stays on the wire; only the walked fixture's slots are replaced.

    The engine repaints whole universes, so its callback is wrapped: each
    frame it hands over has the walked fixture's slots written in before it
    reaches the buffer. On release the exact callback it had is put back, and
    the slots the fixture had before the walk are restored (the engine
    repaints them anyway when it is running).
    """

    def __init__(self):
        self.engine: Any = None
        self.dmx: Any = None
        self.previous_callback: Optional[Callable] = None
        self.active = False
        self.target: Optional[Tuple[int, int, Dict[int, int]]] = None
        # (universe, address, count) -> the slot values before, or None if
        # the universe was created for the walk.
        self.parked: Dict[Tuple[int, int, int], Optional[List[int]]] = {}

    def _wrapped(self, universe: int, data: List[int]) -> Any:
        target = self.target
        if target is not None and universe == target[0]:
            data = list(data)
            base = target[1] - 1
            for offset, value in target[2].items():
                if 0 <= base + offset < len(data):
                    data[base + offset] = value
        if self.previous_callback is not None:
            return self.previous_callback(universe, data)
        return None

    def take(self, app_state: Any, universe: int, address: int, count: int) -> None:
        if not self.active:
            self.active = True
            self.dmx = getattr(app_state, "dmx_controller", None)
            engine = getattr(app_state, "effects_engine", None)
            if engine is not None and hasattr(engine, "set_dmx_callback"):
                previous = getattr(engine, "_dmx_callback", None)
                if previous is not None:
                    self.engine = engine
                    self.previous_callback = previous
                    engine.set_dmx_callback(self._wrapped)
        key = (universe, address, count)
        if key in self.parked or self.dmx is None:
            return
        existing = getattr(self.dmx, "universes", {}).get(universe)
        self.parked[key] = (list(existing.data[address - 1:address - 1 + count])
                            if existing is not None else None)

    def give_back(self, universe: int, address: int, count: int) -> None:
        """One fixture's slots back as they were."""
        key = (universe, address, count)
        if key not in self.parked:
            return
        before = self.parked.pop(key)
        dmx = self.dmx
        if dmx is None:
            return
        existing = getattr(dmx, "universes", {}).get(universe)
        if before is None:
            if existing is not None:
                for i in range(count):
                    if 0 <= address - 1 + i < len(existing.data):
                        existing.data[address - 1 + i] = 0
            if not any(u == universe for (u, _, _) in self.parked):
                release = getattr(dmx, "release_universe", None)
                if callable(release) and self.engine is None:
                    release(universe)
            return
        if existing is not None:
            existing.data[address - 1:address - 1 + len(before)] = before

    def resume(self) -> None:
        if not self.active:
            return
        self.target = None
        for key in list(self.parked):
            self.give_back(*key)
        if self.engine is not None:
            self.engine.set_dmx_callback(self.previous_callback)
        self.active = False
        self.engine = None
        self.previous_callback = None
        self.dmx = None
        self.parked = {}


# ---------------------------------------------------------------------------
# The walk
# ---------------------------------------------------------------------------


@dataclass
class WalkFixture:
    fixture_id: int
    label: str
    universe: int
    dmx_address: int
    channel_count: int
    signature: str
    steps: List[Step]
    left_out: List[Dict[str, str]] = field(default_factory=list)

    def describe(self) -> Dict[str, Any]:
        return {"fixture_id": self.fixture_id, "label": self.label, "universe": self.universe,
                "dmx_address": self.dmx_address, "channel_count": self.channel_count}


@dataclass
class Walk:
    walk_id: str
    rig_id: int
    others: str
    fixtures: List[WalkFixture]
    fixture_index: int = 0
    step_index: int = 0
    step_started: float = field(default_factory=time.monotonic)
    last_action: float = field(default_factory=time.monotonic)
    # fixture id -> step key -> {function, title, result, note}
    answers: Dict[int, Dict[str, Dict[str, Any]]] = field(default_factory=dict)
    status: str = STATUS_RUNNING
    released_reason: Optional[str] = None
    task: Optional[asyncio.Task] = None
    suspension: ShowSuspension = field(default_factory=ShowSuspension)
    overlay: ShowOverlay = field(default_factory=ShowOverlay)
    output_held: bool = False
    holding: Optional[WalkFixture] = None

    @property
    def fixture(self) -> Optional[WalkFixture]:
        if 0 <= self.fixture_index < len(self.fixtures):
            return self.fixtures[self.fixture_index]
        return None

    @property
    def step(self) -> Optional[Step]:
        fixture = self.fixture
        if fixture is None or not 0 <= self.step_index < len(fixture.steps):
            return None
        return fixture.steps[self.step_index]

    def values_now(self, now: Optional[float] = None) -> Dict[int, int]:
        step = self.step
        if step is None:
            return {}
        now = time.monotonic() if now is None else now
        return step.values_at(now - self.step_started)

    @property
    def total_steps(self) -> int:
        return sum(len(f.steps) for f in self.fixtures)

    @property
    def position(self) -> int:
        return sum(len(f.steps) for f in self.fixtures[:self.fixture_index]) + self.step_index


class WalkRunner:
    """At most one function walk, process-wide.

    One, because a walk owns the fixture's slots (and, in dark mode, the show)
    and two would fight over them. ``service`` is the FixtureTestService: the
    walk's task is registered in its ``active_tests`` so the old fixture-test
    stop route releases it too.
    """

    def __init__(self):
        self.current: Optional[Walk] = None
        self._lock: Optional[asyncio.Lock] = None

    def _guard(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    def get(self, rig_id: Optional[int] = None) -> Optional[Walk]:
        walk = self.current
        if walk is None or (rig_id is not None and walk.rig_id != rig_id):
            return None
        return walk

    def holding(self) -> bool:
        walk = self.current
        return walk is not None and walk.output_held

    # -- starting and stopping -------------------------------------------

    async def start(self, service: Any, app_state: Any, *, rig_id: int,
                    fixtures: List[WalkFixture], others: str) -> Walk:
        if others not in OTHERS_CHOICES:
            raise ValueError(f"others must be one of {OTHERS_CHOICES}")
        fixtures = [f for f in fixtures if f.steps]
        if not fixtures:
            raise ValueError("None of these lights has a function the walk can show.")
        await self.stop(service)
        async with self._guard():
            walk = Walk(walk_id=uuid.uuid4().hex, rig_id=rig_id, others=others, fixtures=fixtures)
            self.current = walk
            try:
                await self._take(service, app_state, walk, walk.fixtures[0])
                walk.output_held = True
                await self._write(service, walk)
            except Exception:
                await self._release_output(service, walk, "error")
                self.current = None
                raise
            walk.task = asyncio.create_task(self._run(service, walk))
            service.active_tests[walk.fixtures[0].fixture_id] = walk.task
            return walk

    async def stop(self, service: Any, walk_id: Optional[str] = None,
                   reason: str = "stopped") -> Optional[Walk]:
        """Fixture back to the show. Safe to call when nothing is walking."""
        async with self._guard():
            walk = self.current
            if walk is None or (walk_id is not None and walk.walk_id != walk_id):
                return None
            if walk.status == STATUS_RUNNING:
                # Before the cancel: the task's own cleanup would call it "cancelled".
                walk.status, walk.released_reason = STATUS_RELEASED, reason
            await self._cancel_task(walk)
            await self._release_output(service, walk, reason)
            self.current = None
            return walk

    async def _cancel_task(self, walk: Walk) -> None:
        task = walk.task
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:  # pragma: no cover - must not block the release
                logger.exception("Function walk ended badly")

    # -- the operator's answers ------------------------------------------

    async def mark(self, service: Any, app_state: Any, walk: Walk, result: str,
                   note: Optional[str] = None) -> Tuple[WalkFixture, Dict[str, Dict[str, Any]]]:
        """Record this step's answer and move on. Returns the fixture answered for."""
        if result not in RESULTS:
            raise ValueError(f"result must be one of {RESULTS}")
        async with self._guard():
            self._require_running(walk)
            fixture, step = walk.fixture, walk.step
            assert fixture is not None and step is not None
            entry: Dict[str, Any] = {"function": step.function, "title": step.title,
                                     "result": result}
            text = (note or "").strip()[:NOTE_MAX]
            if text:
                entry["note"] = text
            walk.answers.setdefault(fixture.fixture_id, {})[step.key] = entry
            await self._move(service, app_state, walk, +1)
            return fixture, dict(walk.answers[fixture.fixture_id])

    async def move(self, service: Any, app_state: Any, walk: Walk, delta: int) -> None:
        async with self._guard():
            if walk.status == STATUS_COMPLETE and delta < 0:
                # Back from the summary: take the light again at the last step.
                walk.status = STATUS_RUNNING
                walk.fixture_index = len(walk.fixtures) - 1
                walk.step_index = len(walk.fixtures[-1].steps)
                await self._take(service, app_state, walk, walk.fixtures[-1])
                walk.output_held = True
                walk.task = asyncio.create_task(self._run(service, walk))
                service.active_tests[walk.fixtures[-1].fixture_id] = walk.task
            self._require_running(walk)
            await self._move(service, app_state, walk, delta)

    def _require_running(self, walk: Walk) -> None:
        if self.current is not walk or walk.status != STATUS_RUNNING or not walk.output_held:
            raise LookupError(self._why_not_running(walk))

    @staticmethod
    def _why_not_running(walk: Walk) -> str:
        if walk.status == STATUS_COMPLETE:
            return "The walk is finished. Start it again to walk the light again."
        if walk.released_reason == "idle":
            return ("The walk let go of the light after two minutes with no answer. "
                    "Start it again to carry on.")
        return "The walk has stopped. Start it again to carry on."

    async def _move(self, service: Any, app_state: Any, walk: Walk, delta: int) -> None:
        walk.last_action = time.monotonic()
        fi, si = walk.fixture_index, walk.step_index + delta
        while True:
            if si < 0:
                if fi == 0:
                    si = 0
                    break
                fi -= 1
                si = len(walk.fixtures[fi].steps) - 1
                continue
            if si >= len(walk.fixtures[fi].steps):
                if fi == len(walk.fixtures) - 1:
                    walk.fixture_index, walk.step_index = fi, len(walk.fixtures[fi].steps)
                    await self._complete(service, walk)
                    return
                fi += 1
                si = 0
                continue
            break
        if fi != walk.fixture_index:
            await self._take(service, app_state, walk, walk.fixtures[fi])
        walk.fixture_index, walk.step_index = fi, si
        walk.step_started = time.monotonic()
        await self._write(service, walk)

    async def _complete(self, service: Any, walk: Walk) -> None:
        walk.status = STATUS_COMPLETE
        await self._cancel_task(walk)
        await self._release_output(service, walk, None)
        walk.status = STATUS_COMPLETE

    # -- output ----------------------------------------------------------

    async def _take(self, service: Any, app_state: Any, walk: Walk, fixture: WalkFixture) -> None:
        """Make ``fixture`` the one being walked, letting go of the one before."""
        previous = walk.holding
        if previous is not None and previous is not fixture:
            await self._give_back(service, walk, previous)
            if walk.task is not None and service.active_tests.get(previous.fixture_id) is walk.task:
                service.active_tests.pop(previous.fixture_id, None)
        # Any other test on this fixture would write over the walk.
        if walk.task is None or service.active_tests.get(fixture.fixture_id) is not walk.task:
            await service.stop_test(fixture.fixture_id)
        if walk.others == OTHERS_DARK:
            walk.suspension.suspend(app_state, [fixture.universe])
        else:
            walk.overlay.take(app_state, fixture.universe, fixture.dmx_address,
                              fixture.channel_count)
        walk.holding = fixture
        if walk.task is not None:
            service.active_tests[fixture.fixture_id] = walk.task

    async def _give_back(self, service: Any, walk: Walk, fixture: WalkFixture) -> None:
        if walk.others == OTHERS_DARK:
            await service._zero_fixture(fixture.universe, fixture.dmx_address, fixture.channel_count)
        else:
            if walk.overlay.target is not None and walk.overlay.target[:2] == (
                    fixture.universe, fixture.dmx_address):
                walk.overlay.target = None
            walk.overlay.give_back(fixture.universe, fixture.dmx_address, fixture.channel_count)

    async def _write(self, service: Any, walk: Walk, now: Optional[float] = None) -> None:
        fixture = walk.holding
        if fixture is None or not walk.output_held:
            return
        values = walk.values_now(now)
        if not values:
            return
        if walk.others == OTHERS_CURRENT:
            walk.overlay.target = (fixture.universe, fixture.dmx_address, values)
        await service._set_fixture_channels(fixture.universe, fixture.dmx_address, values)

    async def _release_output(self, service: Any, walk: Walk, reason: Optional[str]) -> None:
        """Idempotent. Fixture back to the show, show back on the wire."""
        if reason is not None and walk.status == STATUS_RUNNING:
            walk.status = STATUS_RELEASED
            walk.released_reason = reason
        if not walk.output_held and walk.holding is None:
            return
        walk.output_held = False
        fixture = walk.holding
        walk.holding = None
        try:
            if fixture is not None:
                await self._give_back(service, walk, fixture)
        finally:
            walk.suspension.resume()
            walk.overlay.resume()
            for f in walk.fixtures:
                if walk.task is not None and service.active_tests.get(f.fixture_id) is walk.task:
                    service.active_tests.pop(f.fixture_id, None)

    async def _run(self, service: Any, walk: Walk) -> None:
        reason = "error"
        try:
            while True:
                await asyncio.sleep(TICK_S)
                now = time.monotonic()
                if now - walk.last_action > IDLE_TIMEOUT_S:
                    logger.info("Function walk on rig %s let go after %ss with no answer",
                                walk.rig_id, IDLE_TIMEOUT_S)
                    reason = "idle"
                    return
                await self._write(service, walk, now)
        except asyncio.CancelledError:
            reason = "cancelled"
            raise
        except Exception:
            logger.exception("Function walk failed - giving the fixture back to the show")
        finally:
            # Here, not only in stop(): /test/stop just cancels the task, and
            # a fixture left taken over is the one thing a walk may not leave.
            await self._release_output(service, walk, reason)

    # -- what the panel shows --------------------------------------------

    def state(self, walk: Optional[Walk]) -> Optional[Dict[str, Any]]:
        if walk is None:
            return None
        fixture, step = walk.fixture, walk.step
        results = []
        for f in walk.fixtures:
            answers = walk.answers.get(f.fixture_id, {})
            results.append({
                **f.describe(),
                "steps": [{**s.describe(), "result": answers.get(s.key, {}).get("result"),
                           "note": answers.get(s.key, {}).get("note")} for s in f.steps],
                "left_out": list(f.left_out),
            })
        counts = {r: 0 for r in RESULTS}
        for answers in walk.answers.values():
            for entry in answers.values():
                counts[entry["result"]] += 1
        idle_left = max(0.0, IDLE_TIMEOUT_S - (time.monotonic() - walk.last_action))
        return {
            "walk_id": walk.walk_id,
            "rig_id": walk.rig_id,
            "others": walk.others,
            "status": walk.status,
            "released_reason": walk.released_reason,
            "holding": walk.output_held,
            "fixture_index": walk.fixture_index,
            "fixture_count": len(walk.fixtures),
            "fixture": fixture.describe() if fixture is not None and walk.status != STATUS_COMPLETE else None,
            "step": ({**step.describe(), "index": walk.step_index, "count": len(fixture.steps),
                      "result": walk.answers.get(fixture.fixture_id, {}).get(step.key, {}).get("result")}
                     if step is not None and fixture is not None and walk.status != STATUS_COMPLETE
                     else None),
            "position": min(walk.position, walk.total_steps),
            "total_steps": walk.total_steps,
            "counts": counts,
            "results": results,
            "idle_timeout_s": IDLE_TIMEOUT_S,
            "idle_seconds_left": round(idle_left, 1) if walk.output_held else None,
        }


# Process-wide, like the setup-check hold and the walkthrough's sessions: each
# releases the others before it takes the wire.
walk_runner = WalkRunner()
