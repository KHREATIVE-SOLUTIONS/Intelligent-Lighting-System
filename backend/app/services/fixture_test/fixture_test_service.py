"""
Live Fixture Test Service
==========================

Provides identify, color cycle, movement, and full test sequences
for individual fixtures using actual DMX output.
"""

import asyncio
import logging
from types import SimpleNamespace
from typing import Dict, List, Optional, Any, Tuple

from app.models.fixture import ChannelType
from app.services.dmx.channel_ranges import channel_type_name, resolve_channel_ranges
from app.services.fixture_test.function_walk import ShowOverlay
from app.services.fixture_test.setup_check import output_block_reason

logger = logging.getLogger(__name__)

# How long Identify holds its white.
IDENTIFY_HOLD_S = 3.0
# How often a test's hold re-asks the output guard. A blackout pressed during
# the hold ends the test this soon (the stage has the wire dark already).
HOLD_POLL_S = 0.1
# A test's level with no venue intensity limit.
FULL = 255


def _scaled(value: int, level: int) -> int:
    """``value`` (a full-level byte) under ``level``."""
    return int(round(value * max(0, min(FULL, level)) / FULL))


class OutputBlocked(Exception):
    """The output guard says a test light would be held dark: the test ends, the light handed back to the show."""


class FixtureTestService:
    """Service for running live fixture tests via DMX output."""

    def __init__(self, dmx_controller):
        self.dmx = dmx_controller
        self.active_tests: Dict[int, asyncio.Task] = {}  # rig_fixture_id -> task
        # The tests run_test started (active_tests also holds the walk's and
        # the setup check's tasks, which stop_fixture_tests must not end).
        self._own_tests: Dict[int, asyncio.Task] = {}
        # The walk's hand-off, one for every test this service runs: one, so
        # tests on several fixtures at once never wrap the show's callback
        # inside each other. rig_fixture_id -> the footprint it took.
        self.overlay = ShowOverlay()
        self._taken: Dict[int, Tuple[int, int, int]] = {}

    def _take_slots(self, rig_fixture_id: int, app_state: Any,
                    universe: int, base_address: int, channel_count: int) -> None:
        """Take the fixture's slots off the show, as a walk that leaves the show on does."""
        if app_state is None:
            app_state = SimpleNamespace(dmx_controller=self.dmx, effects_engine=None)
        self.overlay.take(app_state, universe, base_address, channel_count)
        self.overlay.targets[(universe, base_address)] = {}
        self._taken[rig_fixture_id] = (universe, base_address, channel_count)

    def _give_slots_back(self, rig_fixture_id: int) -> None:
        """The fixture's slots back as the show had them; the show's callback back when none is taken."""
        footprint = self._taken.pop(rig_fixture_id, None)
        if footprint is not None:
            self.overlay.give_back(*footprint)
        if not self._taken:
            self.overlay.resume()

    async def stop_fixture_tests(self) -> None:
        """End every test run_test started, each giving its fixture back.

        Called by everything that parks the show (the walk, a setup check,
        Find address, the walkthrough) before it does: parked while a test
        was lit, the show it put back afterwards would have the test's light in it.
        """
        for rig_fixture_id, task in list(self._own_tests.items()):
            if self.active_tests.get(rig_fixture_id) is task:
                self.active_tests.pop(rig_fixture_id, None)
            if not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            # A task cancelled before it began never ran its finally.
            if self._own_tests.get(rig_fixture_id) is task:
                self._own_tests.pop(rig_fixture_id, None)

    def _build_channel_map(self, mode_channels: List[Any]) -> Dict[str, int]:
        """Build a map of channel_type -> 0-indexed DMX offset.

        mode_channels: list of FixtureChannel model instances or dicts.
        """
        coarse: Dict[str, int] = {}
        fine: Dict[str, int] = {}

        for ch in mode_channels:
            if hasattr(ch, "channel_type"):
                ct = ch.channel_type.value if hasattr(ch.channel_type, "value") else ch.channel_type
                offset = ch.channel_number - 1  # Convert 1-indexed to 0-indexed
                is_fine = bool(getattr(ch, "is_fine", False))
            else:
                ct = ch.get("channel_type", "other")
                offset = ch.get("channel_number", 1) - 1
                is_fine = bool(ch.get("is_fine", False))

            # Only pan and tilt have dedicated fine channel types; every other 16-bit
            # channel repeats its coarse type, so a plain assignment would leave the
            # map pointing at the low byte and the fixture dark during an identify.
            target = fine if is_fine else coarse
            if ct not in target or offset < target[ct]:
                target[ct] = offset

        for ct, offset in fine.items():
            coarse.setdefault(ct, offset)
        return coarse

    def _build_open_values(self, mode_channels: List[Any]) -> Dict[str, int]:
        """channel_type -> the DMX value that lets light through without strobing.

        Only for shutter and strobe channels whose profile carries value ranges,
        and only for the channel `_build_channel_map` points that type at. A
        type missing from here is driven on the fixed numbers the tests always
        used: 255 on a shutter, and a strobe channel left alone.
        """
        chosen: Dict[str, Tuple[int, Any]] = {}
        for ch in mode_channels:
            if hasattr(ch, "channel_type"):
                ct = channel_type_name(ch.channel_type)
                offset = ch.channel_number - 1
                is_fine = bool(getattr(ch, "is_fine", False))
                ranges = getattr(ch, "value_ranges", None)
            else:
                ct = channel_type_name(ch.get("channel_type", "other"))
                offset = ch.get("channel_number", 1) - 1
                is_fine = bool(ch.get("is_fine", False))
                ranges = ch.get("value_ranges")
            if is_fine or ct not in ("shutter", "strobe"):
                continue
            if ct not in chosen or offset < chosen[ct][0]:
                chosen[ct] = (offset, ranges)

        open_values: Dict[str, int] = {}
        for ct, (_offset, ranges) in chosen.items():
            resolved = resolve_channel_ranges(ct, ranges)
            if resolved is not None:
                open_values[ct] = resolved.open_byte()
        return open_values

    @staticmethod
    def _open_light(
        values: Dict[int, int], ch_map: Dict[str, int], open_values: Optional[Dict[str, int]]
    ) -> None:
        """Put the shutter and strobe channels where the fixture shows light."""
        known = open_values or {}
        if "shutter" in ch_map:
            values[ch_map["shutter"]] = known.get("shutter", 255)  # Open shutter
        # A strobe channel is only touched when the profile names its resting
        # value: on some pars 0 is "closed", and a test on one shows nothing.
        if "strobe" in ch_map and "strobe" in known:
            values[ch_map["strobe"]] = known["strobe"]

    async def _set_fixture_channel(
        self, universe: int, base_address: int, offset: int, value: int
    ):
        """Set a single channel on the fixture."""
        channel = base_address + offset  # base_address is 1-indexed DMX
        if 1 <= channel <= 512:
            value = max(0, min(255, value))
            # A slot a test has taken: the show's frames carry it too, or
            # the next one would paint over the test.
            target = self.overlay.targets.get((universe, base_address))
            if target is not None:
                target[offset] = value
            await self.dmx.set_channel(universe, channel, value)

    async def _set_fixture_channels(
        self,
        universe: int,
        base_address: int,
        channel_values: Dict[int, int],
    ):
        """Set multiple channels on a fixture. channel_values: {offset: value}."""
        for offset, value in channel_values.items():
            await self._set_fixture_channel(universe, base_address, offset, value)

    async def _zero_fixture(
        self, universe: int, base_address: int, channel_count: int
    ):
        """Zero all channels of a fixture."""
        for offset in range(channel_count):
            await self._set_fixture_channel(universe, base_address, offset, 0)

    async def _hold(self, seconds: float) -> None:
        """Wait out part of a test, re-asking the output guard as it goes.

        The same guard the walk, Find address and the setup checks refuse on
        (setup_check.output_block_reason). Blackout, the grand master at zero
        or the watchdog's fade during the hold raises OutputBlocked, so the
        test ends and its light goes back to the show rather than coming back on when the
        blackout is released.
        """
        loop = asyncio.get_running_loop()
        end = loop.time() + seconds
        while True:
            blocked = output_block_reason(self.dmx)
            if blocked:
                raise OutputBlocked(blocked)
            left = end - loop.time()
            if left <= 0:
                return
            await asyncio.sleep(min(HOLD_POLL_S, left))

    async def identify(
        self,
        universe: int,
        base_address: int,
        ch_map: Dict[str, int],
        channel_count: int,
        open_values: Optional[Dict[str, int]] = None,
        level: int = FULL,
    ):
        """Identify test: white at ``level`` (the venue intensity limit) for IDENTIFY_HOLD_S."""
        values = {}
        for name in ("dimmer", "red", "green", "blue", "white"):
            if name in ch_map:
                values[ch_map[name]] = level
        self._open_light(values, ch_map, open_values)

        await self._set_fixture_channels(universe, base_address, values)
        await self._hold(IDENTIFY_HOLD_S)
        await self._zero_fixture(universe, base_address, channel_count)

    async def color_cycle(
        self,
        universe: int,
        base_address: int,
        ch_map: Dict[str, int],
        channel_count: int,
        open_values: Optional[Dict[str, int]] = None,
        level: int = FULL,
    ):
        """Cycle through colors: R, G, B, Yellow, Magenta, Cyan, White, under ``level``."""
        colors = [
            (255, 0, 0),    # Red
            (0, 255, 0),    # Green
            (0, 0, 255),    # Blue
            (255, 255, 0),  # Yellow
            (255, 0, 255),  # Magenta
            (0, 255, 255),  # Cyan
            (255, 255, 255),  # White
        ]

        # Ensure dimmer and shutter open
        base_values = {}
        if "dimmer" in ch_map:
            base_values[ch_map["dimmer"]] = level
        self._open_light(base_values, ch_map, open_values)

        for r, g, b in colors:
            r, g, b = (_scaled(c, level) for c in (r, g, b))
            values = dict(base_values)
            if "red" in ch_map:
                values[ch_map["red"]] = r
            if "green" in ch_map:
                values[ch_map["green"]] = g
            if "blue" in ch_map:
                values[ch_map["blue"]] = b
            await self._set_fixture_channels(universe, base_address, values)
            await self._hold(1.0)

        await self._zero_fixture(universe, base_address, channel_count)

    async def movement_test(
        self,
        universe: int,
        base_address: int,
        ch_map: Dict[str, int],
        channel_count: int,
        open_values: Optional[Dict[str, int]] = None,
        level: int = FULL,
    ):
        """Movement test: sweep pan 0-255, tilt 0-255, then center; lit under ``level``."""
        # Turn on light first
        base_values = {}
        colour = _scaled(200, level)
        if "dimmer" in ch_map:
            base_values[ch_map["dimmer"]] = level
        if "white" in ch_map:
            base_values[ch_map["white"]] = colour
        elif "red" in ch_map:
            base_values[ch_map["red"]] = colour
            if "green" in ch_map:
                base_values[ch_map["green"]] = colour
            if "blue" in ch_map:
                base_values[ch_map["blue"]] = colour
        self._open_light(base_values, ch_map, open_values)

        await self._set_fixture_channels(universe, base_address, base_values)
        await self._hold(0.5)

        # Pan sweep
        if "pan" in ch_map:
            for val in range(0, 256, 8):
                await self._set_fixture_channel(
                    universe, base_address, ch_map["pan"], val
                )
                await self._hold(0.05)
            # Return to center
            await self._set_fixture_channel(
                universe, base_address, ch_map["pan"], 128
            )
            await self._hold(0.3)

        # Tilt sweep
        if "tilt" in ch_map:
            for val in range(0, 256, 8):
                await self._set_fixture_channel(
                    universe, base_address, ch_map["tilt"], val
                )
                await self._hold(0.05)
            # Return to center
            await self._set_fixture_channel(
                universe, base_address, ch_map["tilt"], 128
            )
            await self._hold(0.3)

        await self._zero_fixture(universe, base_address, channel_count)

    async def _full_test(
        self,
        universe: int,
        base_address: int,
        ch_map: Dict[str, int],
        channel_count: int,
        open_values: Optional[Dict[str, int]] = None,
        level: int = FULL,
    ):
        """Run all tests sequentially."""
        args = (universe, base_address, ch_map, channel_count, open_values, level)
        await self.identify(*args)
        await self._hold(0.5)
        await self.color_cycle(*args)
        await self._hold(0.5)
        await self.movement_test(*args)

    async def run_test(
        self,
        rig_fixture_id: int,
        universe: int,
        base_address: int,
        ch_map: Dict[str, int],
        channel_count: int,
        test_type: str = "identify",
        open_values: Optional[Dict[str, int]] = None,
        *,
        level: int = FULL,
        app_state: Any = None,
    ):
        """Run a test, managing the active test task.

        `open_values` is `_build_open_values` for the fixture's mode: the bytes
        its profile says open the shutter and rest the strobe channel.
        `level` is the brightest the test may light it: the route passes the
        function walk's level (the venue intensity limit, as a byte). The
        shutter and strobe stay at their open values, as in the walk.
        """
        # A second test on this fixture replaces the first, as a second walk
        # replaces the first: stop, then start. The route refuses before this
        # while a walk, Find address, a setup check or the walkthrough holds the
        # output, so this never cancels one of theirs.
        await self.stop_test(rig_fixture_id)

        test_funcs = {
            "identify": self.identify,
            "color_cycle": self.color_cycle,
            "movement": self.movement_test,
            "full": self._full_test,
        }

        func = test_funcs.get(test_type)
        if not func:
            raise ValueError(f"Unknown test type: {test_type}")

        async def _run():
            # The first write is inside this body, never before the task is
            # made: a task a /test/stop cancels before it begins has lit
            # nothing, so it needs no let_task_begin (see setup_check). The
            # take is in here too: a task that never began took nothing.
            try:
                self._take_slots(rig_fixture_id, app_state, universe, base_address, channel_count)
                await func(universe, base_address, ch_map, channel_count, open_values, level)
            except asyncio.CancelledError:
                pass  # stopped: handed back below
            except OutputBlocked as blocked:
                logger.info("Fixture test on %s ended: %s", rig_fixture_id, blocked)
            except Exception:
                logger.exception("Fixture test on %s failed - zeroing the fixture", rig_fixture_id)
            finally:
                # However it ends (done, stopped, blocked or failed), nothing
                # it lit stays on the wire: the slots go back to what the show
                # was sending, by the walk's rule (ShowOverlay.give_back:
                # zeroed when the universe was made for the test).
                try:
                    self._give_slots_back(rig_fixture_id)
                except Exception:
                    logger.exception("Could not give fixture %s back after its test - zeroing it",
                                     rig_fixture_id)
                    try:
                        await self._zero_fixture(universe, base_address, channel_count)
                    except Exception:
                        logger.exception("Could not zero fixture %s after its test", rig_fixture_id)
                finally:
                    if self.active_tests.get(rig_fixture_id) is asyncio.current_task():
                        self.active_tests.pop(rig_fixture_id, None)
                    if self._own_tests.get(rig_fixture_id) is asyncio.current_task():
                        self._own_tests.pop(rig_fixture_id, None)

        task = asyncio.create_task(_run())
        self.active_tests[rig_fixture_id] = task
        self._own_tests[rig_fixture_id] = task

    async def stop_test(self, rig_fixture_id: int):
        """Stop an active test for a fixture."""
        task = self.active_tests.pop(rig_fixture_id, None)
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    async def set_channels(
        self,
        universe: int,
        base_address: int,
        channel_values: Dict[int, int],
    ):
        """Live fader control - set specific channels on a fixture."""
        await self._set_fixture_channels(universe, base_address, channel_values)
