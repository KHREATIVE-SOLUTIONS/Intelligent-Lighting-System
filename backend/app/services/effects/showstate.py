"""
#72: the show-state link with the VJ app
=======================================

The Lighting app publishes what its show is doing - the #71 rig palette, the
energy tier and level, the section, drop and drop anticipation, and the beat
clock - as one small versioned JSON message, about 30 times a second, on the
local WebSocket `/ws/showstate`. The VJ app reads it to match its clips to the
lights. docs/SHOWSTATE_LINK.md has the schema.

**Role.** `lead` (the default): the Lighting app picks its own palette and
energy, and ignores anything sent to it. `follow`: the VJ app sends its own
show-state over the same socket (its playing clip's key colours and its
energy) and the Lighting app leans toward it:

* the #71 palette choice takes the VJ's colours (`palette_cap.follow_palette`)
  when a palette change is due anyway - a section change or a drop, on its
  downbeat, never repeating the last palette, never more than N colours;
* the energy the tiers read moves part of the way toward the VJ's energy
  (`bias_energy`), so the tier keeps its own hysteresis and bar-line changes.

The beat clock stays the local analyser's: nothing received ever moves it.
Nothing received is trusted: a message that is not exactly the schema, or is
older than `STALE_S` by the time it would be used, is ignored.

The role is saved with the palette settings (`palettes.json`).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

SCHEMA_VERSION = 1
# #73 added fields a version 1 reader may ignore (colour_source, energy_source,
# version_minor): the minor version counts those, the version only a breaking change.
SCHEMA_VERSION_MINOR = 1
MESSAGE_TYPE = "showstate"
SOURCE = "lighting"                      # what this app calls itself in `source`
RATE_HZ = 30.0
# A received show-state this old (by the local clock, when it arrived) is no longer followed.
STALE_S = 2.0
# A received message larger than this is refused unread.
MAX_MESSAGE_BYTES = 8192
MAX_KEYS = 8
# How far the tiers' energy moves toward the VJ's: 0 is none, 1 is all the way.
FOLLOW_ENERGY_WEIGHT = 0.5
# A VJ that sends a tier and no level: the level taken for each tier
# (dimmer_auto's tier lines are 0.45 and 0.70 going up, 0.35 and 0.58 going down).
TIER_LEVELS = {"calm": 0.20, "mid": 0.575, "high": 0.85}
TIERS = ("calm", "mid", "high")

ROLE_LEAD, ROLE_FOLLOW = "lead", "follow"
ROLES: Tuple[str, ...] = (ROLE_LEAD, ROLE_FOLLOW)
DEFAULT_ROLE = ROLE_LEAD

RGBt = Tuple[float, float, float]


def parse_role(value: Any) -> str:
    """'lead' or 'follow'. Raises ValueError."""
    role = str(value if isinstance(value, str) else "").strip().lower()
    if role not in ROLES:
        raise ValueError("role must be one of lead, follow")
    return role


# --- the rate -------------------------------------------------------------------------


class Pacer:
    """Sends due at `hz` on a monotonic deadline (a plain sleep drifts on Windows).

    A sender that falls behind skips the frames it missed rather than bursting
    to catch up, so a client never receives more than `hz` messages a second.
    """

    def __init__(self, hz: float = RATE_HZ, clock: Callable[[], float] = time.monotonic) -> None:
        self.period = 1.0 / float(hz)
        self.clock = clock
        self.next_at: Optional[float] = None

    def wait_s(self) -> float:
        """Seconds until the next message is due (0 when it is due now)."""
        if self.next_at is None:
            return 0.0
        return max(0.0, self.next_at - self.clock())

    def due(self) -> bool:
        """Is a message due now? If so, the next deadline is set."""
        now = self.clock()
        if self.next_at is None:
            self.next_at = now + self.period
            return True
        if now < self.next_at:
            return False
        self.next_at += self.period
        if self.next_at <= now:                 # fell behind: skip, never burst
            self.next_at = now + self.period
        return True


# --- the message ------------------------------------------------------------------------


def _finite(value: Any, default: float = 0.0) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def rgb8(rgb: Sequence[float]) -> List[int]:
    """A 0-1 colour as three 0-255 bytes."""
    return [int(round(max(0.0, min(1.0, _finite(c))) * 255.0)) for c in tuple(rgb)[:3]]


def build_message(engine: Any, seq: int = 0) -> Dict[str, Any]:
    """The show-state the engine is in now, as the versioned JSON object of docs/SHOWSTATE_LINK.md."""
    from . import palette_cap

    now = _finite(getattr(engine, "time", 0.0))
    settings = engine.palette_settings
    role = getattr(settings, "role", DEFAULT_ROLE)

    # The #71 rig palette: its key colours as given, the turn, and whether it is crossfading.
    cap = engine.palette_cap
    n = settings.cap_colours
    if n is not None and cap.palette is not None:
        palette = {
            "keys": [rgb8(k) for k in cap.palette.keys],
            "name": cap.palette.name,
            "turn": int(cap.turn),
            "cap": n,
            "crossfading": bool(cap.crossfading(now)),
            "source": "cap",
        }
    else:
        # The cap is off (or has no palette yet): the frame's own main hues.
        fixtures = list(getattr(engine.fixtures, "fixtures", {}).values())
        palette = {
            "keys": [rgb8(k) for k in palette_cap.frame_keys(fixtures, 3)],
            "name": None, "turn": 0, "cap": n, "crossfading": False, "source": "frame",
        }

    # Energy: the local, gain-free reading, never the followed one (the two apps would echo).
    tier = getattr(engine.busk_energy, "tier", None)
    relative = getattr(engine, "_energy_relative", None)
    energy = {
        "tier": TIERS[tier] if tier is not None and 0 <= int(tier) < len(TIERS) else None,
        "tier_index": int(tier) if tier is not None else None,
        "level": round(engine.show_energy(), 4),
        "relative": round(_finite(relative), 4) if relative is not None else None,
    }

    section = str(getattr(engine, "_rebuild_section", None) or "").lower()
    if not section:
        try:
            section = str(engine.section_manager.current_section.value or "").lower()
        except Exception:
            section = ""
    drop = (section == "drop" or now < _finite(getattr(engine, "_drop_hit_until", -999.0), -999.0)
            or now < _finite(getattr(engine, "_rebuild_drop_until", -999.0), -999.0))
    prediction = getattr(getattr(engine, "section_manager", None), "drop_prediction", None)
    coming = bool(getattr(prediction, "pending", False)) and not drop

    period = _finite(getattr(engine, "_clock_period", 0.0))
    beats = _finite(getattr(engine, "_clock_beats", 0.0))
    try:
        bars = _finite(engine._beat_clock_bars())
    except Exception:
        bars = 0.0
    clock = {
        "bpm": round(60.0 / period, 2) if period > 0.0 else None,
        "beat_phase": round(_finite(getattr(engine, "beat_phase", 0.0)) % 1.0, 4),
        "bar_phase": round(_finite(getattr(engine, "bar_phase", 0.0)) % 1.0, 4),
        "beat_count": int(math.floor(beats)),
        "bar_count": int(math.floor(bars)),
        "locked": bool(getattr(engine, "_clock_locked", False)),
    }

    # #73: following is a follow colour source (the VJ app, or a human VJ's output) with
    # a fresh reading; colour_source says which.
    source_following = getattr(engine, "_source_following", None)
    if source_following is not None:
        following = bool(source_following(now))
    else:
        link = getattr(engine, "showstate_link", None)
        following = role == ROLE_FOLLOW and link is not None and link.fresh(now) is not None
    return {
        "type": MESSAGE_TYPE,
        "version": SCHEMA_VERSION,
        "version_minor": SCHEMA_VERSION_MINOR,
        "source": SOURCE,
        "seq": int(seq),
        "t": round(now, 4),
        "role": role,
        "colour_source": str(getattr(settings, "colour_source", "lead")),
        "energy_source": str(getattr(settings, "energy_source", "local")),
        "following": bool(following),
        "palette": palette,
        "energy": energy,
        "section": section or None,
        "drop": bool(drop),
        "drop_anticipation": {
            "coming": coming,
            "confidence": round(_finite(getattr(prediction, "confidence", 0.0)), 3) if coming else 0.0,
            "seconds_to_drop": round(_finite(getattr(prediction, "seconds_to_drop", 0.0)), 3) if coming else None,
        },
        "clock": clock,
    }


# --- what the VJ app sends ---------------------------------------------------------------


@dataclass(frozen=True)
class FollowInput:
    """One accepted show-state from the VJ app."""

    source: str
    keys: Tuple[RGBt, ...]             # 0-1, as sent (0-255) / 255; empty: no colours sent
    level: Optional[float]             # 0-1 energy; from its tier when only a tier came
    tier: Optional[str]
    received_at: float                 # the local clock when it arrived


def _strict_number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{what} must be a number")
    v = float(value)
    if not math.isfinite(v):
        raise ValueError(f"{what} must be finite")
    return v


def parse_incoming(data: Any, now: float) -> FollowInput:
    """Validate a received show-state. Raises ValueError on anything off-schema.

    Required: `type` "showstate", `version` SCHEMA_VERSION, a `source` string
    that is not this app's own, and at least one of `palette.keys` (1 to
    MAX_KEYS colours, each three numbers 0-255) and `energy` (`level` 0-1
    and/or `tier` calm|mid|high). Other fields are allowed and ignored."""
    if not isinstance(data, Mapping):
        raise ValueError("expected a JSON object")
    if data.get("type") != MESSAGE_TYPE:
        raise ValueError("type must be 'showstate'")
    version = data.get("version")
    if isinstance(version, bool) or version != SCHEMA_VERSION:
        raise ValueError(f"version must be {SCHEMA_VERSION}")
    source = data.get("source")
    if not isinstance(source, str) or not source.strip() or len(source) > 64:
        raise ValueError("source must be a short string")
    if source.strip().lower() == SOURCE:
        raise ValueError("a lighting show-state is not followed (an echo of our own)")

    keys: Tuple[RGBt, ...] = ()
    palette = data.get("palette")
    if palette is not None:
        if not isinstance(palette, Mapping):
            raise ValueError("palette must be an object")
        raw = palette.get("keys")
        if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_KEYS:
            raise ValueError(f"palette.keys must be a list of 1 to {MAX_KEYS} colours")
        out = []
        for k in raw:
            if not isinstance(k, list) or len(k) != 3:
                raise ValueError("each key must be [r, g, b]")
            rgb = tuple(_strict_number(c, "a key byte") for c in k)
            if any(c < 0.0 or c > 255.0 for c in rgb):
                raise ValueError("key bytes must be 0-255")
            out.append(tuple(c / 255.0 for c in rgb))
        keys = tuple(out)                                           # type: ignore[assignment]

    level: Optional[float] = None
    tier: Optional[str] = None
    energy = data.get("energy")
    if energy is not None:
        if not isinstance(energy, Mapping):
            raise ValueError("energy must be an object")
        if energy.get("level") is not None:
            level = _strict_number(energy.get("level"), "energy.level")
            if not 0.0 <= level <= 1.0:
                raise ValueError("energy.level must be 0-1")
        if energy.get("tier") is not None:
            tier = str(energy.get("tier")).strip().lower() if isinstance(energy.get("tier"), str) else ""
            if tier not in TIERS:
                raise ValueError("energy.tier must be calm, mid or high")
        if level is None and tier is not None:
            level = TIER_LEVELS[tier]
    if not keys and level is None:
        raise ValueError("nothing to follow: no palette.keys and no energy")
    return FollowInput(source=source.strip(), keys=keys, level=level, tier=tier, received_at=float(now))


class ShowStateLink:
    """The last show-state the VJ app sent, what was refused, and whether it is fresh."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.last: Optional[FollowInput] = None
        self.accepted = 0
        self.refused = 0
        self.ignored_lead = 0
        self.last_error: Optional[str] = None

    def receive(self, data: Any, now: float, role: str, size: int = 0) -> bool:
        """Take a received message (already JSON-decoded). False: ignored or refused."""
        if role != ROLE_FOLLOW:
            self.ignored_lead += 1
            return False
        try:
            if size > MAX_MESSAGE_BYTES:
                raise ValueError(f"message over {MAX_MESSAGE_BYTES} bytes")
            got = parse_incoming(data, now)
        except ValueError as e:
            self.refused += 1
            self.last_error = str(e)[:200]
            return False
        self.last = got
        self.accepted += 1
        return True

    def fresh(self, now: float) -> Optional[FollowInput]:
        """The last accepted show-state, if it arrived within STALE_S (by the local clock)."""
        got = self.last
        if got is None:
            return None
        age = float(now) - got.received_at
        if not (-1.0 <= age <= STALE_S):        # a clock jump backwards past 1 s: stale too
            return None
        return got

    def follow_keys(self, now: float) -> Optional[Tuple[RGBt, ...]]:
        got = self.fresh(now)
        return got.keys if got is not None and got.keys else None

    def follow_level(self, now: float) -> Optional[float]:
        got = self.fresh(now)
        return got.level if got is not None else None

    def status(self, now: float, role: str) -> Dict[str, Any]:
        got = self.last
        fresh = self.fresh(now)
        return {
            "role": role,
            "version": SCHEMA_VERSION,
            "rate_hz": RATE_HZ,
            "following": role == ROLE_FOLLOW and fresh is not None,
            "accepted": self.accepted,
            "refused": self.refused,
            "ignored_lead": self.ignored_lead,
            "last_error": self.last_error,
            "last": None if got is None else {
                "source": got.source,
                "keys": [rgb8(k) for k in got.keys],
                "level": got.level,
                "tier": got.tier,
                "age_s": round(max(0.0, float(now) - got.received_at), 2),
                "fresh": fresh is not None,
            },
        }


def bias_energy(local: float, followed: Optional[float], weight: float = FOLLOW_ENERGY_WEIGHT) -> float:
    """The tiers' energy moved `weight` of the way toward the followed energy (0-1)."""
    local = max(0.0, min(1.0, _finite(local)))
    if followed is None:
        return local
    f = _finite(followed, local)
    w = max(0.0, min(1.0, float(weight)))
    return max(0.0, min(1.0, local + w * (f - local)))
