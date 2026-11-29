"""
Find address: where is the light that does not answer?
=====================================================

At a new venue a unit often sits at a different start address than the patch
says, so it stays dark through the function walk. Check DMX mode (#39) covers
a wrong mode; this covers a wrong address.

For one fixture this lists the start addresses its footprint could sit at
without overlapping any other patched fixture and without passing 512, most
likely first:

1. one above or one below the patched address (off by one);
2. the patched address with its digits swapped (123 -> 132, 21 -> 12);
3. straight after or straight before the light of the same type patched
   before or after it (a unit addressed as if it were its neighbour's twin);
4. round numbers where units are often left: 1 (the factory address), 101,
   201, ... and 100, 200, ...;
5. on a universe the operator names, the patched address there first;
6. then every other start address that fits, in order.

The operator steps Next and Back. At each candidate the footprint is held at
one steady open look: the walk's own "Intensity: full" (dimmer at the venue
limit, white where it can, shutter open, strobe at rest). Nothing moves or
pulses and nothing steps on a timer, so the only change on the wire is the
operator pressing Next, and that goes through the output stage like every
other write (grand master, blackout and the flash limiter still apply). The
rest of the room is dark while it runs, so the one light that comes on is the
answer.

Release
-------
As the walk: Stop, That one lit, the browser's socket closing, ``/test/stop``
on the fixture, another test taking the wire, and ``IDLE_TIMEOUT_S`` (two
minutes) with no Next, Back or answer all let go of the light and give the
show back. Reading the state is not an answer.

A candidate that does not line up with the lost unit puts some of the look's
bytes on the unit's other channels; on a unit whose strobe sits where the look
has a high byte that could strobe on the unit's own clock, which no limiter can
see. The look's only high bytes are dimmer, colour and shutter-open, and the
operator is there watching it.

    found = candidates(rf, rows, count, other_universe=2)   # read-only
    plan  = plan_move(rf, universe, address, rows)          # read-only
    await address_finder.start(...)                         # takes the wire
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services.fixture_test import function_walk as fw
from app.services.fixture_test.setup_check import ShowSuspension, let_task_begin, stop_fixture_tests
from app.services.fixture_test.walk_mode_fix import address_label, collisions, footprint_label
from app.services.rig.patching_service import fixture_rows

logger = logging.getLogger(__name__)

DMX_SLOTS = 512

KIND_OFF_BY_ONE = "off_by_one"
KIND_SWAPPED = "swapped_digits"
KIND_NEIGHBOUR = "same_type_neighbour"
KIND_ROUND = "round_number"
KIND_OTHER_UNIVERSE = "other_universe"
KIND_FREE = "free"
LIKELY_KINDS = (KIND_OFF_BY_ONE, KIND_SWAPPED, KIND_NEIGHBOUR, KIND_ROUND, KIND_OTHER_UNIVERSE)

ROUND_ADDRESSES = (1, 101, 201, 301, 401, 501, 100, 200, 300, 400, 500)

STATUS_RUNNING = "running"
STATUS_RELEASED = "released"


# ---------------------------------------------------------------------------
# Candidates (pure)
# ---------------------------------------------------------------------------


def _occupied(rf: Any, rows: Sequence[Any]) -> Dict[int, List[Tuple[int, int]]]:
    """universe -> (first, last) slot of every other fixture patched there.

    Read from the same rows the readiness addresses check reads, so a slot it
    calls taken is taken here too. A fixture with no mode counts at the guessed
    footprint the check uses.
    """
    out: Dict[int, List[Tuple[int, int]]] = {}
    for d in fixture_rows(rows):
        if d["id"] == rf.id or not d["dmx_address"]:
            continue
        start = int(d["dmx_address"])
        out.setdefault(int(d["universe"]), []).append(
            (start, start + max(1, int(d["channel_count"] or 1)) - 1))
    return out


def fits(universe: int, address: int, count: int, occupied: Dict[int, List[Tuple[int, int]]]) -> bool:
    """Whether `count` slots from `address` stay inside 1-512 and clear of every other fixture."""
    last = address + count - 1
    if address < 1 or last > DMX_SLOTS:
        return False
    return all(last < first or address > end for first, end in occupied.get(universe, ()))


def swapped_digits(address: int) -> List[int]:
    """The address with its three digits (zero-padded) in every other order, in 1-512."""
    text = f"{int(address):03d}"
    out: List[int] = []
    for perm in itertools.permutations(text):
        value = int("".join(perm))
        if value != address and 1 <= value <= DMX_SLOTS and value not in out:
            out.append(value)
    return sorted(out, key=lambda v: (abs(v - address), v))


def _neighbours(rf: Any, rows: Sequence[Any]) -> List[Tuple[Any, str]]:
    """The fixtures of the same type patched just before and just after this one, in its universe."""
    if getattr(rf, "fixture_id", None) is None:
        return []
    universe, address = int(rf.universe or 0), int(rf.dmx_address or 0)
    same = [r for r in rows if r.id != rf.id and getattr(r, "fixture_id", None) == rf.fixture_id
            and int(r.universe or 0) == universe and r.dmx_address]
    before = [r for r in same if int(r.dmx_address) < address]
    after = [r for r in same if int(r.dmx_address) > address]
    out: List[Tuple[Any, str]] = []
    if before:
        out.append((max(before, key=lambda r: (int(r.dmx_address), r.id)), "before"))
    if after:
        out.append((min(after, key=lambda r: (int(r.dmx_address), r.id)), "after"))
    return out


def _count_of(rf: Any) -> int:
    mode = getattr(rf, "mode", None)
    return max(1, int(mode.channel_count)) if mode is not None else 1


def _name(rf: Any) -> str:
    return rf.name or f"the light at {rf.dmx_address}"


def candidates(rf: Any, rows: Sequence[Any], count: int,
               other_universe: Optional[int] = None) -> List[Dict[str, Any]]:
    """Every start address this footprint fits at, most likely first, each with why.

    On the fixture's own universe its patched address is left out (the walk
    already tried it). On `other_universe`, when given, the patched address
    comes first there. Each address appears once.
    """
    home = int(rf.universe or 0)
    patched = int(rf.dmx_address or 1)
    count = max(1, int(count))
    occupied = _occupied(rf, rows)
    seen = set()
    likely: List[Dict[str, Any]] = []

    def add(into: List[Dict[str, Any]], universe: int, address: int, kind: str, reason: str) -> None:
        key = (universe, address)
        if key in seen or (universe == home and address == patched):
            return
        if not fits(universe, address, count, occupied):
            return
        seen.add(key)
        into.append({
            "universe": universe, "dmx_address": address, "kind": kind,
            "likely": kind in LIKELY_KINDS, "reason": reason,
            "address_label": address_label(universe, address),
            "footprint": footprint_label(universe, address, count),
        })

    def heuristics(universe: int) -> None:
        here = "" if universe == home else f" on universe {universe + 1}"
        add(likely, universe, patched + 1, KIND_OFF_BY_ONE,
            f"One above the patched address {patched}{here}: an off-by-one when it was set.")
        add(likely, universe, patched - 1, KIND_OFF_BY_ONE,
            f"One below the patched address {patched}{here}: an off-by-one when it was set.")
        for value in swapped_digits(patched):
            add(likely, universe, value, KIND_SWAPPED,
                f"The patched address {patched:03d} with its digits swapped ({value:03d}){here}.")
        if universe == home:
            for other, side in _neighbours(rf, rows):
                start, theirs = int(other.dmx_address), _count_of(other)
                add(likely, universe, start + theirs, KIND_NEIGHBOUR,
                    f"Straight after {_name(other)}, the light of the same type patched {side} it.")
                add(likely, universe, start - count, KIND_NEIGHBOUR,
                    f"Straight before {_name(other)}, the light of the same type patched {side} it.")
        for value in ROUND_ADDRESSES:
            reason = ("Address 1, where units come from the factory." if value == 1 else
                      f"A round number ({value}), where units are often left.")
            add(likely, universe, value, KIND_ROUND, reason + here)

    heuristics(home)
    if other_universe is not None and int(other_universe) != home:
        other = int(other_universe)
        add(likely, other, patched, KIND_OTHER_UNIVERSE,
            f"The patched address {patched}, on universe {other + 1} instead of {home + 1}.")
        heuristics(other)

    rest: List[Dict[str, Any]] = []
    universes = [home] + ([int(other_universe)] if other_universe is not None
                          and int(other_universe) != home else [])
    for universe in universes:
        here = "" if universe == home else f" on universe {universe + 1}"
        for address in range(1, DMX_SLOTS - count + 2):
            add(rest, universe, address, KIND_FREE, f"A free address{here}, in order.")
    return likely + rest


def plan_move(rf: Any, universe: int, address: int, rows: Sequence[Any]) -> Dict[str, Any]:
    """Moving this fixture's start to (universe, address): before, after, and the collisions it would make."""
    count = _count_of(rf)
    u0, a0 = int(rf.universe or 0), int(rf.dmx_address or 1)
    clashes = collisions(rf, count, rows, universe=universe, address=address)
    return {
        "fixture_id": rf.id,
        "label": rf.name or f"Light at address {rf.dmx_address}",
        "channel_count": count,
        "before": {"universe": u0, "dmx_address": a0, "address_label": address_label(u0, a0),
                   "footprint": footprint_label(u0, a0, count)},
        "after": {"universe": int(universe), "dmx_address": int(address),
                  "address_label": address_label(universe, address),
                  "footprint": footprint_label(universe, address, count)},
        "collisions": clashes,
        "refused": bool(clashes),
    }


def steady_look(channels: Sequence[Any], ch_map: Dict[str, int], count: int, level: int,
                **policy: Any) -> Optional[Dict[int, int]]:
    """The walk's "Intensity: full" look: steady, open, white where it can be. None if it cannot light."""
    steps, _ = fw.build_steps(channels, ch_map, count, level, **policy)
    full = next((s for s in steps if s.key == "intensity_full"), None)
    if full is None or full.moving:
        return None
    return dict(full.values)


# ---------------------------------------------------------------------------
# The hold
# ---------------------------------------------------------------------------


@dataclass
class Find:
    find_id: str
    rig_id: int
    fixture_id: int
    label: str
    universe: int
    dmx_address: int
    channel_count: int
    values: Dict[int, int]
    candidates: List[Dict[str, Any]]
    index: int = 0
    status: str = STATUS_RUNNING
    released_reason: Optional[str] = None
    last_action: float = field(default_factory=time.monotonic)
    refreshed_at: float = 0.0
    task: Optional[asyncio.Task] = None
    suspension: ShowSuspension = field(default_factory=ShowSuspension)
    # (universe, address) lit right now, or None.
    lit: Optional[Tuple[int, int]] = None
    chosen: Optional[Dict[str, Any]] = None

    @property
    def candidate(self) -> Optional[Dict[str, Any]]:
        if 0 <= self.index < len(self.candidates):
            return self.candidates[self.index]
        return None


class AddressFinder:
    """At most one Find address hold, process-wide, like the walk and the setup check.

    ``service`` is the FixtureTestService: the hold's task is registered in its
    ``active_tests`` under the fixture, so the old ``/test/stop`` releases it.
    """

    def __init__(self):
        self.current: Optional[Find] = None
        self._lock: Optional[asyncio.Lock] = None

    def _guard(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    def get(self, rig_id: Optional[int] = None) -> Optional[Find]:
        find = self.current
        if find is None or (rig_id is not None and find.rig_id != rig_id):
            return None
        return find

    async def start(self, service: Any, app_state: Any, *, rig_id: int, fixture_id: int, label: str,
                    universe: int, dmx_address: int, channel_count: int, values: Dict[int, int],
                    candidates: List[Dict[str, Any]]) -> Find:
        if not candidates:
            raise ValueError("There is no free address this light's channels would fit at.")
        if not values:
            raise ValueError("This light's mode has nothing the finder can turn on.")
        await self.stop(service, reason="taken")
        async with self._guard():
            find = Find(find_id=uuid.uuid4().hex, rig_id=rig_id, fixture_id=fixture_id, label=label,
                        universe=universe, dmx_address=dmx_address, channel_count=channel_count,
                        values=dict(values), candidates=list(candidates))
            self.current = find
            try:
                # Any other test on this fixture would write over the hold.
                await service.stop_test(fixture_id)
                await self._light(service, app_state, find)
            except Exception:
                await self._release_output(service, find, "error")
                self.current = None
                raise
            find.task = asyncio.create_task(self._run(service, find))
            service.active_tests[fixture_id] = find.task
        # Let the task begin, and release a hold a queued /test/stop cancelled unstarted.
        await let_task_begin(find.task, lambda: find.status == STATUS_RUNNING,
                             lambda: self._release_output(service, find, "cancelled"))
        return find

    async def stop(self, service: Any, find_id: Optional[str] = None,
                   reason: str = "stopped") -> Optional[Find]:
        """Light dark, show back. Safe to call when nothing is held."""
        async with self._guard():
            find = self.current
            if find is None or (find_id is not None and find.find_id != find_id):
                return None
            if find.status == STATUS_RUNNING:
                find.status, find.released_reason = STATUS_RELEASED, reason
            await self._cancel_task(find)
            await self._release_output(service, find, reason)
            self.current = None
            return find

    async def move(self, service: Any, app_state: Any, find: Find, delta: int) -> None:
        """Next (+1) or Back (-1). Stays on the first or the last; counts as an answer."""
        async with self._guard():
            self._require_running(find)
            index = max(0, min(len(find.candidates) - 1, find.index + delta))
            find.last_action = time.monotonic()
            if index == find.index:
                return
            await self._dark(service, find)
            find.index = index
            await self._light(service, app_state, find)

    async def lit(self, service: Any, find: Find) -> Dict[str, Any]:
        """"That one lit": the current candidate, and the light let go of."""
        async with self._guard():
            self._require_running(find)
            find.chosen = dict(find.candidate or {})
            find.status, find.released_reason = STATUS_RELEASED, "found"
            await self._cancel_task(find)
            await self._release_output(service, find, "found")
            return find.chosen

    def _require_running(self, find: Find) -> None:
        if self.current is not find or find.status != STATUS_RUNNING or find.lit is None:
            if find.released_reason == "idle":
                raise LookupError("Find address let go of the light after two minutes with no answer. "
                                  "Start it again to carry on.")
            raise LookupError("Find address has stopped. Start it again to carry on.")

    # -- output ----------------------------------------------------------

    async def _light(self, service: Any, app_state: Any, find: Find) -> None:
        """Hold the look on the current candidate. The room is parked dark first."""
        candidate = find.candidate
        if candidate is None:
            return
        universe, address = candidate["universe"], candidate["dmx_address"]
        await stop_fixture_tests(service)
        find.suspension.suspend(app_state, [universe])
        find.lit = (universe, address)
        await service._set_fixture_channels(universe, address, find.values)
        find.refreshed_at = time.monotonic()

    async def _dark(self, service: Any, find: Find) -> None:
        if find.lit is None:
            return
        universe, address = find.lit
        find.lit = None
        await service._zero_fixture(universe, address, find.channel_count)

    async def _release_output(self, service: Any, find: Find, reason: Optional[str]) -> None:
        """Idempotent. The candidate dark, the show back on the wire."""
        if reason is not None and find.status == STATUS_RUNNING:
            find.status, find.released_reason = STATUS_RELEASED, reason
        try:
            await self._dark(service, find)
        except Exception:  # pragma: no cover - the show must still come back
            logger.exception("Find address: could not darken the candidate")
        finally:
            find.suspension.resume()
            if find.task is not None and service.active_tests.get(find.fixture_id) is find.task:
                service.active_tests.pop(find.fixture_id, None)

    async def _cancel_task(self, find: Find) -> None:
        task = find.task
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:  # pragma: no cover - must not block the release
                logger.exception("Find address ended badly")

    async def _run(self, service: Any, find: Find) -> None:
        reason = "error"
        try:
            while True:
                # Read each time, so the walk's knobs (and a test's) apply here too.
                await asyncio.sleep(fw.TICK_S)
                now = time.monotonic()
                if now - find.last_action > fw.IDLE_TIMEOUT_S:
                    logger.info("Find address on rig %s let go after %ss with no answer",
                                find.rig_id, fw.IDLE_TIMEOUT_S)
                    reason = "idle"
                    return
                # The same steady look again, in case another writer touched the slots.
                if find.lit is not None and now - find.refreshed_at >= fw.REFRESH_S:
                    await service._set_fixture_channels(find.lit[0], find.lit[1], find.values)
                    find.refreshed_at = now
        except asyncio.CancelledError:
            reason = "cancelled"
            raise
        except Exception:
            logger.exception("Find address failed - giving the show back")
        finally:
            await self._release_output(service, find, reason)

    # -- what the dialog shows -------------------------------------------

    def state(self, find: Optional[Find]) -> Optional[Dict[str, Any]]:
        if find is None:
            return None
        likely = sum(1 for c in find.candidates if c["likely"])
        holding = find.status == STATUS_RUNNING and find.lit is not None
        idle_left = max(0.0, fw.IDLE_TIMEOUT_S - (time.monotonic() - find.last_action))
        return {
            "find_id": find.find_id,
            "rig_id": find.rig_id,
            "fixture_id": find.fixture_id,
            "label": find.label,
            "status": find.status,
            "released_reason": find.released_reason,
            "holding": holding,
            "patched": {"universe": find.universe, "dmx_address": find.dmx_address,
                        "address_label": address_label(find.universe, find.dmx_address),
                        "footprint": footprint_label(find.universe, find.dmx_address, find.channel_count)},
            "channel_count": find.channel_count,
            "index": find.index,
            "count": len(find.candidates),
            "likely_count": likely,
            "candidate": dict(find.candidate) if find.candidate else None,
            "chosen": dict(find.chosen) if find.chosen else None,
            "idle_timeout_s": fw.IDLE_TIMEOUT_S,
            "idle_seconds_left": round(idle_left, 1) if holding else None,
        }


address_finder = AddressFinder()
