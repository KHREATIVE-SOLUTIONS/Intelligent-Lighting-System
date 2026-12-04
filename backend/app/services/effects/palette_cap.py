"""
#71: the palette cap - the rig shows 2 or 3 colours at a time, no more
=====================================================================

Every colour source (the look engine's designed colours and its narrative,
the scheme library, the colour mapper, the live looks, the busking layers,
D11 hits, the ambient hold and idle look, move in black, pixel and LED cells)
ends in a fixture's red/green/blue before the frame is emitted. The cap is
applied there, once, in `EffectsEngine._emit_dmx`, on the fixtures the DMX
frame is rendered from and on the snapshot rows the previs reads, so the
console and the previs show the same colours.

**The rule.** One active rig palette of up to N key colours (N = 2 or 3; the
setting `cap` in `PaletteSettings`, default 3). Each fixture keeps its own
brightness and saturation; only its hue is replaced, by the hue of its
*slot*'s key colour (a whitish key, under `WHITE_KEY_SATURATION`, whitens it):

* slot 0: the beams (and anything the engine gave the beams' colour);
* slot 1: the bed (washes and pars);
* slot 2: the LED bars.

A slot shows key `(slot + turn) % len(keys)`, except that with fewer than 3
keys the bars share the beams' key. A fixture the engine did not give a slot
on this frame (the legacy renderer) takes the slot whose key is nearest its
own hue. White (saturation under `WHITE_SATURATION`) and black are not hues
and pass untouched; so does every dimmer byte, so a fixture at 0 stays at 0.

**When the palette changes.** Only on a section change or a drop (the
governor's section change point), landed on the downbeat: the first frame of
a bar of the locked clock (within `DOWNBEAT_WINDOW` of the bar line). A
colour change point inside a section only *turns* the palette (the slots
swap keys), landed the same way; it never brings in a hue. A new palette
never repeats the last one: if the section asks for the same key hues
(within `SAME_HUE_DEG`), the first scheme from the library made for the
section and tier that differs is taken instead. Without a locked clock there
is no bar grid: a change lands on the analyser's next beat one, or after
`UNLOCKED_WAIT_S`.

**The crossfade.** Over `CROSSFADE_BEATS` (clamped to 0.15-1.0 s) each slot
crosses from the colour it showed to its new key, every fixture of a slot at
the same weight, along the shorter way round the colour wheel. So the old and
new palettes never both show: a frame mid-crossfade still has at most N hues
(one per slot in use), and no frame ever has more.
"""

from __future__ import annotations

import colorsys
import math
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from . import palettes

RGBt = Tuple[float, float, float]

from .palettes import CAP_2, CAP_3, CAP_CHOICES, CAP_OFF, cap_count, parse_cap  # noqa: E402,F401

# Saturation under this is white (or a tint too faint to read as a colour): left alone.
WHITE_SATURATION = 0.04
# A key colour less saturated than this is a white of the palette: it whitens what it is put on.
WHITE_KEY_SATURATION = 0.25
# Two key colours this close on the wheel are one hue (palette identity, the no-repeat rule).
SAME_HUE_DEG = 12.0
# A palette change lands in the first eighth of a bar (half a beat) after the bar line.
DOWNBEAT_WINDOW = 0.125
CROSSFADE_BEATS = 1.0
CROSSFADE_MIN_S, CROSSFADE_MAX_S = 0.15, 1.0
UNLOCKED_WAIT_S = 2.0
SLOTS = 3
BEAMS, BED, BARS = 0, 1, 2

HSV = Tuple[float, float, float]


def hue_distance(a: float, b: float) -> float:
    d = abs(float(a) - float(b)) % 360.0
    return min(d, 360.0 - d)


def _hsv(rgb: Sequence[float]) -> HSV:
    r, g, b = (max(0.0, min(1.0, float(c))) for c in rgb[:3])
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    return (h * 360.0, s, v)


def is_chromatic(rgb: Sequence[float]) -> bool:
    _h, s, v = _hsv(rgb)
    return v > 0.0 and s >= WHITE_SATURATION


@dataclass(frozen=True)
class CapPalette:
    name: str
    label: str
    keys: Tuple[RGBt, ...]            # 1 to N key colours, as given

    def hues(self) -> List[float]:
        return [_hsv(k)[0] for k in self.keys if is_chromatic(k)]

    def same_as(self, other: Optional["CapPalette"]) -> bool:
        """The same palette: the same chromatic hues, each within SAME_HUE_DEG."""
        if other is None:
            return False
        mine, theirs = sorted(self.hues()), sorted(other.hues())
        if len(mine) != len(theirs):
            return False
        return all(any(hue_distance(a, b) <= SAME_HUE_DEG for b in theirs) for a in mine) and \
            all(any(hue_distance(a, b) <= SAME_HUE_DEG for a in mine) for b in theirs)


def distinct_keys(colours: Iterable[Sequence[float]], n: int) -> Tuple[RGBt, ...]:
    """Up to n colours in the order given, dropping one whose hue another already
    has. White keys are kept (an ice blue / white pair) but never as the first."""
    out: List[RGBt] = []
    for c in colours:
        if c is None:
            continue
        rgb = tuple(max(0.0, min(1.0, float(v))) for v in tuple(c)[:3])
        if max(rgb) <= 0.0:
            continue
        if is_chromatic(rgb):
            h = _hsv(rgb)[0]
            if any(is_chromatic(k) and hue_distance(h, _hsv(k)[0]) <= SAME_HUE_DEG for k in out):
                continue
        elif any(not is_chromatic(k) for k in out):
            continue
        out.append(rgb)                                            # type: ignore[arg-type]
        if len(out) >= n:
            break
    if out and not is_chromatic(out[0]) and any(is_chromatic(k) for k in out):
        out.sort(key=lambda k: not is_chromatic(k))
    return tuple(out)


def frame_keys(fixtures: Iterable[Any], n: int, tol: float = 20.0) -> Tuple[RGBt, ...]:
    """The frame's own main colours, for a renderer that names no palette: the
    n most used hues (clustered within `tol` degrees), fully saturated."""
    clusters: List[List[float]] = []            # [hue, count]
    for f in fixtures:
        h, s, v = _hsv((getattr(f, "red", 0.0), getattr(f, "green", 0.0), getattr(f, "blue", 0.0)))
        if v <= 0.0 or s < WHITE_SATURATION:
            continue
        for c in clusters:
            if hue_distance(c[0], h) <= tol:
                c[1] += 1
                break
        else:
            clusters.append([h, 1])
    clusters.sort(key=lambda c: (-c[1], c[0]))
    return tuple(tuple(round(x, 4) for x in colorsys.hsv_to_rgb(h / 360.0, 1.0, 1.0))  # type: ignore[misc]
                 for h, _count in clusters[:n])


def library_palette(section: str, tier: int, n: int, avoid: Optional[CapPalette]) -> CapPalette:
    """The first scheme made for the section and tier whose hues are not `avoid`'s.
    Falls back to the section, the tier and the whole library, in that order."""
    section = str(section or "verse").lower()
    tier = max(palettes.CALM, min(palettes.HIGH, int(tier)))
    schemes = palettes.COLOUR_SCHEMES
    pools = [
        [s for s in schemes if section in s.sections and tier in s.tiers],
        [s for s in schemes if section in s.sections],
        [s for s in schemes if tier in s.tiers],
        list(schemes),
    ]
    for pool in pools:
        for s in pool:
            pal = CapPalette(s.name, s.label, distinct_keys(s.colours, n))
            if not pal.same_as(avoid):
                return pal
    s = schemes[0]
    return CapPalette(s.name, s.label, distinct_keys(s.colours, n))


def hue_match(want: Sequence[float], have: Sequence[float]) -> float:
    """Mean distance (degrees) from each wanted hue to the nearest hue a palette has."""
    if not want or not have:
        return 180.0
    return sum(min(hue_distance(w, h) for h in have) for w in want) / len(want)


def follow_palette(follow_keys: Iterable[Sequence[float]], section: str, tier: int, n: int,
                   avoid: Optional[CapPalette], name: str = "follow",
                   label: str = "followed colours") -> Optional[CapPalette]:
    """#72, follow: the palette a change lands on when another app leads the colours.

    The followed colours themselves (up to n, one per hue), unless they are the
    palette to avoid (the no-repeat rule): then the library scheme whose hues
    sit nearest them, preferring one made for the section and tier. None when
    the followed colours have no hue (white or black only): the change then
    takes its own palette as without a lead. #73: `name` and `label` say which
    source it is (follow: the VJ app; external: a human VJ; manual)."""
    keys = distinct_keys(follow_keys, n)
    pal = CapPalette(name, label, keys)
    want = pal.hues()
    if not want:
        return None
    if not pal.same_as(avoid):
        return pal
    section = str(section or "verse").lower()
    tier = max(palettes.CALM, min(palettes.HIGH, int(tier)))
    schemes = palettes.COLOUR_SCHEMES
    fits = [s for s in schemes if section in s.sections and tier in s.tiers]
    ordered = fits + [s for s in schemes if s not in fits]
    best: Optional[Tuple[float, int, CapPalette]] = None
    for order, s in enumerate(ordered):
        cand = CapPalette(s.name, s.label, distinct_keys(s.colours, n))
        if cand.same_as(avoid) or not cand.hues():
            continue
        # Nearest first; a scheme made for the section wins a tie within a degree.
        score = (round(hue_match(want, cand.hues())), order)
        if best is None or score < best[:2]:
            best = (score[0], score[1], cand)
    return best[2] if best is not None else library_palette(section, tier, n, avoid)


def _blend_hsv(a: HSV, b: HSV, w: float) -> HSV:
    """From a to b at weight w, hue the shorter way round. A white end takes the other's hue."""
    ha, sa, _ = a
    hb, sb, _ = b
    if sa < WHITE_SATURATION:
        ha = hb
    if sb < WHITE_SATURATION:
        hb = ha
    d = ((hb - ha + 180.0) % 360.0) - 180.0
    return ((ha + d * w) % 360.0, sa + (sb - sa) * w, 1.0)


def smoothstep(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3.0 - 2.0 * x)


@dataclass
class _Pending:
    kind: str                      # "section", "drop" or "turn"
    section: str
    tier: int
    keys: Tuple[RGBt, ...] = ()
    name: str = ""
    label: str = ""
    turn: Optional[int] = None
    asked_at: float = 0.0


@dataclass
class CapChange:
    kind: str                      # "first", "section", "drop" or "turn"
    section: str
    palette: str
    keys: Tuple[RGBt, ...]
    turn: int
    time: float
    bars: Optional[float]


@dataclass
class PaletteCap:
    """The active rig palette, its turn and crossfade, and the one rule that applies it."""

    palette: Optional[CapPalette] = None
    turn: int = 0
    n: int = 3
    history: List[CapChange] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.palette = None
        self.turn = 0
        self.pending: Optional[_Pending] = None
        self.fade_from: List[HSV] = []     # each slot's key colour when the crossfade began (v = 1)
        self.fade_start = 0.0
        self.fade_s = 0.0
        self.history = []
        self._beat_seen = -1
        # #72, follow: the colours another app leads with (fresh, 0-1 RGB), set by the
        # engine every frame; None in lead. Read only when a change lands.
        self.follow_keys: Optional[Tuple[RGBt, ...]] = None
        # #73: which source the followed colours are (the palette's name and label),
        # and whether they are the operator's own (manual): held through a section
        # change rather than swapped for a library scheme by the no-repeat rule.
        self.follow_name = "follow"
        self.follow_label = "followed colours"
        self.follow_hold = False

    # --- requests from the engine ---------------------------------------------------

    def request_palette(self, section: str, tier: int, keys: Iterable[Sequence[float]], *,
                        drop: bool, now: float, turn: int = 0, name: str = "", label: str = "",
                        kind: Optional[str] = None) -> None:
        """A section change (or a drop) asks for its palette; it lands on the next downbeat.

        `kind` "idle": the idle look's own colour after a long silence, landed at
        once (silence has no downbeat). "resume": the music's palette back when
        the idle look ends, on the next downbeat. #73 "manual": the operator
        picked a new manual palette, landed on the next downbeat. None is a
        musical palette change, so none is held to the no-repeat rule."""
        self.pending = _Pending(kind=kind or ("drop" if drop else "section"), section=str(section or ""),
                                tier=int(tier), keys=tuple(tuple(k)[:3] for k in keys if k is not None),
                                name=name, label=label, turn=int(turn), asked_at=float(now))

    def request_turn(self, section: str, now: float) -> None:
        """A colour change point inside a section: the slots swap keys, on the next downbeat."""
        if self.pending is not None and self.pending.kind != "turn":
            return                       # the section's palette is still to land; it wins
        self.pending = _Pending(kind="turn", section=str(section or ""), tier=0, asked_at=float(now))

    # --- the frame ------------------------------------------------------------------

    def _slot_key(self, slot: int) -> HSV:
        keys = self.palette.keys if self.palette is not None else ()
        if not keys:
            return (0.0, 0.0, 1.0)
        n = len(keys)
        if slot == BARS and n < 3:
            slot = BEAMS
        return _hsv(keys[(slot + self.turn) % n])[:2] + (1.0,)

    def _targets(self) -> List[HSV]:
        return [self._slot_key(s) for s in range(SLOTS)]

    def _land(self, now: float, bars: Optional[float], beat_s: float) -> None:
        p = self.pending
        self.pending = None
        if p is None:
            return
        first = self.palette is None
        before = self.current_slots(now)       # what each slot shows now, before anything moves
        if p.kind == "turn":
            if first:
                return
            self.turn += 1
            kind = "turn"
        else:
            keys = distinct_keys(p.keys, self.n)
            pal = CapPalette(p.name or "section", p.label or (p.name or "section"), keys) if keys else None
            musical = p.kind in ("section", "drop")
            followed = None
            if self.follow_keys and p.kind != "idle":
                # #72: another app leads the colours. Still only now, on this
                # downbeat, still never the last palette for a musical change
                # (#73: except the operator's own manual palette, which holds).
                followed = follow_palette(self.follow_keys, p.section, p.tier, self.n,
                                          self.palette if musical and not self.follow_hold else None,
                                          name=self.follow_name, label=self.follow_label)
            if followed is not None:
                pal = followed
            elif pal is None or not any(is_chromatic(k) for k in pal.keys) or \
                    (musical and pal.same_as(self.palette)):
                pal = library_palette(p.section, p.tier, self.n, self.palette)
            self.palette = pal
            self.turn = 0 if followed is not None else int(p.turn or 0)
            kind = "first" if first else p.kind
        targets = self._targets()
        if first or not before:
            self.fade_from = list(targets)
            self.fade_s = 0.0
        else:
            self.fade_from = before
            self.fade_start = float(now)
            self.fade_s = max(CROSSFADE_MIN_S, min(CROSSFADE_MAX_S, CROSSFADE_BEATS * float(beat_s or 0.5)))
        self.history.append(CapChange(kind=kind, section=p.section, palette=self.palette.name,
                                      keys=tuple(self.palette.keys), turn=self.turn, time=float(now),
                                      bars=bars))
        if len(self.history) > 64:
            del self.history[0]

    def current_slots(self, now: float) -> List[HSV]:
        """Each slot's key colour as shown at `now` (mid crossfade: the blend)."""
        if self.palette is None:
            return []
        targets = self._targets()
        if self.fade_s <= 0.0 or not self.fade_from:
            return targets
        w = smoothstep((float(now) - self.fade_start) / self.fade_s)
        if w >= 1.0:
            self.fade_s = 0.0
            return targets
        return [_blend_hsv(a, b, w) for a, b in zip(self.fade_from, targets)]

    def crossfading(self, now: float) -> bool:
        return self.fade_s > 0.0 and (float(now) - self.fade_start) < self.fade_s

    def due(self, now: float, bars: Optional[float], beat_number: Optional[int]) -> bool:
        """Is this frame a downbeat a pending change may land on?"""
        p = self.pending
        if p is None:
            return False
        if self.palette is None:
            return p.kind != "turn"            # the first palette: at once
        if p.kind == "idle":
            return True                        # silence has no downbeat
        if bars is not None:
            if not (-1.0e9 < bars < 1.0e9):
                return False
            return (bars % 1.0) < DOWNBEAT_WINDOW
        # No locked clock: no bar grid. The analyser's next beat one, or a bounded wait.
        if beat_number is not None and beat_number != self._beat_seen and beat_number % 4 == 1:
            return True
        return float(now) - p.asked_at >= UNLOCKED_WAIT_S

    def step(self, now: float, bars: Optional[float], beat_s: float,
             beat_number: Optional[int] = None) -> None:
        """Land a pending change if this frame is its downbeat."""
        if self.due(now, bars, beat_number):
            self._land(now, bars, beat_s)
        if beat_number is not None:
            self._beat_seen = beat_number

    def apply(self, fixtures: Iterable[Any], slots: Mapping[str, int], now: float) -> Dict[str, RGBt]:
        """Put every fixture's colour on its slot's key hue, keeping its own brightness and
        whiteness. Returns the fixtures whose colour was rewritten, with the colour now shown."""
        shown = self.current_slots(now)
        if not shown:
            return {}
        target_hues = [h for h, _s, _v in self._targets()]
        out: Dict[str, RGBt] = {}
        for fixture in fixtures:
            rgb = (float(fixture.red), float(fixture.green), float(fixture.blue))
            if not all(math.isfinite(c) for c in rgb):
                continue
            h, s, v = _hsv(rgb)
            if v <= 0.0 or s < WHITE_SATURATION:
                continue
            fid = str(fixture.id)
            slot = slots.get(fid)
            if slot is None or not 0 <= slot < SLOTS:
                slot = min(range(SLOTS), key=lambda k: (hue_distance(h, target_hues[k]), k))
            kh, ks, _ = shown[slot]
            # The key gives the hue; the fixture keeps the saturation it was given.
            # A whitish key (an ice / white pair's white) whitens it in proportion.
            sat = s * min(1.0, ks / WHITE_KEY_SATURATION)
            r, g, b = colorsys.hsv_to_rgb((kh % 360.0) / 360.0, max(0.0, min(1.0, sat)), v)
            fixture.red, fixture.green, fixture.blue = r, g, b
            out[fid] = (r, g, b)
        return out

    def status(self, setting: str, now: float) -> Dict[str, Any]:
        pal = self.palette
        last = self.history[-1] if self.history else None
        return {
            "setting": setting,
            "colours": cap_count(setting),
            "palette": pal.name if pal is not None else None,
            "label": pal.label if pal is not None else None,
            "keys": [list(k) for k in pal.keys] if pal is not None else None,
            "turn": self.turn if pal is not None else None,
            "crossfading": self.crossfading(now),
            "waiting": self.pending.kind if self.pending is not None else None,
            "changes": sum(1 for c in self.history if c.kind != "first"),
            "last_change": None if last is None else {
                "kind": last.kind, "section": last.section, "palette": last.palette,
                "ago_s": round(max(0.0, float(now) - last.time), 2)},
        }
