"""
Every parker ends the fixture tests first (backlog #47)
=======================================================

Backlog #46 made the function walk, setup checks, Find address and the Identify
Lights walkthrough call ``setup_check.stop_fixture_tests()`` before they park
the show. Parked while an Identify is lit, the show they put back afterwards
would carry the Identify's white. These tests start each path while an Identify
is lit, on the same light and on another, and check the room comes back at the
show's level with the show's callback back in place.

Everything goes to a recording socket: nothing reaches a network.
"""

import asyncio

import pytest
from httpx import AsyncClient

from app.main import app
from tests.integration.test_fixture_test_intensity_handoff import (
    SHOW, WHITE, _active, _first_write, _identify,
)
from tests.integration.test_function_walk import (  # noqa: F401 - dmx_state is a fixture
    FakeEngine, _rig, _slots, dmx_state,
)
from tests.integration.test_walk_mode_fix import _fail_colour
from tests.integration.test_walk_mode_fix import _rig as _mode_rig

ADDRESSES = (1, 21)


def _show_on(dmx_state):
    engine = FakeEngine(dmx_state.write_universe)
    app.state.effects_engine = engine
    dmx_state.get_universe(0).data = [SHOW] * 512
    return engine


async def _light_identify(client, dmx_state, rig_id, fixture_id, address):
    assert (await _identify(client, rig_id, fixture_id)).status_code == 200
    lit = await _first_write(dmx_state, address)
    assert max(lit) == 255, f"the Identify never lit: {lit}"
    return _active()[fixture_id]


async def _end_if_still_running(client, rig_id, fixture_id, identify):
    """Was the Identify still lit under the path? If so, end it now, as an operator would.

    Ended inside the park, it hands its slots back to the show; the path's
    release then puts back what it parked, which is where an Identify's white
    would come back. The path's own task may sit in active_tests under the
    same fixture, so look for the Identify's task, and on the same light
    cancel it directly rather than through /test/stop, which would end the path.
    """
    running = not identify.done()
    if running:
        if _active().get(fixture_id) is identify:
            await client.post(f"/api/rigs/{rig_id}/fixtures/{fixture_id}/test/stop")
        else:
            identify.cancel()
            await asyncio.gather(identify, return_exceptions=True)
    return running


def _assert_back_to_the_show(dmx_state, engine, count, what, running):
    for address in ADDRESSES:
        slots = _slots(dmx_state, address, count)
        assert slots == [SHOW] * count, f"{what} put back {slots} at {address}, not the show"
    assert engine._dmx_callback == dmx_state.write_universe, "the show's callback was not put back"
    assert not running, f"the Identify kept running under {what}"
    assert not _active()


# Which light the Identify is on, relative to the one the path works on.
WHERE = pytest.mark.parametrize("identified", [0, 1], ids=["same_light", "other_light"])


@WHERE
async def test_a_setup_check_never_restores_an_identify(
    client: AsyncClient, sample_rig_data, dmx_state, identified
):
    rig_id, ids = await _rig(client, sample_rig_data, count=2)
    engine = _show_on(dmx_state)
    identify = await _light_identify(client, dmx_state, rig_id, ids[identified], ADDRESSES[identified])

    shown = await client.post(f"/api/rigs/{rig_id}/fixtures/{ids[0]}/setup-check/show",
                              json={"check": "flash", "look": "white"})
    assert shown.status_code == 200, shown.text
    running = await _end_if_still_running(client, rig_id, ids[identified], identify)
    await client.post(f"/api/rigs/{rig_id}/setup-check/release")

    _assert_back_to_the_show(dmx_state, engine, len(WHITE), "the setup check", running)


@WHERE
async def test_find_address_never_restores_an_identify(
    client: AsyncClient, sample_rig_data, dmx_state, identified
):
    rig_id, ids, _ = await _mode_rig(client, sample_rig_data, addresses=ADDRESSES)
    await _fail_colour(client, rig_id, ids[0])
    engine = _show_on(dmx_state)
    identify = await _light_identify(client, dmx_state, rig_id, ids[identified], ADDRESSES[identified])

    url = f"/api/rigs/{rig_id}/function-walk/address-find"
    started = await client.post(f"{url}/start", json={"fixture_id": ids[0]})
    assert started.status_code == 200, started.text
    running = await _end_if_still_running(client, rig_id, ids[identified], identify)
    await client.post(f"{url}/stop")

    _assert_back_to_the_show(dmx_state, engine, 7, "Find address", running)


@WHERE
async def test_the_identify_walkthrough_never_restores_an_identify(
    client: AsyncClient, sample_rig_data, dmx_state, identified
):
    rig_id, ids = await _rig(client, sample_rig_data, count=2)
    engine = _show_on(dmx_state)
    identify = await _light_identify(client, dmx_state, rig_id, ids[identified], ADDRESSES[identified])

    started = await client.post(f"/api/rigs/{rig_id}/identify/start")
    assert started.status_code == 200, started.text
    running = await _end_if_still_running(client, rig_id, ids[identified], identify)
    await client.post(f"/api/rigs/{rig_id}/identify/{started.json()['session_id']}/end")

    _assert_back_to_the_show(dmx_state, engine, len(WHITE), "the walkthrough", running)
