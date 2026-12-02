"""
D12c: a fixture profile's gobo wheel slot table
================================================

What the bytes on a fixture's (first) gobo wheel channel mean, so the D12b
gobo/beam palettes can ask for a gobo by meaning ("dots", "breakup", "sharp")
and get that fixture's own static slot, never a shake or a scroll.

A table holds:

* ``open``: the byte range that leaves the beam open;
* ``slots``: each static gobo slot, with its index on the wheel, its DMX range,
  a short meaning tag (`TAGS`) and the name the source gives it;
* ``shake``: ranges that shake a gobo;
* ``scroll``: ranges that rotate, scroll, spin or randomise the wheel (any
  range where the wheel does not hold one gobo still);
* ``prism``: where the fixture has one, the prism channel's "out" and "in"
  ranges.

Stored on the profile as ``fixtures.gobo_wheel`` (JSON, `GoboWheelTable.to_dict`).
It is filled on GDTF import from the file's wheels and channel functions
(`gdtf_parser`), and can be written into a bundled definition. A profile
without one is read from its gobo channel's named ``value_ranges`` where those
name static slots (an OFL import, a hand-entered chart). A profile with
neither has no table, and the palettes keep their generic values.

Nothing here outputs. The palettes pick a slot, and the bytes still go through
the G2 output stage.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

Span = Tuple[int, int]

# Meaning tags a slot can carry. "texture" is any gobo whose look is not named.
TAGS: Tuple[str, ...] = ("dots", "star", "spiral", "breakup", "lines", "grid", "cone", "sharp", "texture")

# Keywords for a tag, checked in this order: the first to appear in a slot's
# name wins. Only the words a DMX chart or a GDTF wheel slot really uses.
_TAG_WORDS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("dots", ("dot", "bubble", "circles", "pebble", "polka")),
    ("spiral", ("spiral", "swirl", "vortex", "twirl")),
    ("star", ("star", "flower", "burst", "sun")),
    ("cone", ("cone", "ring", "tunnel", "donut", "doughnut", "circle")),
    ("sharp", ("tight", "pin", "reducer", "aerial", "sharp", "spot", "needle")),
    ("grid", ("grid", "mesh", "net", "cross", "square", "honeycomb")),
    ("lines", ("line", "bar", "stripe", "slat", "slit", "fan", "triangle", "ray")),
    ("breakup", ("breakup", "break-up", "break up", "leaf", "leaves", "foliage", "organic",
                 "cloud", "water", "fire", "flame", "shatter", "crack", "splash", "branch",
                 "forest", "ice", "texture")),
)

# Range names that are never a static slot. Shake first, then movement.
_SHAKE_WORDS = ("shak",)
_SCROLL_WORDS = ("rotat", "scroll", "spin", "rainbow", "random", "index", "continuous",
                 "audio", "sound", "music", "cw", "swap")
# "Gobo 1 - Gobo 7": OFL's label for one range spanning several slots (a
# slotNumberStart/End capability), where the wheel moves through them.
_SPAN_RE = re.compile(r"\S\s+-\s+\S")
_NOT_A_SLOT_WORDS = ("no function", "no func", "reset", "macro", "effect", "speed", "stop", "reserved",
                     "blackout", "change", "mode", "position", "function", "dimmer", "strobe")
# "Gobo 3", "Slot 2": a numbered slot. A bare "gobo" in a phrase ("Normal gobo
# change") is not one.
_SLOT_RE = re.compile(r"\b(?:gobo|slot|pattern|image)\s*#?\s*\d+\b")
_OPEN_RE = re.compile(r"\bopen\b")
_NUMBER_RE = re.compile(r"(\d+)")

# The prism channel's own words.
_PRISM_OUT_WORDS = ("out", "open", "no prism", "no function", "off")


def _byte(value: Any) -> Optional[int]:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 0 <= number <= 255 else None


def _span(value: Any) -> Optional[Span]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    low, high = _byte(value[0]), _byte(value[1])
    if low is None or high is None:
        return None
    return (low, high) if low <= high else (high, low)


def _inside(byte: int, spans: Iterable[Span]) -> bool:
    return any(low <= byte <= high for low, high in spans)


def _starts_a_word(word: str, text: str) -> bool:
    """`word` at the start of a word in `text` ("dots", "stars" match; "during" is no "ring")."""
    return re.search(r"(?<![a-z])" + re.escape(word), text) is not None


def tag_for(name: str) -> str:
    """The meaning tag a slot's name gives, "texture" when it names nothing we know."""
    text = str(name or "").lower()
    for tag, words in _TAG_WORDS:
        if any(_starts_a_word(word, text) for word in words):
            return tag
    return "texture"


def byte_level(byte: int) -> float:
    """A 0-1 channel level that the renderer turns back into exactly `byte`.

    `_render_fixture` truncates (`int(level * 255)`), so `byte / 255` can land
    on `byte - 1`; the middle of the byte's step never does."""
    return min(1.0, (max(0, min(255, int(byte))) + 0.5) / 255.0)


@dataclass(frozen=True)
class GoboSlot:
    index: int          # the slot's place on the wheel, 1 = the first gobo after open
    low: int
    high: int
    tag: str
    name: str

    @property
    def centre(self) -> int:
        return (self.low + self.high) // 2

    def as_dict(self) -> Dict[str, Any]:
        return {"index": self.index, "min": self.low, "max": self.high, "tag": self.tag, "name": self.name}


@dataclass(frozen=True)
class GoboWheelTable:
    slots: Tuple[GoboSlot, ...]
    open: Optional[Span] = None
    shake: Tuple[Span, ...] = ()
    scroll: Tuple[Span, ...] = ()
    prism_in: Optional[Span] = None
    prism_out: Optional[Span] = None
    source: str = ""
    # Byte -> slot, for the status line.
    _by_centre: Dict[int, GoboSlot] = field(default_factory=dict, compare=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_by_centre", {s.centre: s for s in self.slots})

    # -- reading ---------------------------------------------------------------

    def unsafe(self, byte: int) -> bool:
        """A byte where the wheel shakes, scrolls or spins rather than holding a gobo."""
        return _inside(int(byte), self.shake) or _inside(int(byte), self.scroll)

    def slot_at(self, byte: int) -> Optional[GoboSlot]:
        byte = int(byte)
        for slot in self.slots:
            if slot.low <= byte <= slot.high:
                return slot
        return None

    @property
    def prism_byte(self) -> Optional[int]:
        """The centre of the prism's "in" range, or None: no prism on this table."""
        if self.prism_in is None:
            return None
        return (self.prism_in[0] + self.prism_in[1]) // 2

    def pick(self, preferences: Sequence[str], *, fallback: int = 0,
             avoid: Optional[int] = None) -> Optional[GoboSlot]:
        """The static slot for a gobo asked for by meaning.

        The first slot (in wheel order) whose tag comes first in `preferences`.
        With no slot of any preferred meaning, a static slot all the same, the
        `fallback`-th (modulo the wheel), so a palette's two gobos still differ.
        `avoid` is a slot index not to take when another one fits as well
        (neighbouring heads should not show the same gobo). None only for a
        table with no static slot, which `from_dict` never builds.
        """
        if not self.slots:
            return None
        pool = [s for s in self.slots if s.index != avoid] or list(self.slots)
        for tag in preferences:
            for slot in pool:
                if slot.tag == tag:
                    return slot
        return pool[int(fallback) % len(pool)]

    # -- storing ---------------------------------------------------------------

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "source": self.source,
            "open": list(self.open) if self.open else None,
            "slots": [s.as_dict() for s in self.slots],
            "shake": [list(s) for s in self.shake],
            "scroll": [list(s) for s in self.scroll],
            "prism": None,
        }
        if self.prism_in is not None or self.prism_out is not None:
            out["prism"] = {
                "in": list(self.prism_in) if self.prism_in else None,
                "out": list(self.prism_out) if self.prism_out else None,
            }
        return out

    @classmethod
    def from_dict(cls, data: Any) -> Optional["GoboWheelTable"]:
        """A table from its stored form, or None when it holds no usable static slot.

        Forgiving of what a hand-written or older table holds: a bad span is
        dropped, an unknown tag is read from the slot's name, and a slot whose
        centre sits in open, a shake or a scroll range is dropped, so a table
        can never hand out an unsafe byte."""
        if not isinstance(data, dict):
            return None
        open_span = _span(data.get("open"))
        shake = tuple(s for s in (_span(v) for v in data.get("shake") or ()) if s)
        scroll = tuple(s for s in (_span(v) for v in data.get("scroll") or ()) if s)
        slots: List[GoboSlot] = []
        for number, raw in enumerate(data.get("slots") or (), start=1):
            if not isinstance(raw, dict):
                continue
            span = _span((raw.get("min"), raw.get("max")))
            if span is None:
                continue
            name = str(raw.get("name") or f"Gobo {number}")[:60]
            tag = str(raw.get("tag") or "").strip().lower()
            if tag not in TAGS:
                tag = tag_for(name)
            try:
                index = int(raw.get("index", number))
            except (TypeError, ValueError):
                index = number
            slot = GoboSlot(index=index, low=span[0], high=span[1], tag=tag, name=name)
            centre = slot.centre
            if _inside(centre, shake) or _inside(centre, scroll):
                continue
            if open_span is not None and open_span[0] <= centre <= open_span[1]:
                continue
            slots.append(slot)
        if not slots:
            return None
        prism = data.get("prism") if isinstance(data.get("prism"), dict) else {}
        return cls(
            slots=tuple(slots),
            open=open_span,
            shake=shake,
            scroll=scroll,
            prism_in=_span(prism.get("in")),
            prism_out=_span(prism.get("out")),
            source=str(data.get("source") or "")[:60],
        )


# --- reading a table from a channel's named value_ranges ------------------------


def _entries(value_ranges: Any) -> List[Tuple[str, str, int, int]]:
    """(name as written, lowercased name, min, max) for each real byte span."""
    out: List[Tuple[str, str, int, int]] = []
    if not isinstance(value_ranges, (list, tuple)):
        return out
    for entry in value_ranges:
        if not isinstance(entry, dict):
            continue
        span = _span((entry.get("min_value"), entry.get("max_value")))
        if span is None:
            continue
        name = str(entry.get("name") or "").replace("(assumed)", "").strip()
        out.append((name, name.lower(), span[0], span[1]))
    return out


def _classify(text: str) -> str:
    """One of "shake", "scroll", "open", "slot" or "" (says nothing we can use)."""
    if any(word in text for word in _SHAKE_WORDS):
        return "shake"
    if any(word in text for word in _SCROLL_WORDS):
        return "scroll"
    if any(word in text for word in _NOT_A_SLOT_WORDS) or _SPAN_RE.search(text):
        return ""
    if _OPEN_RE.search(text):
        return "open"
    if _SLOT_RE.search(text):
        return "slot"
    if tag_for(text) != "texture":
        return "slot"
    return ""


def _prism_spans(value_ranges: Any) -> Tuple[Optional[Span], Optional[Span]]:
    """(in, out) from a prism channel's named ranges. A rotation range is neither."""
    prism_in = prism_out = None
    for _, text, low, high in _entries(value_ranges):
        if any(word in text for word in _SCROLL_WORDS) or any(word in text for word in _SHAKE_WORDS):
            continue
        if any(word in text for word in _PRISM_OUT_WORDS):
            prism_out = prism_out or (low, high)
        elif "prism" in text or re.search(r"\bin\b", text):
            prism_in = prism_in or (low, high)
    return prism_in, prism_out


def table_from_value_ranges(gobo_ranges: Any, prism_ranges: Any = None,
                            source: str = "profile ranges") -> Optional[GoboWheelTable]:
    """A table read from a gobo channel's named ranges (and a prism channel's), or None.

    Only names that say what they are count: "Open", "Gobo 3", "Dots", "Gobo 2
    shake", "Wheel rotation". A range that names nothing (a "No function", an
    unknown word) is never taken as a slot."""
    entries = _entries(gobo_ranges)
    if not entries:
        return None
    open_span: Optional[Span] = None
    shake: List[Span] = []
    scroll: List[Span] = []
    slots: List[Dict[str, Any]] = []
    for name, text, low, high in entries:
        kind = _classify(text)
        if kind == "shake":
            shake.append((low, high))
        elif kind == "scroll":
            scroll.append((low, high))
        elif kind == "open":
            open_span = open_span or (low, high)
        elif kind == "slot":
            number = _NUMBER_RE.search(text)
            slots.append({
                "index": int(number.group(1)) if number else len(slots) + 1,
                "min": low, "max": high, "name": name or f"Gobo {len(slots) + 1}",
                "tag": tag_for(text),
            })
    prism_in, prism_out = _prism_spans(prism_ranges)
    return GoboWheelTable.from_dict({
        "source": source,
        "open": list(open_span) if open_span else None,
        "slots": slots,
        "shake": [list(s) for s in shake],
        "scroll": [list(s) for s in scroll],
        "prism": {"in": list(prism_in) if prism_in else None,
                  "out": list(prism_out) if prism_out else None},
    })


def resolve_table(stored: Any, gobo_ranges: Any = None, prism_ranges: Any = None) -> Optional[GoboWheelTable]:
    """The table a fixture runs on: the profile's stored one, else one read from
    its gobo channel's named ranges, else None (the generic values)."""
    table = GoboWheelTable.from_dict(stored) if stored else None
    if table is not None:
        return table
    return table_from_value_ranges(gobo_ranges, prism_ranges)
