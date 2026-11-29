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

A group or the whole rig can also be walked step by step (``ORDER_STEP``):
each step is lit on every fixture that has it at once, and one answer covers
them all, with Fail or Skip for the ones named. What is lit at once and
answered at once is a ``Stage``; fixture-by-fixture walks are stages of one.

How many are lit at once is not capped. The grand master, blackout and the
venue intensity cap scale every fixture alike, and the flash limiter holds
the rig as a whole as well as each slot. All fixtures in a stage share one
clock, so a pulse or sweep rises in the same frame everywhere and counts as
one flash. The exception is a fixture's own strobe, which runs on the unit's
clock where the limiter cannot see it: that step is lit on one fixture at a
time (``Step.solo``).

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
    let_task_begin,
    patch_signature,
    stop_fixture_tests,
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
# The light did not respond at all (wrong address, no DMX, no power). Given on
# one step, it stands for the light's whole walk: its later steps are not lit
# or asked, and the walk moves on to the next light. Not a fail: no function
# was seen to be wrong, the light was not seen at all.
RESULT_NO_RESPONSE = "no_response"
RESULTS = (RESULT_PASS, RESULT_FAIL, RESULT_SKIP, RESULT_NO_RESPONSE)
NOTE_MAX = 500

# How a walk of several fixtures is ordered. "fixture": every step of one
# fixture, then the next. "step": each step on every fixture that has it at
# once (all intensity, then each colour, ...), the operator answering for all.
ORDER_FIXTURE = "fixture"
ORDER_STEP = "step"
ORDERS = (ORDER_FIXTURE, ORDER_STEP)

# A held look is written again this often even when nothing changed, in case
# another writer touched the slots.
REFRESH_S = 1.0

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
    # Lit on its own even in a step-by-step group walk. Set on the fixture's
    # own strobe: it flashes on the unit's clock, which the flash limiter
    # cannot see and which no two units share, so several at once could add up
    # to more flashes a second than the limit.
    solo: bool = False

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
                                  "times a second.", values, solo=True))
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
    """What is kept on the rig for one fixture's last walk.

    ``no_response`` is there for whoever reads the record; every reader here
    works it out from the steps (``no_response_step``), so a record saved
    before it existed reads the same.
    """
    gone = no_response_step(answers)
    failed = [] if gone else [a["title"] for a in answers.values() if a.get("result") == RESULT_FAIL]
    return {
        "walk_id": walk_id,
        "walked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "label": label,
        "signature": signature,
        "results": {key: dict(value) for key, value in answers.items()},
        "failed": failed,
        "no_response": gone is not None,
    }


def no_response_step(results: Any) -> Optional[Dict[str, Any]]:
    """The step a light was marked no response on ({key, title, note}), or None.

    ``results`` is a record's step answers (step key -> answer). Anything
    malformed, or a record from before no response existed, is None.
    """
    if not isinstance(results, dict):
        return None
    for key, value in results.items():
        if isinstance(value, dict) and value.get("result") == RESULT_NO_RESPONSE:
            return {"key": key, "title": str(value.get("title") or key), "note": value.get("note")}
    return None


def current_no_response(record: Any, signature: str) -> Optional[Dict[str, Any]]:
    """The no response answer this record holds, if it is about the patch as it is now."""
    if not isinstance(record, dict) or record.get("signature") != signature:
        return None
    return no_response_step(record.get("results"))


def current_failures(record: Any, signature: str) -> List[str]:
    """The function titles this record says failed, if it is about the patch as it is now.

    A light marked no response has none: it was not seen at all, so no function
    of it was seen to be wrong (an earlier step's fail is still in its steps).
    """
    if not isinstance(record, dict) or record.get("signature") != signature:
        return []
    results = record.get("results")
    if not isinstance(results, dict) or no_response_step(results) is not None:
        return []
    return [str(v.get("title") or k) for k, v in results.items()
            if isinstance(v, dict) and v.get("result") == RESULT_FAIL]


# ---------------------------------------------------------------------------
# Taking a fixture over while the show carries on
# ---------------------------------------------------------------------------


class ShowOverlay:
    """The show stays on the wire; only the walked fixtures' slots are replaced.

    The engine repaints whole universes, so its callback is wrapped: each
    frame it hands over has every walked fixture's slots written in before it
    reaches the buffer. On release the exact callback it had is put back, and
    the slots the fixtures had before the walk are restored (the engine
    repaints them anyway when it is running).
    """

    def __init__(self):
        self.engine: Any = None
        self.dmx: Any = None
        self.previous_callback: Optional[Callable] = None
        self.active = False
        # (universe, address) -> {offset: value} for each fixture lit now.
        self.targets: Dict[Tuple[int, int], Dict[int, int]] = {}
        # (universe, address, count) -> the slot values before, or None if
        # the universe was created for the walk.
        self.parked: Dict[Tuple[int, int, int], Optional[List[int]]] = {}

    def _wrapped(self, universe: int, data: List[int]) -> Any:
        mine = [(address, values) for (u, address), values in list(self.targets.items())
                if u == universe]
        if mine:
            data = list(data)
            for address, values in mine:
                base = address - 1
                for offset, value in values.items():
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
        self.targets.pop((universe, address), None)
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
        self.targets = {}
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
class Stage:
    """What is lit at once, and answered at once: one step on one or more fixtures."""

    key: str
    function: str
    title: str
    expect: str
    items: List[Tuple[WalkFixture, Step]] = field(default_factory=list)

    @property
    def fixtures(self) -> List[WalkFixture]:
        return [f for f, _ in self.items]

    @property
    def moving(self) -> bool:
        return any(step.moving for _, step in self.items)

    def describe(self) -> Dict[str, Any]:
        return {"key": self.key, "function": self.function, "title": self.title,
                "expect": self.expect, "moving": self.moving}


_FUNCTION_RANK = {name: rank for rank, name in enumerate((
    F_INTENSITY, F_COLOUR, F_COLOUR_WHEEL, F_SHUTTER, F_STROBE, F_PAN, F_TILT, F_GOBO,
    F_ZOOM, F_FOCUS))}


def build_stages(fixtures: Sequence[WalkFixture], order: str) -> List[Stage]:
    """The walk's stages, in the order they are shown.

    Fixture order: each fixture's steps in turn, one fixture lit at a time.

    Step order: a step is lit on every fixture that has it, together. Steps
    are matched on key and title, so "Colour wheel: Red" on one model and
    "Colour wheel: Blue" in the same slot on another are separate stages,
    each with one plain instruction. Stages follow the order a single walk
    has (intensity, colour, wheel, shutter, strobe, pan, tilt, gobo, zoom,
    focus), then a step's place among its function's steps, then patch order.
    A fixture that lacks a step is not lit for it. A ``solo`` step (a
    fixture's own strobe) gets a stage per fixture.
    """
    if order == ORDER_FIXTURE:
        return [Stage(s.key, s.function, s.title, s.expect, [(f, s)])
                for f in fixtures for s in f.steps]
    stages: Dict[Tuple[Any, ...], Stage] = {}
    ranks: Dict[Tuple[Any, ...], Tuple[int, int, int]] = {}
    for fixture in fixtures:
        within: Dict[str, int] = {}
        for step in fixture.steps:
            place = within.get(step.function, 0)
            within[step.function] = place + 1
            bucket = (step.key, step.title, fixture.fixture_id if step.solo else None)
            if bucket not in stages:
                title = f"{step.title}: {fixture.label}" if step.solo else step.title
                stages[bucket] = Stage(step.key, step.function, title, step.expect)
                ranks[bucket] = (_FUNCTION_RANK.get(step.function, len(_FUNCTION_RANK)),
                                 place, len(ranks))
            stages[bucket].items.append((fixture, step))
    return [stages[bucket] for bucket in sorted(stages, key=lambda b: ranks[b])]


@dataclass
class Walk:
    walk_id: str
    rig_id: int
    others: str
    fixtures: List[WalkFixture]
    order: str = ORDER_FIXTURE
    stages: List[Stage] = field(default_factory=list)
    index: int = 0
    step_started: float = field(default_factory=time.monotonic)
    last_action: float = field(default_factory=time.monotonic)
    # fixture id -> step key -> {function, title, result, note}, answered in this walk
    answers: Dict[int, Dict[str, Dict[str, Any]]] = field(default_factory=dict)
    # A retry's earlier answers: what is saved is these with this walk's on top,
    # so a step the retry did not reach keeps its earlier failure.
    base: Dict[int, Dict[str, Dict[str, Any]]] = field(default_factory=dict)
    retry: bool = False
    status: str = STATUS_RUNNING
    released_reason: Optional[str] = None
    task: Optional[asyncio.Task] = None
    suspension: ShowSuspension = field(default_factory=ShowSuspension)
    overlay: ShowOverlay = field(default_factory=ShowOverlay)
    output_held: bool = False
    # fixture id -> the fixtures lit (taken over) right now
    holding: Dict[int, WalkFixture] = field(default_factory=dict)
    # fixture id -> the values last written, so a still look is not rewritten every tick
    written: Dict[int, Dict[int, int]] = field(default_factory=dict)
    refreshed_at: float = 0.0
    # fixture id -> the stage index it was marked no response on. Its items in
    # later stages are not lit and not asked (``live``). Kept as an index, not
    # by taking items out of the stages, so Back onto that stage and another
    # answer there puts the light's remaining steps back.
    no_response: Dict[int, int] = field(default_factory=dict)

    def __post_init__(self):
        if not self.stages:
            self.stages = build_stages(self.fixtures, self.order)

    def live(self, index: int) -> List[Tuple[WalkFixture, Step]]:
        """What stage ``index`` lights and asks: its items less those of lights marked no response before it."""
        if not 0 <= index < len(self.stages):
            return []
        return [(f, s) for f, s in self.stages[index].items
                if self.no_response.get(f.fixture_id, index) >= index]

    @property
    def stage(self) -> Optional[Stage]:
        if 0 <= self.index < len(self.stages):
            return self.stages[self.index]
        return None

    @property
    def fixture(self) -> Optional[WalkFixture]:
        """The stage's fixture, when only one is lit."""
        items = self.live(self.index)
        return items[0][0] if len(items) == 1 else None

    @property
    def step(self) -> Optional[Step]:
        items = self.live(self.index)
        return items[0][1] if len(items) == 1 else None

    @property
    def fixture_index(self) -> int:
        items = self.live(self.index)
        if not items:
            return max(0, len(self.fixtures) - 1)
        return self.fixtures.index(items[0][0])

    @property
    def step_index(self) -> int:
        items = self.live(self.index)
        if not items:
            return 0
        fixture, step = items[0]
        return fixture.steps.index(step)

    @property
    def total_steps(self) -> int:
        """Answers this walk asks for: one per fixture per step, less a no response light's later steps."""
        return sum(len(self.live(i)) for i in range(len(self.stages)))

    @property
    def position(self) -> int:
        return sum(len(self.live(i)) for i in range(min(self.index, len(self.stages))))

    def saved_answers(self, fixture_id: int) -> Dict[str, Dict[str, Any]]:
        merged = {key: dict(value) for key, value in self.base.get(fixture_id, {}).items()}
        if fixture_id in self.no_response:
            # A retry's earlier answers for the steps no response skipped no longer stand either.
            for later in range(self.no_response[fixture_id] + 1, len(self.stages)):
                for f, s in self.stages[later].items:
                    if f.fixture_id == fixture_id:
                        merged.pop(s.key, None)
        merged.update({key: dict(value) for key, value in self.answers.get(fixture_id, {}).items()})
        return merged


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
                    fixtures: List[WalkFixture], others: str, order: str = ORDER_FIXTURE,
                    base: Optional[Dict[int, Dict[str, Dict[str, Any]]]] = None) -> Walk:
        if others not in OTHERS_CHOICES:
            raise ValueError(f"others must be one of {OTHERS_CHOICES}")
        if order not in ORDERS:
            raise ValueError(f"order must be one of {ORDERS}")
        fixtures = [f for f in fixtures if f.steps]
        if not fixtures:
            raise ValueError("None of these lights has a function the walk can show.")
        await self.stop(service)
        async with self._guard():
            walk = Walk(walk_id=uuid.uuid4().hex, rig_id=rig_id, others=others,
                        fixtures=fixtures, order=order, base=dict(base or {}),
                        retry=base is not None)
            self.current = walk
            try:
                # Before anything is parked or taken: a fixture test lit now
                # would be taken for the show and put back when the walk ends.
                await stop_fixture_tests(service)
                if others == OTHERS_DARK:
                    # Every universe the walk will light, parked now, so the
                    # room is dark from the first step to the last.
                    walk.suspension.suspend(app_state, sorted({f.universe for f in fixtures}))
                await self._take(service, app_state, walk, walk.live(0))
                walk.output_held = True
                await self._write(service, walk)
            except Exception:
                await self._release_output(service, walk, "error")
                self.current = None
                raise
            walk.task = asyncio.create_task(self._run(service, walk))
            self._register(service, walk)
        await self._let_task_begin(service, walk)
        return walk

    async def _let_task_begin(self, service: Any, walk: Walk) -> None:
        """Call outside the guard lock, straight after the task is made and registered.

        See setup_check.let_task_begin: a stop that cancels the task before its
        first step would otherwise leave the light held.
        """
        await let_task_begin(walk.task, lambda: walk.output_held,
                             lambda: self._release_output(service, walk, "cancelled"))

    @staticmethod
    def _register(service: Any, walk: Walk) -> None:
        """/test/stop on any lit fixture releases the walk."""
        if walk.task is None:
            return
        for fixture_id in walk.holding:
            service.active_tests[fixture_id] = walk.task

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
                   note: Optional[str] = None,
                   exceptions: Optional[Dict[int, Tuple[str, Optional[str]]]] = None,
                   ) -> List[Tuple[WalkFixture, Dict[str, Dict[str, Any]]]]:
        """Record this step's answer for every fixture lit in it, and move on.

        ``result`` and ``note`` are for every fixture in the step except those
        named in ``exceptions`` (fixture id -> (result, note)), so "Pass for
        all but these two" is one call. Returns each fixture answered for,
        with everything to be saved for it.

        No response on a light stands for the rest of its walk: its later
        steps are no longer lit or asked, and any answer this walk already
        gave them is dropped. Another answer on that same step (after Back)
        takes it back, and the light's remaining steps are asked again.
        """
        exceptions = dict(exceptions or {})
        for answer, _ in [(result, None), *exceptions.values()]:
            if answer not in RESULTS:
                raise ValueError(f"result must be one of {RESULTS}")
        async with self._guard():
            self._require_running(walk)
            items = walk.live(walk.index)
            assert items
            lit = {f.fixture_id for f, _ in items}
            stray = sorted(set(exceptions) - lit)
            if stray:
                raise ValueError(f"Not lit in this step: fixture {', '.join(map(str, stray))}.")
            for fixture, step in items:
                answer, text = exceptions.get(fixture.fixture_id, (result, note))
                entry: Dict[str, Any] = {"function": step.function, "title": step.title,
                                         "result": answer}
                text = (text or "").strip()[:NOTE_MAX]
                if text:
                    entry["note"] = text
                mine = walk.answers.setdefault(fixture.fixture_id, {})
                mine[step.key] = entry
                if answer == RESULT_NO_RESPONSE:
                    walk.no_response[fixture.fixture_id] = walk.index
                    for later in range(walk.index + 1, len(walk.stages)):
                        for f, s in walk.stages[later].items:
                            if f.fixture_id == fixture.fixture_id:
                                mine.pop(s.key, None)
                elif walk.no_response.get(fixture.fixture_id) == walk.index:
                    del walk.no_response[fixture.fixture_id]
            answered = [(f, walk.saved_answers(f.fixture_id)) for f, _ in items]
            await self._move(service, app_state, walk, +1)
            return answered

    async def move(self, service: Any, app_state: Any, walk: Walk, delta: int) -> None:
        restarted = False
        async with self._guard():
            if walk.status == STATUS_COMPLETE and delta < 0:
                # Back from the summary: take the lights again at the last step.
                walk.status = STATUS_RUNNING
                walk.released_reason = None
                walk.index = len(walk.stages)
                walk.output_held = True
                walk.task = asyncio.create_task(self._run(service, walk))
                restarted = True
            self._require_running(walk)
            # _take registers the new task for every fixture it lights.
            await self._move(service, app_state, walk, delta)
        if restarted:
            await self._let_task_begin(service, walk)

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
        index = max(0, walk.index + delta)
        # A stage left with nothing to light (every light in it marked no
        # response earlier) is passed over, either way. Stage 0 always has
        # something, so going back never runs off the front.
        way = -1 if delta < 0 else 1
        while 0 <= index < len(walk.stages) and not walk.live(index):
            index += way
        index = max(0, index)
        if index >= len(walk.stages):
            walk.index = len(walk.stages)
            await self._complete(service, walk)
            return
        await self._take(service, app_state, walk, walk.live(index))
        walk.index = index
        walk.step_started = time.monotonic()
        walk.written = {}
        await self._write(service, walk)

    async def _complete(self, service: Any, walk: Walk) -> None:
        walk.status = STATUS_COMPLETE
        await self._cancel_task(walk)
        await self._release_output(service, walk, None)
        walk.status = STATUS_COMPLETE

    # -- output ----------------------------------------------------------

    async def _take(self, service: Any, app_state: Any, walk: Walk,
                    items: Sequence[Tuple[WalkFixture, Step]]) -> None:
        """Light the fixtures of a stage's live ``items``, letting go of those lit before that are not in it."""
        wanted = {f.fixture_id: f for f, _ in items}
        for fixture_id, fixture in list(walk.holding.items()):
            if fixture_id in wanted:
                continue
            await self._give_back(service, walk, fixture)
            walk.holding.pop(fixture_id, None)
            walk.written.pop(fixture_id, None)
            if walk.task is not None and service.active_tests.get(fixture_id) is walk.task:
                service.active_tests.pop(fixture_id, None)
        new = [f for fixture_id, f in wanted.items() if fixture_id not in walk.holding]
        for fixture in new:
            # Any other test on this fixture would write over the walk.
            if walk.task is None or service.active_tests.get(fixture.fixture_id) is not walk.task:
                await service.stop_test(fixture.fixture_id)
        if new:
            # Back from the summary takes again, and a fixture test may have
            # been started in between: it must hand its light back first.
            await stop_fixture_tests(service)
        if new and walk.others == OTHERS_DARK:
            walk.suspension.suspend(app_state, sorted({f.universe for f in new}))
        elif walk.others == OTHERS_CURRENT:
            for fixture in new:
                walk.overlay.take(app_state, fixture.universe, fixture.dmx_address,
                                  fixture.channel_count)
        for fixture in new:
            walk.holding[fixture.fixture_id] = fixture
        self._register(service, walk)

    async def _give_back(self, service: Any, walk: Walk, fixture: WalkFixture) -> None:
        if walk.others == OTHERS_DARK:
            await service._zero_fixture(fixture.universe, fixture.dmx_address, fixture.channel_count)
        else:
            walk.overlay.give_back(fixture.universe, fixture.dmx_address, fixture.channel_count)

    async def _write(self, service: Any, walk: Walk, now: Optional[float] = None) -> None:
        """The stage's look on every lit fixture, ``now`` into the step.

        Every fixture in a stage shares one clock (``step_started``), so a
        sweep or a pulse runs in step on all of them: the flash limiter sees
        one rig-wide rise, not one per fixture taking turns.
        """
        items = walk.live(walk.index)
        if not items or not walk.output_held or not walk.holding:
            return
        now = time.monotonic() if now is None else now
        refresh = now - walk.refreshed_at >= REFRESH_S
        for fixture, step in items:
            if fixture.fixture_id not in walk.holding:
                continue
            values = step.values_at(now - walk.step_started)
            if walk.others == OTHERS_CURRENT:
                walk.overlay.targets[(fixture.universe, fixture.dmx_address)] = values
            if refresh or walk.written.get(fixture.fixture_id) != values:
                await service._set_fixture_channels(fixture.universe, fixture.dmx_address, values)
                walk.written[fixture.fixture_id] = values
        if refresh:
            walk.refreshed_at = now

    async def _release_output(self, service: Any, walk: Walk, reason: Optional[str]) -> None:
        """Idempotent. Fixtures back to the show, show back on the wire."""
        if reason is not None and walk.status == STATUS_RUNNING:
            walk.status = STATUS_RELEASED
            walk.released_reason = reason
        if not walk.output_held and not walk.holding:
            # Nothing lit, but the show may already be parked (a start that
            # failed before its first light): always give it back.
            walk.suspension.resume()
            walk.overlay.resume()
            return
        walk.output_held = False
        held = list(walk.holding.values())
        walk.holding = {}
        walk.written = {}
        try:
            for fixture in held:
                try:
                    await self._give_back(service, walk, fixture)
                except Exception:  # pragma: no cover - the others must still go back
                    logger.exception("Function walk: could not give fixture %s back",
                                     fixture.fixture_id)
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

        def answer(fixture_id: int, key: str) -> Dict[str, Any]:
            return walk.answers.get(fixture_id, {}).get(key, {})

        results = []
        for f in walk.fixtures:
            results.append({
                **f.describe(),
                "steps": [{**s.describe(), "result": answer(f.fixture_id, s.key).get("result"),
                           "note": answer(f.fixture_id, s.key).get("note")} for s in f.steps],
                "left_out": list(f.left_out),
                # {key, title, note} when this walk marked the light no response:
                # its unanswered steps were not asked, rather than not answered.
                "no_response": no_response_step(walk.answers.get(f.fixture_id)),
            })
        counts = {r: 0 for r in RESULTS}
        for i in range(len(walk.stages)):
            for f, s in walk.live(i):
                result = answer(f.fixture_id, s.key).get("result")
                if result in counts:
                    counts[result] += 1

        stage = walk.stage if walk.status != STATUS_COMPLETE else None
        fixture, step = (walk.fixture, walk.step) if stage is not None else (None, None)
        step_info = None
        stage_info = None
        if stage is not None:
            if walk.order == ORDER_FIXTURE and fixture is not None and step is not None:
                index, count = walk.step_index, len(fixture.steps)
            else:
                index, count = walk.index, len(walk.stages)
            items = walk.live(walk.index)
            results_here = {answer(f.fixture_id, s.key).get("result") for f, s in items}
            step_info = {**stage.describe(), "index": index, "count": count,
                         "result": next(iter(results_here)) if len(results_here) == 1 else None}
            stage_info = {**stage.describe(), "index": walk.index, "count": len(walk.stages),
                          "fixtures": [{**f.describe(), "title": s.title, "expect": s.expect,
                                        "result": answer(f.fixture_id, s.key).get("result"),
                                        "note": answer(f.fixture_id, s.key).get("note")}
                                       for f, s in items]}
        idle_left = max(0.0, IDLE_TIMEOUT_S - (time.monotonic() - walk.last_action))
        return {
            "walk_id": walk.walk_id,
            "rig_id": walk.rig_id,
            "others": walk.others,
            "order": walk.order,
            "retry": walk.retry,
            "status": walk.status,
            "released_reason": walk.released_reason,
            "holding": walk.output_held,
            "fixture_index": walk.fixture_index,
            "fixture_count": len(walk.fixtures),
            "fixture": fixture.describe() if fixture is not None else None,
            "step": step_info,
            "stage": stage_info,
            "stage_count": len(walk.stages),
            "position": min(walk.position, walk.total_steps),
            "total_steps": walk.total_steps,
            "counts": counts,
            # Lights marked no response in this walk (counts["no_response"] is per step, one each).
            "no_response_fixtures": [r["fixture_id"] for r in results if r["no_response"]],
            "results": results,
            "idle_timeout_s": IDLE_TIMEOUT_S,
            "idle_seconds_left": round(idle_left, 1) if walk.output_held else None,
        }


# Process-wide, like the setup-check hold and the walkthrough's sessions: each
# releases the others before it takes the wire.
walk_runner = WalkRunner()
