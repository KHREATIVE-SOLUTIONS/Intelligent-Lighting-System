"""
Identify follows the function walk's output-safety rules (backlog #45)
=====================================================================

The fixture test's Identify (``POST /rigs/{r}/fixtures/{f}/test``, the fixture
test panel's button and the 3D card's) is refused, as the walk is, while a test
light would be held dark (blackout, the watchdog's fade) and while another test
path holds the output. Its own 3 s hold lets go on stop, on a blackout pressed
during it, and on an error, and never leaves white in the buffer.

Everything goes to a recording socket: nothing reaches a network.
"""

import asyncio
from types import SimpleNamespace

from httpx import AsyncClient

from app.api.endpoints import fixture_test as fixture_test_module
from app.api.endpoints import rig_identify as identify_module
from app.services.fixture_test import fixture_test_service as fts
from app.services.fixture_test.fixture_test_service import FixtureTestService
from app.services.fixture_test.function_walk import walk_runner
from tests.integration.test_function_walk import (  # noqa: F401 - dmx_state is a fixture
    RGB_WASH, _rig, _settle, _slots, _start, dmx_state,
)

LIT = [255, 255, 255, 255, 255]  # dimmer, red, green, blue, white
# Long enough for the hold to notice a change (four of its HOLD_POLL_S), far short of its 3 s.
NOTICE_S = 0.4


def _identify(client, rig_id, fixture_id, test_type="identify"):
    return client.post(f"/api/rigs/{rig_id}/fixtures/{fixture_id}/test", params={"test_type": test_type})


def _active():
    service = fixture_test_module._test_service
    return service.active_tests if service is not None else {}


async def _lit(controller, address=1):
    """Let the test task make its first write."""
    for _ in range(20):
        await asyncio.sleep(0.01)
        if _slots(controller, address, 5) == LIT:
            return True
    return False


# ---------------------------------------------------------------------------
# Refused, as the walk is
# ---------------------------------------------------------------------------


async def test_identify_is_refused_during_a_blackout(client: AsyncClient, sample_rig_data, dmx_state):
    rig_id, ids = await _rig(client, sample_rig_data)
    dmx_state.output_stage.blackout()

    refused = await _identify(client, rig_id, ids[0])
    assert refused.status_code == 409, refused.text
    assert "Blackout is on" in refused.json()["detail"]
    await asyncio.sleep(NOTICE_S)
    assert max(_slots(dmx_state)) == 0, "Identify wrote white under the blackout"
    assert not _active(), "a refused Identify left a test running"


async def test_every_test_type_and_test_all_are_refused_during_a_blackout(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids = await _rig(client, sample_rig_data)
    dmx_state.output_stage.blackout()
    for test_type in ("color_cycle", "movement", "full"):
        refused = await _identify(client, rig_id, ids[0], test_type)
        assert refused.status_code == 409, f"{test_type}: {refused.text}"
    refused = await client.post(f"/api/rigs/{rig_id}/test-all")
    assert refused.status_code == 409 and "Blackout" in refused.json()["detail"]
    assert max(_slots(dmx_state)) == 0 and not _active()


async def test_identify_is_refused_while_the_watchdog_has_faded_the_rig(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids = await _rig(client, sample_rig_data)
    stage = dmx_state.output_stage
    stage.heartbeat()
    dmx_state._transmit_frame(100.0)
    dmx_state._transmit_frame(100.0 + stage.watchdog_seconds * 2)
    assert stage.watchdog_level == 0.0

    refused = await _identify(client, rig_id, ids[0])
    assert refused.status_code == 409, refused.text
    assert "watchdog" in refused.json()["detail"]
    assert not _active()


async def test_identify_is_refused_while_a_walk_holds_the_output(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids = await _rig(client, sample_rig_data, count=2)
    await _start(client, rig_id, fixture_id=ids[0])
    walk_task = walk_runner.current.task

    # On the walked light (whose stop used to cancel the walk) and on another.
    for fixture_id in ids:
        refused = await _identify(client, rig_id, fixture_id)
        assert refused.status_code == 409, refused.text
        assert "function walk" in refused.json()["detail"]

    assert walk_runner.holding(), "a refused Identify ended the walk"
    assert not walk_task.done() and _active().get(ids[0]) is walk_task
    assert max(_slots(dmx_state, 21, 7)) == 0, "Identify lit the other light during the walk"


async def test_identify_is_refused_while_the_walkthrough_runs(client: AsyncClient, sample_rig_data, dmx_state):
    rig_id, ids = await _rig(client, sample_rig_data)
    identify_module._sessions["held"] = SimpleNamespace(released=False, rig_id=rig_id)
    refused = await _identify(client, rig_id, ids[0])
    assert refused.status_code == 409 and "Identify Lights" in refused.json()["detail"]
    identify_module._sessions["held"].released = True
    assert (await _identify(client, rig_id, ids[0])).status_code == 200
    await client.post(f"/api/rigs/{rig_id}/fixtures/{ids[0]}/test/stop")
    assert not _active()


# ---------------------------------------------------------------------------
# Its own hold always lets go
# ---------------------------------------------------------------------------


async def test_stop_during_the_hold_releases_the_light(client: AsyncClient, sample_rig_data, dmx_state):
    rig_id, ids = await _rig(client, sample_rig_data)
    started = await _identify(client, rig_id, ids[0])
    assert started.status_code == 200, started.text
    assert await _lit(dmx_state), "Identify did not light the fixture"

    stopped = await client.post(f"/api/rigs/{rig_id}/fixtures/{ids[0]}/test/stop")
    assert stopped.status_code == 200
    assert max(_slots(dmx_state)) == 0 and not _active()


async def test_a_blackout_during_the_hold_darkens_the_light_and_releases_it(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids = await _rig(client, sample_rig_data)
    assert (await _identify(client, rig_id, ids[0])).status_code == 200
    assert await _lit(dmx_state)
    task = _active()[ids[0]]

    stage = dmx_state.output_stage
    stage.blackout()
    # Dark on the wire at once: the latch is in front of it.
    assert not _settle(dmx_state, 0.05, start=100.0)[:7].any()
    # And let go well before the 3 s are up: the buffer zeroed, nothing held.
    await asyncio.sleep(NOTICE_S)
    assert task.done(), "Identify kept holding through the blackout"
    assert max(_slots(dmx_state)) == 0 and not _active()

    # Released inside what would have been the 3 s, the white does not come back.
    stage.restore()
    assert not _settle(dmx_state, 0.2, start=200.0)[:7].any(), "white came back after the blackout"
    assert fts.HOLD_POLL_S * 4 <= NOTICE_S, "the wait above no longer covers four polls of the hold"


async def test_an_error_during_identify_never_leaves_white_on_the_wire(dmx_state):
    """A write that fails part-way through lighting the fixture: it is zeroed all the same."""
    calls = {"n": 0}
    real = dmx_state.set_channel

    async def flaky(universe, channel, value):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("node went away")
        await real(universe, channel, value)

    dmx_state.set_channel = flaky
    service = FixtureTestService(dmx_state)
    ch_map = service._build_channel_map(RGB_WASH)
    await service.run_test(rig_fixture_id=1, universe=0, base_address=1, ch_map=ch_map,
                           channel_count=len(RGB_WASH), test_type="identify")
    task = service.active_tests[1]
    await asyncio.wait_for(asyncio.shield(task), 1.0)
    assert max(_slots(dmx_state)) == 0, "a failed Identify left light in the buffer"
    assert not service.active_tests


async def test_a_second_identify_on_the_same_light_replaces_the_first(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids = await _rig(client, sample_rig_data)
    assert (await _identify(client, rig_id, ids[0])).status_code == 200
    assert await _lit(dmx_state)
    first = _active()[ids[0]]

    assert (await _identify(client, rig_id, ids[0])).status_code == 200
    second = _active()[ids[0]]
    assert first.done() and second is not first and not second.done()
    assert await _lit(dmx_state), "the second Identify did not light the fixture"
    await client.post(f"/api/rigs/{rig_id}/fixtures/{ids[0]}/test/stop")
    assert max(_slots(dmx_state)) == 0 and not _active()
