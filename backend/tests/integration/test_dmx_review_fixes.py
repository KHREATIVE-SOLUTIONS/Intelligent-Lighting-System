"""
DMX Output: Races, Blackout and Bad Input
=========================================

A Connect landing while a Disconnect waited on its thread had its fresh socket
closed underneath it: status said connected while nothing went out. A blackout
left a running test pattern strobing. The rainbow pattern died on its first
frame. A string universe from a WebSocket client took that universe off the wire,
and a blackout with an infinite fade never happened at all.
"""

import asyncio
import heapq
import itertools
import math
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.api.endpoints import dmx as dmx_api
from app.schemas.dmx import ArtNetConfig, DMXBlackoutCommand
from app.services.dmx import dmx_controller as dmx_controller_module
from app.services.dmx.dmx_controller import DMXController
from tests.unit.test_output_stage import worst_flashes_per_second


@pytest.fixture
def controller():
    ctrl = DMXController()
    ctrl.config.ip_address = "127.0.0.1"
    ctrl.config.port = 9  # discard; nothing needs to listen
    ctrl.config.broadcast = False
    return ctrl


def fake_request(**state):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(**state)))


async def test_connect_during_disconnect_keeps_a_live_socket(controller):
    controller.get_universe(0)
    await controller.connect()
    await asyncio.gather(controller.disconnect(), controller.connect())

    try:
        assert controller.is_connected
        assert controller.socket is not None
        before = controller.frames_sent
        await asyncio.sleep(0.3)
        assert controller.frames_sent > before
    finally:
        await controller.disconnect()


async def test_config_change_racing_connect_keeps_output_running(controller):
    controller.get_universe(0)
    await controller.connect()
    await asyncio.gather(
        controller.update_config(ArtNetConfig(ip_address="127.0.0.1", port=9)),
        controller.connect(),
    )
    try:
        assert controller.socket is not None
        before = controller.frames_sent
        await asyncio.sleep(0.3)
        assert controller.frames_sent > before
    finally:
        await controller.disconnect()


async def test_blackout_stops_a_running_test_pattern(controller):
    await controller.run_test_pattern(0, "strobe")
    await asyncio.sleep(0.05)
    await controller.blackout()

    assert controller.test_pattern_task is None
    for _ in range(10):
        assert not any(controller.get_universe(0).data)
        await asyncio.sleep(0.03)


async def test_rainbow_pattern_runs_without_falling_over(controller):
    await controller.run_test_pattern(0, "rainbow")
    await asyncio.sleep(0.1)
    task = controller.test_pattern_task
    assert task is not None and not task.done()
    assert any(controller.get_universe(0).data)
    await controller.stop_test_pattern()


class VirtualClock:
    """Stands in for asyncio.sleep inside the DMX controller, on a clock the test steps.

    `early` wakes every sleeper that much before it asked. asyncio does exactly
    that for real: a timer due within one clock tick counts as due, and on
    Windows a tick is 15.6 ms, so the strobe pattern's chained sleeps all come
    back early and its 0.34 s period shrinks to about 0.31 s.
    """

    def __init__(self, early: float = 0.0):
        self.now = 0.0
        self.early = early
        self._sleepers = []
        self._seq = itertools.count()

    async def sleep(self, delay, result=None):
        future = asyncio.get_running_loop().create_future()
        wake = self.now + max(0.0, delay - self.early)
        heapq.heappush(self._sleepers, (wake, next(self._seq), future))
        await future
        return result

    async def advance_to(self, t, on_wake=None):
        """Wake, in order, everything due by `t`, letting each run to its next sleep."""
        while self._sleepers and self._sleepers[0][0] <= t:
            wake, _, future = heapq.heappop(self._sleepers)
            self.now = wake
            if not future.done():
                future.set_result(None)
            await _let_tasks_run()
            if on_wake is not None:
                on_wake(wake)
        self.now = t


async def _let_tasks_run():
    for _ in range(5):
        await asyncio.sleep(0)


def worst_onsets_in_a_second(onsets):
    """Most rising edges inside any one-second window, starting at any edge."""
    return max((sum(1 for e in onsets if s <= e < s + 1.0 - 1e-9) for s in onsets), default=0)


def _stalled_frames(seconds):
    """40 fps with the sender stalling and catching up: gaps, then frames bunched together."""
    t, times = 0.0, []
    while t < seconds:
        times.append(t)
        n = len(times)
        # Stalls shorter than the pattern's 0.1 s on-time, so no flash is skipped.
        t += 0.06 if n % 17 == 0 else (0.002 if n % 17 < 4 else 0.025)
    return times


@pytest.mark.parametrize("early", [0.0, 0.015625], ids=["on-time", "one-tick-early"])
@pytest.mark.parametrize("frames", ["steady", "stalled"])
async def test_strobe_test_pattern_stays_under_the_show_flash_limit(controller, monkeypatch, early, frames):
    """What reaches the wire from the strobe pattern is at most three flashes a second.

    This used to count on-edges in the request buffer over one wall-clock second,
    with real sleeps. The pattern flashes every 0.34 s, only 7 ms a flash inside
    the limit, and asyncio wakes sleepers up to a clock tick early, so a fourth
    edge landed inside the second whenever the loop was woken often enough. The
    buffer is also not what the room sees: the output stage is. So time is
    virtual here, the timings that broke it are played on purpose, and the
    flashes are counted on what the stage lets out.
    """
    clock = VirtualClock(early)
    proxy = SimpleNamespace(**{name: getattr(asyncio, name) for name in dir(asyncio)
                               if not name.startswith("__")})
    proxy.sleep = clock.sleep
    monkeypatch.setattr(dmx_controller_module, "asyncio", proxy)
    controller.output_stage.set_flash_policy(True, 3.0)

    asked_onsets, last = [], 0

    def note_request(t):
        nonlocal last
        value = controller.universes[0].data[0]
        if value and not last:
            asked_onsets.append(t)
        last = value

    await controller.run_test_pattern(0, "strobe")
    await _let_tasks_run()
    note_request(0.0)

    seconds = 6.0
    times = [n / 40.0 for n in range(int(seconds * 40))] if frames == "steady" else _stalled_frames(seconds)
    sent = []
    try:
        for t in times:
            await clock.advance_to(t, note_request)
            requested = {number: entry.data for number, entry in list(controller.universes.items())}
            staged = controller.output_stage.process(requested, t)
            sent.append(staged[0][0] / 255.0)
    finally:
        await controller.stop_test_pattern()
        # The borrowed universe is handed back after a (virtual) delay.
        await clock.advance_to(clock.now + 1.0)

    assert 0 not in controller.universes
    assert max(sent) == 1.0, "the pattern never lit the rig"
    assert len(asked_onsets) >= 15, "the pattern is not strobing"
    assert worst_flashes_per_second(times, sent) <= 3
    if early == 0.0:
        # Played as written, the pattern itself asks for no more than the limit.
        assert worst_onsets_in_a_second(asked_onsets) <= 3


async def test_a_string_universe_is_stored_as_an_int(controller):
    await controller.set_channel("1", 1, 255)
    assert 1 in controller.universes
    assert "1" not in controller.universes


@pytest.mark.parametrize("universe", [-1, 40000, 1.5, "one", None, True, math.inf])
async def test_a_bad_universe_is_refused(controller, universe):
    with pytest.raises(ValueError):
        await controller.set_channel(universe, 1, 255)
    assert controller.universes == {}


@pytest.mark.parametrize("fade_time", [math.inf, math.nan, 61, -1])
def test_blackout_fade_is_bounded(fade_time):
    with pytest.raises(ValidationError):
        DMXBlackoutCommand(fade_time=fade_time)


async def test_controller_survives_an_unbounded_fade(controller):
    controller.get_universe(0).data = [200] * 512
    await asyncio.wait_for(controller.blackout(fade_time=math.inf), timeout=1.0)
    assert not any(controller.get_universe(0).data)


class FakeEngine:
    def __init__(self):
        self.grand_master = 0.8
        self.blackout_active = False
        self.levels = []

    def set_grand_master(self, level):
        self.grand_master = level
        self.levels.append(level)
        return level

    def blackout(self):
        self.blackout_active = True


async def test_full_blackout_fades_the_engine_instead_of_snapping(controller):
    engine = FakeEngine()
    request = fake_request(dmx_controller=controller, effects_engine=engine)

    await dmx_api.blackout(DMXBlackoutCommand(fade_time=0.2), request)

    assert engine.blackout_active
    fade = engine.levels[:-1]
    assert len(fade) > 2 and fade == sorted(fade, reverse=True) and fade[-1] == 0
    # The operator's master comes back once the latch holds, ready for restore.
    assert engine.grand_master == 0.8


async def test_previs_setup_keeps_the_rigs_net_and_subnet(controller):
    controller.config.net = 2
    controller.config.subnet = 3
    request = fake_request(dmx_controller=controller)

    await dmx_api.configure_for_broadcast(request)
    assert (controller.config.net, controller.config.subnet) == (2, 3)

    await dmx_api.configure_for_unicast(request, target_ip="127.0.0.1")
    assert (controller.config.net, controller.config.subnet) == (2, 3)


async def test_previs_connection_test_ends_on_time_and_is_stoppable(controller):
    request = fake_request(dmx_controller=controller)
    await dmx_api.test_previs_connection(request, duration=0.2)
    task = controller.test_pattern_task
    assert task is not None
    await asyncio.wait_for(task, timeout=1.0)
    assert not any(controller.get_universe(0).data[:12])

    await dmx_api.test_previs_connection(request, duration=5)
    await controller.stop_test_pattern()
    assert controller.test_pattern_task is None


def test_engine_time_survives_a_bad_step():
    from app.services.effects.effects_engine import EffectsEngine

    engine = EffectsEngine()
    engine.update(0.016)
    engine.update(float("nan"))
    engine.update(-5.0)
    engine.update(0.016)
    assert math.isfinite(engine.time) and engine.time >= 0
