"""
Channel Value Ranges
====================

What a fixture profile says the bytes on its shutter, strobe and dimmer
channels mean, in the three terms every writer needs: the value that lets
light through without flashing (open), the value that blocks it (closed), and
the span that rates the fixture's own strobe.

A profile states this as `value_ranges`, a list of {name, min_value,
max_value}. Without it a writer can only assume 255 opens a shutter and 0
rests a strobe channel, which is wrong often enough to matter: several pars
name 0 on their strobe channel "Closed", so the assumed resting value blacks
them out.

Nothing here decides whether a strobe may fire or how fast. That stays with
the engine's rate caps and the output stage; this only says which byte means
what once that decision is made.
"""

import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, List, Optional, Tuple

SHUTTER = "shutter"
STROBE = "strobe"
DIMMER = "dimmer"
RANGED_CHANNEL_TYPES = (SHUTTER, STROBE, DIMMER)

# What every writer sent before profiles carried ranges, and still sends for a
# channel whose profile names nothing usable.
FALLBACK_SHUTTER_OPEN = 255
FALLBACK_STROBE_IDLE = 0
FALLBACK_CLOSED = 0

# D8. The rates a plain strobe range is taken to span, slowest to fastest, when
# its name gives none ("Strobe slow -> fast"). The byte for a rate is then a
# straight line across the range between these two. The top is set high on
# purpose: a fixture that tops out lower than this strobes slower than asked,
# never faster.
ASSUMED_STROBE_HZ = (1.0, 30.0)

# A range entered without a manual to point at says so in its name.
ASSUMED_MARK = "(assumed)"

# A range that flashes in some way other than a plain, steady strobe. The
# engine asks for a rate; these answer with a pattern.
_STROBE_VARIANTS = (
    "random", "puls", "ramp", "zone", "sound", "effect", "burst", "lightning",
    "spike", "sync", "music",
)
_OPEN_WORD = re.compile(r"\bopen\b")
_CLOSED_WORDS = ("closed", "blackout", "black out")
_IDLE_WORDS = ("no function", "no func", "no strobe", "strobe off")
_DIMMER_WORDS = ("dimmer", "intensity", "brightness", "master")
_HZ_SPAN = re.compile(r"(\d+(?:\.\d+)?)\s*hz\s*-+>\s*(\d+(?:\.\d+)?)\s*hz")
# "Strobe 1-25Hz", "Strobe 1 to 25 Hz": one unit after the pair.
_HZ_PAIR = re.compile(r"(\d+(?:\.\d+)?)\s*(?:-|to)\s*(\d+(?:\.\d+)?)\s*hz")
_FAST_TO_SLOW = re.compile(r"fast\s*-+>\s*slow")


def _byte(value: Any) -> Optional[int]:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 0 <= number <= 255 else None


def _unit(value: Any) -> float:
    """A 0-1 level. NaN and garbage read as 0: no strobe, no light."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(number):
        return 0.0
    return max(0.0, min(1.0, number))


def _entries(value_ranges: Any) -> List[Tuple[str, int, int]]:
    """(lowercased name, min, max) for every entry that is a real byte span."""
    if not isinstance(value_ranges, (list, tuple)):
        return []
    entries: List[Tuple[str, int, int]] = []
    for entry in value_ranges:
        if not isinstance(entry, dict):
            continue
        low = _byte(entry.get("min_value"))
        high = _byte(entry.get("max_value"))
        if low is None or high is None:
            continue
        if low > high:
            low, high = high, low
        name = str(entry.get("name") or "").lower().replace(ASSUMED_MARK, "").strip()
        entries.append((name, low, high))
    return entries


def _is_strobe(name: str) -> bool:
    return "strob" in name and not any(word in name for word in _IDLE_WORDS)


def _is_variant(name: str) -> bool:
    return any(word in name for word in _STROBE_VARIANTS)


def _is_open(name: str) -> bool:
    return bool(_OPEN_WORD.search(name)) and not _is_strobe(name) and not _is_variant(name)


def _is_closed(name: str) -> bool:
    if _is_strobe(name) or _is_variant(name):
        return False
    return any(word in name for word in _CLOSED_WORDS) or name in ("close", "off", "shut")


def _is_idle(name: str) -> bool:
    return any(word in name for word in _IDLE_WORDS)


def _pick(spans: Iterable[Tuple[int, int]], preferred: int) -> Optional[int]:
    """A byte inside one of `spans`: `preferred` when it qualifies, else the
    middle of the first span, which is the value furthest from either
    neighbour's boundary."""
    spans = list(spans)
    if not spans:
        return None
    for low, high in spans:
        if low <= preferred <= high:
            return preferred
    low, high = spans[0]
    return (low + high) // 2


def _plain_strobe_entry(entries: List[Tuple[str, int, int]]) -> Optional[Tuple[str, int, int]]:
    plain = [entry for entry in entries if _is_strobe(entry[0]) and not _is_variant(entry[0])]
    if not plain:
        return None
    # A qualifier in brackets narrows the range to part of the fixture or to
    # one of several modes; the unqualified range is the fixture's strobe.
    unqualified = [entry for entry in plain if "(" not in entry[0]]
    return (unqualified or plain)[0]


def _strobe_span(entries: List[Tuple[str, int, int]]) -> Optional[Tuple[int, int]]:
    """(slowest byte, fastest byte) of the plain strobe range, if there is one."""
    entry = _plain_strobe_entry(entries)
    if entry is None:
        return None
    name, low, high = entry

    reversed_span = bool(_FAST_TO_SLOW.search(name))
    hz = _HZ_SPAN.search(name)
    if hz:
        reversed_span = float(hz.group(1)) > float(hz.group(2))
    return (high, low) if reversed_span else (low, high)


def _strobe_hz(entries: List[Tuple[str, int, int]]) -> Optional[Tuple[float, float]]:
    """(slowest Hz, fastest Hz) the plain strobe range's name states, if it states both."""
    entry = _plain_strobe_entry(entries)
    if entry is None:
        return None
    found = _HZ_SPAN.search(entry[0]) or _HZ_PAIR.search(entry[0])
    if not found:
        return None
    first, second = float(found.group(1)), float(found.group(2))
    slow, fast = min(first, second), max(first, second)
    if not (math.isfinite(fast) and 0.0 < slow < fast):
        return None
    return (slow, fast)


def _flashing_spans(entries: List[Tuple[str, int, int]]) -> Tuple[Tuple[int, int], ...]:
    """Every span that flashes the fixture: the plain strobe and its variants
    (random, pulse, ramp...), whichever mode or zone they belong to."""
    return tuple((low, high) for name, low, high in entries if _is_strobe(name) or _is_variant(name))


def _dimmer_span(entries: List[Tuple[str, int, int]]) -> Optional[Tuple[int, int]]:
    for name, low, high in entries:
        if _is_strobe(name) or _is_variant(name):
            continue
        if any(word in name for word in _DIMMER_WORDS):
            return (low, high)
    return None


@dataclass(frozen=True)
class ChannelRangeValues:
    """One channel's profile ranges, reduced to the bytes a writer needs.

    `kind` is the channel type: "shutter", "strobe" or "dimmer". A field is
    None where the profile names no such range; the methods then answer with
    the value writers used before ranges existed.
    """

    kind: str
    open: Optional[int] = None
    closed: Optional[int] = None
    strobe: Optional[Tuple[int, int]] = None      # (slowest, fastest)
    dimmer: Optional[Tuple[int, int]] = None      # (0%, 100%)
    assumed: bool = False
    # D8. The rates the strobe range's name states, (slowest Hz, fastest Hz),
    # and every span that flashes the fixture (strobe and its variants). Not
    # part of what makes two readings of a profile equal.
    strobe_hz: Optional[Tuple[float, float]] = field(default=None, compare=False)
    flashing: Tuple[Tuple[int, int], ...] = field(default=(), compare=False)
    # The flashing spans are a guess (a shutter channel with no ranges): they
    # are held open while strobing is off and left alone while it is on.
    guessed: bool = field(default=False, compare=False)

    def open_byte(self) -> int:
        """Light through, no flashing. On a strobe channel: not strobing."""
        if self.open is not None:
            return self.open
        return FALLBACK_SHUTTER_OPEN if self.kind == SHUTTER else FALLBACK_STROBE_IDLE

    def closed_byte(self) -> int:
        """Light blocked. A channel that cannot block it rests instead."""
        if self.closed is not None:
            return self.closed
        if self.kind == STROBE and self.open is not None:
            # The profile names a resting value and no closed one: this
            # channel only rates a strobe, and dark is the dimmer's job.
            return self.open
        return FALLBACK_CLOSED

    def strobe_byte(self, rate: Any) -> int:
        """The byte for the fixture's own strobe at `rate`, 0-1 slow to fast.

        A rate of 0 is the open value. So is any rate on a channel whose
        profile names no plain strobe range: every other byte on it already
        means something else, and a steady light is the safe reading.
        """
        level = _unit(rate)
        if level <= 0.0 or self.strobe is None:
            return self.open_byte()
        slow, fast = self.strobe
        return max(0, min(255, slow + int(level * (fast - slow))))

    # --- D8: a strobe asked for as a rate in Hz -----------------------------

    def strobe_hz_span(self) -> Tuple[float, float]:
        """(slowest Hz, fastest Hz) of the plain strobe range: the profile's
        own where its name states them, otherwise `ASSUMED_STROBE_HZ`."""
        return self.strobe_hz if self.strobe_hz is not None else ASSUMED_STROBE_HZ

    @property
    def strobe_hz_assumed(self) -> bool:
        return self.strobe_hz is None

    def strobe_byte_for_hz(self, hz: Any) -> Optional[int]:
        """The byte that strobes this channel at `hz`, or None when it cannot.

        None for a channel with no plain strobe range, for a rate that is not
        a positive number, and for a rate below the range's slowest (the
        slowest byte would then flash faster than asked). A rate above the
        fastest gives the fastest byte. In between the byte is a straight line
        across the range, rounded toward the slow end, so the fixture never
        runs faster than `hz`.
        """
        if self.strobe is None:
            return None
        try:
            rate = float(hz)
        except (TypeError, ValueError):
            return None
        slow_hz, fast_hz = self.strobe_hz_span()
        if not math.isfinite(rate) or rate <= 0.0 or rate < slow_hz - 1e-9:
            return None
        slow, fast = self.strobe
        level = max(0.0, min(1.0, (rate - slow_hz) / (fast_hz - slow_hz)))
        # Rounded toward the slow byte, whichever way the range runs.
        steps = int(math.floor(level * abs(fast - slow) + 1e-9))
        return max(0, min(255, slow + steps if fast >= slow else slow - steps))

    def strobe_hz_of_byte(self, byte: int) -> Optional[float]:
        """The rate a byte inside the plain strobe range flashes at, else None."""
        if self.strobe is None:
            return None
        slow, fast = self.strobe
        if not min(slow, fast) <= byte <= max(slow, fast):
            return None
        slow_hz, fast_hz = self.strobe_hz_span()
        if fast == slow:
            return slow_hz
        return slow_hz + (byte - slow) / (fast - slow) * (fast_hz - slow_hz)

    def guard_table(self, max_hz: Optional[float]) -> bytes:
        """What each of the 256 bytes on this channel may be sent as (D8).

        `max_hz` None: no strobing. Every byte that flashes the fixture is
        sent as the open value. `max_hz` a rate: a byte in the plain strobe
        range that is faster than it is sent as the byte for `max_hz` (open,
        if the range cannot go that slow), and a variant range (random, pulse,
        ramp...) is sent as open, because nothing says what rate it runs at.
        Every other byte is sent as it is.
        """
        table = bytearray(range(256))
        if self.guessed and max_hz is not None:
            return bytes(table)
        open_byte = self.open_byte()
        for low, high in self.flashing:
            for value in range(low, high + 1):
                table[value] = open_byte
        if self.strobe is None:
            return bytes(table)
        slow, fast = self.strobe
        cap_byte = self.strobe_byte_for_hz(max_hz) if max_hz is not None else None
        for value in range(min(slow, fast), max(slow, fast) + 1):
            if cap_byte is None:
                table[value] = open_byte
                continue
            rate = self.strobe_hz_of_byte(value)
            table[value] = value if rate is not None and rate <= float(max_hz) + 1e-9 else cap_byte
        return bytes(table)

    def dimmer_byte(self, level: Any) -> int:
        """The byte for an intensity of `level`, 0-1. Zero is always 0."""
        amount = _unit(level)
        if amount <= 0.0:
            return 0
        low, high = self.dimmer if self.dimmer is not None else (0, 255)
        return max(0, min(255, low + int(amount * (high - low))))


def channel_type_name(channel_type: Any) -> str:
    """A channel type as its plain string, whether enum member or text."""
    return str(getattr(channel_type, "value", channel_type) or "").strip().lower()


def resolve_channel_ranges(channel_type: Any, value_ranges: Any) -> Optional[ChannelRangeValues]:
    """What a channel's `value_ranges` say, or None when they say nothing usable.

    None is the answer for a channel type other than shutter, strobe and
    dimmer, for a channel with no ranges, and for ranges that name no open,
    closed, strobe or intensity span. The caller then keeps its fixed numbers.
    """
    kind = channel_type_name(channel_type)
    if kind not in RANGED_CHANNEL_TYPES:
        return None
    entries = _entries(value_ranges)
    if not entries:
        return None

    assumed = all(
        ASSUMED_MARK in str(entry.get("name") or "").lower()
        for entry in value_ranges if isinstance(entry, dict)
    )

    if kind == DIMMER:
        span = _dimmer_span(entries)
        if span is None:
            return None
        return ChannelRangeValues(kind=kind, dimmer=span, assumed=assumed)

    resting = FALLBACK_SHUTTER_OPEN if kind == SHUTTER else FALLBACK_STROBE_IDLE
    open_spans = [(low, high) for name, low, high in entries if _is_open(name)]
    idle_spans = [(low, high) for name, low, high in entries if _is_idle(name)]
    closed_spans = [(low, high) for name, low, high in entries if _is_closed(name)]

    # The value in use today stays in use wherever the profile agrees it is a
    # resting value, so a correct fixture sees no change on the wire.
    if any(low <= resting <= high for low, high in open_spans + idle_spans):
        open_value: Optional[int] = resting
    else:
        open_value = _pick(open_spans, resting)
        if open_value is None:
            open_value = _pick(idle_spans, resting)

    closed_value = _pick(closed_spans, FALLBACK_CLOSED)
    strobe_span = _strobe_span(entries)

    if open_value is None and closed_value is None and strobe_span is None:
        return None
    return ChannelRangeValues(
        kind=kind, open=open_value, closed=closed_value, strobe=strobe_span, assumed=assumed,
        strobe_hz=_strobe_hz(entries) if strobe_span is not None else None,
        flashing=_flashing_spans(entries),
    )


def conventional_ranges(channel_type: Any) -> Optional[ChannelRangeValues]:
    """What a shutter or strobe channel is taken to mean when its profile
    carries no ranges at all (D8), matching what writers already send.

    A strobe channel: 0 rests, 1-255 strobes slow to fast. A shutter channel:
    0 closed, 255 open, and nothing in between is known to be a plain strobe,
    so it has no strobe range (a strobe asked of it falls back to the dimmer).
    The guard sends 1-254 as open while strobing is off, and leaves them
    alone while it is on: what they do is not known, so they cannot be rated.
    """
    kind = channel_type_name(channel_type)
    if kind == STROBE:
        return ChannelRangeValues(
            kind=kind, open=FALLBACK_STROBE_IDLE, strobe=(1, 255), assumed=True, flashing=((1, 255),))
    if kind == SHUTTER:
        return ChannelRangeValues(
            kind=kind, open=FALLBACK_SHUTTER_OPEN, closed=FALLBACK_CLOSED, assumed=True,
            flashing=((1, 254),), guessed=True)
    return None
