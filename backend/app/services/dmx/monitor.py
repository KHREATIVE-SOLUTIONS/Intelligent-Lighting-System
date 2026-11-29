"""
DMX Output Monitor
==================

What the box is actually sending, universe by universe, and who owns each
channel: the grandMA2 DMX sheet for this app. Read-only. Nothing here writes a
universe, creates one, or changes a value on the wire.

The capture
-----------
``WireCapture.note`` is called by the one place a packet leaves
(``DMXController._put_on_wire``), right after the socket accepted it. So what
it holds is the frame after the grand master, the blackout latch, the strobe
switch, the flash limiter and the watchdog - and only frames that really went
out, including the stage's dark fallback, release zeros and the final
blackout on stop. A frame whose send raised is not recorded.

It is cheap on purpose. A staged frame is immutable ``bytes``, so keeping it is
a reference, not a copy; the counters are a few attribute writes; nothing is
locked. A reader on the event loop may see a frame and a counter from
neighbouring sends, which for a display is harmless.

The channel map
---------------
Built from the fixtures the effects engine has loaded, which ``rig_loader``
has already resolved to one profile mode each. A slot is labelled with the
profile channel's own name where the loader kept one (``channel_labels``),
else from the engine's channel name (pan_fine -> Pan Fine). A fixture owns
``channel_span`` slots from its address (more than it has named channels for,
when the mode has slots the engine does not drive); slots without a name are
still the fixture's and are labelled by their number in the fixture. Slots
past 512 do not exist on the wire: the fixture is flagged ``overflow`` with
how many it lost. Two fixtures on one slot are both reported: the lower
address (then the lower id) owns the cell and the other is listed under
``also``, so a double patch is visible rather than hidden.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional

SLOTS = 512

# A universe that has not been sent this long is not live, whatever its last rate was.
STALE_AFTER_S = 1.0
# The rate is the count over a window at least this long.
RATE_WINDOW_S = 1.0
# Websocket push: at most this many frames a second to one watching client.
PUSH_HZ = 10.0
# With nothing new sent, a client still hears this often, so it sees the rate fall.
IDLE_PUSH_S = 1.0

_ACRONYMS = {"uv": "UV", "cto": "CTO", "ctb": "CTB", "rgb": "RGB", "cmy": "CMY"}


class _Capture:
    __slots__ = ("frame", "count", "sent_at", "window_start", "window_count", "fps")

    def __init__(self, start: float):
        self.frame: bytes = bytes(SLOTS)
        self.count = 0
        self.sent_at = 0.0
        self.window_start = start
        self.window_count = 0
        self.fps = 0.0


class WireCapture:
    """The last frame actually sent on each universe, with a counter and a rate."""

    def __init__(self, clock: Callable[[], float] = time.perf_counter,
                 wall: Callable[[], float] = time.time):
        self._clock = clock
        self._wall = wall
        self._universes: Dict[int, _Capture] = {}

    def note(self, universe: int, frame: bytes) -> None:
        """A packet carrying ``frame`` has just left for ``universe``."""
        entry = self._universes.get(universe)
        now = self._clock()
        if entry is None:
            entry = _Capture(now)
            self._universes[universe] = entry
        entry.frame = frame
        entry.count += 1
        entry.sent_at = self._wall()
        entry.window_count += 1
        elapsed = now - entry.window_start
        if elapsed >= RATE_WINDOW_S:
            entry.fps = entry.window_count / elapsed
            entry.window_count = 0
            entry.window_start = now

    def universes(self) -> List[int]:
        return sorted(self._universes)

    def frame_count(self, universe: int) -> int:
        entry = self._universes.get(universe)
        return entry.count if entry is not None else 0

    def snapshot(self, universe: int) -> Optional[Dict[str, Any]]:
        """The last sent frame and its timing, or None if nothing was ever sent there."""
        entry = self._universes.get(universe)
        if entry is None:
            return None
        frame, count, sent_at, fps = entry.frame, entry.count, entry.sent_at, entry.fps
        age = max(0.0, self._wall() - sent_at)
        live = age <= STALE_AFTER_S
        return {
            "values": list(frame),
            "frame_count": count,
            "fps": round(fps, 2) if live else 0.0,
            "last_send_time": sent_at,
            "age_seconds": round(age, 3),
            "live": live,
        }


# ---------------------------------------------------------------------------
# Channel map
# ---------------------------------------------------------------------------

def attribute_label(key: str) -> str:
    """An engine channel name as an operator reads it: pan_fine -> Pan Fine, red_2 -> Red 2."""
    words = [w for w in str(key).replace("-", "_").split("_") if w]
    if not words:
        return "?"
    return " ".join(_ACRONYMS.get(w.lower(), w[:1].upper() + w[1:]) for w in words)


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def build_channel_map(fixtures: Iterable[Any], universe: int) -> Dict[str, Any]:
    """Who owns each of a universe's 512 channels, from the loaded fixtures.

    Returns ``fixtures`` (one entry each, in address order, with its 1-based
    first and last channel on this universe and an ``overflow`` flag) and
    ``channels`` (512 entries, ``None`` for an unpatched channel, else the
    owning fixture's index into ``fixtures``, its attribute and any other
    fixture also patched there).
    """
    mine = []
    for fixture in fixtures:
        if _as_int(getattr(fixture, "universe", 0), 0) != universe:
            continue
        start = _as_int(getattr(fixture, "dmx_address", 0), 0)
        if not 1 <= start <= SLOTS:
            continue
        mine.append(fixture)
    mine.sort(key=lambda f: (_as_int(f.dmx_address), str(getattr(f, "id", ""))))

    entries: List[Dict[str, Any]] = []
    channels: List[Optional[Dict[str, Any]]] = [None] * SLOTS
    conflicts: List[int] = []

    for index, fixture in enumerate(mine):
        start = _as_int(fixture.dmx_address)
        named = getattr(fixture, "channels", None) or {}
        by_offset: Dict[int, str] = {}
        for key, offset in named.items():
            offset = _as_int(offset, -1)
            if offset >= 0 and offset not in by_offset:
                by_offset[offset] = str(key)
        widest = (max(by_offset) + 1) if by_offset else 1
        span = max(widest, _as_int(getattr(fixture, "channel_span", 0), 0), 1)
        end = start + span - 1
        lost = max(0, end - SLOTS)
        entries.append({
            "index": index,
            "id": str(getattr(fixture, "id", "")),
            "name": str(getattr(fixture, "name", "") or getattr(fixture, "id", "")),
            "fixture_type": str(getattr(fixture, "fixture_type", "") or ""),
            "mode": getattr(fixture, "mode_name", None),
            "profile": getattr(fixture, "profile_name", None),
            "start": start,
            "end": min(end, SLOTS),
            "span": span,
            "overflow": lost > 0,
            "overflow_channels": lost,
        })
        labels = getattr(fixture, "channel_labels", None) or {}
        for offset in range(span):
            channel = start + offset
            if channel > SLOTS:
                break
            key = by_offset.get(offset)
            label = labels.get(offset) if isinstance(labels, dict) else None
            cell = {
                "fixture": index,
                "attribute": label or (attribute_label(key) if key else f"Ch {offset + 1}"),
                "key": key,
                "offset": offset + 1,
            }
            held = channels[channel - 1]
            if held is None:
                channels[channel - 1] = cell
            else:
                held.setdefault("also", []).append(index)
                if channel not in conflicts:
                    conflicts.append(channel)

    return {
        "fixtures": entries,
        "channels": channels,
        "conflicts": sorted(conflicts),
        "patched_channels": sum(1 for c in channels if c is not None),
    }


def patched_universes(fixtures: Iterable[Any]) -> Dict[int, int]:
    """Universe -> how many loaded fixtures start on it."""
    out: Dict[int, int] = {}
    for fixture in fixtures:
        start = _as_int(getattr(fixture, "dmx_address", 0), 0)
        if not 1 <= start <= SLOTS:
            continue
        universe = _as_int(getattr(fixture, "universe", 0), 0)
        out[universe] = out.get(universe, 0) + 1
    return out


# ---------------------------------------------------------------------------
# Websocket push
# ---------------------------------------------------------------------------

def monitor_message(universe: int, snapshot: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    data = {"universe": universe, "sent": snapshot is not None}
    if snapshot is None:
        data.update(values=[0] * SLOTS, frame_count=0, fps=0.0,
                    last_send_time=None, age_seconds=None, live=False)
    else:
        data.update(snapshot)
    return {"type": "dmx_monitor", "data": data}


async def push_monitor_frames(
    send: Callable[[Dict[str, Any]], Awaitable[None]],
    capture: Optional[WireCapture],
    universe: int,
    *,
    hz: float = PUSH_HZ,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
) -> None:
    """Send one client the frames of one universe, at most ``hz`` times a second.

    Runs only while that client is subscribed; nobody watching, nothing runs.
    A tick sends when a new frame has gone out since the last one it sent, and
    otherwise once every ``IDLE_PUSH_S`` so the client sees output stop.
    Paced to a running deadline, so a slow send delays the next tick instead
    of stacking them.
    """
    interval = 1.0 / hz
    last_count: Optional[int] = None
    last_push = -float("inf")
    deadline = clock()
    while True:
        now = clock()
        count = capture.frame_count(universe) if capture is not None else 0
        if count != last_count or now - last_push >= IDLE_PUSH_S:
            snapshot = capture.snapshot(universe) if capture is not None else None
            try:
                await send(monitor_message(universe, snapshot))
            except Exception:
                # The client has gone; its handler cleans up. Stop quietly.
                return
            last_count = count
            last_push = now
        deadline += interval
        delay = deadline - clock()
        if delay < 0:
            deadline = clock()
            delay = interval
        await sleep(delay)
