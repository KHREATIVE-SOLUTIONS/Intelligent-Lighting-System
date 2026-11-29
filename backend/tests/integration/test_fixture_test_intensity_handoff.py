"""
Identify under the venue intensity limit, and back to the show after (backlog #46)
==================================================================================

The fixture test (``POST /rigs/{r}/fixtures/{f}/test``: Identify, colour cycle,
movement, full; and ``/test-all``) lights no brighter than the function walk
does, at the walk's level (the venue intensity limit as a byte). And it takes
the fixture's slots the way a walk that leaves the show on does
(function_walk.ShowOverlay): however it ends, the fixture goes back to what the
show was sending, and a walk or setup check started during or after it never
takes its white for the show.

Everything goes to a recording socket: nothing reaches a network.
"""

import asyncio
from types import SimpleNamespace

from httpx import AsyncClient

from app.main import app
from app.api.endpoints import fixture_test as fixture_test_module
from tests.integration.test_function_walk import (  # noqa: F401 - dmx_state is a fixture
    FakeEngine, _rig, _slots, _start, dmx_state,
)

NOTICE_S = 0.4


def _identify(client, rig_id, fixture_id, test_type="identify"):
    return client.post(f"/api/rigs/{rig_id}/fixtures/{fixture_id}/test", params={"test_type": test_type})


def _active():
    service = fixture_test_module._test_service
    return service.active_tests if service is not None else {}


def _capped_engine(controller, cap):
    engine = FakeEngine(controller.write_universe)
    engine.config = SimpleNamespace(audience_intensity_cap=cap)
    app.state.effects_engine = engine
    return engine


async def _first_write(controller, address=1, count=5):
    for _ in range(40):
        await asyncio.sleep(0.01)
        if any(_slots(controller, address, count)):
            return _slots(controller, address, count)
    raise AssertionError("the test never lit the fixture")


# ---------------------------------------------------------------------------
# The venue intensity limit
# ---------------------------------------------------------------------------


async def test_identify_is_lit_at_the_walks_level(client: AsyncClient, sample_rig_data, dmx_state):
    rig_id, ids = await _rig(client, sample_rig_data)
    _capped_engine(dmx_state, 0.5)
    level = int(round(255 * 0.5))

    assert (await _identify(client, rig_id, ids[0])).status_code == 200
    lit = await _first_write(dmx_state)
    assert lit == [level] * 5, f"Identify ignored the venue intensity limit: {lit}"
    await client.post(f"/api/rigs/{rig_id}/fixtures/{ids[0]}/test/stop")


async def test_colour_cycle_and_test_all_stay_under_the_limit(client: AsyncClient, sample_rig_data, dmx_state):
    rig_id, ids = await _rig(client, sample_rig_data, count=2)
    _capped_engine(dmx_state, 0.4)
    level = int(round(255 * 0.4))

    assert (await _identify(client, rig_id, ids[0], "color_cycle")).status_code == 200
    lit = await _first_write(dmx_state)
    assert lit[0] == level and max(lit) <= level, f"the colour cycle went past the limit: {lit}"
    await client.post(f"/api/rigs/{rig_id}/fixtures/{ids[0]}/test/stop")

    assert (await client.post(f"/api/rigs/{rig_id}/test-all")).status_code == 200
    await _first_write(dmx_state, 21)
    assert _slots(dmx_state, 1, 5) == [level] * 5 and _slots(dmx_state, 21, 5) == [level] * 5
    await client.post(f"/api/rigs/{rig_id}/test-all/stop")


async def test_a_zero_limit_refuses_the_test(client: AsyncClient, sample_rig_data, dmx_state):
    rig_id, ids = await _rig(client, sample_rig_data)
    _capped_engine(dmx_state, 0.0)
    refused = await _identify(client, rig_id, ids[0])
    assert refused.status_code == 409 and "intensity limit" in refused.json()["detail"]
    await asyncio.sleep(0.05)
    assert max(_slots(dmx_state)) == 0 and not _active()


# ---------------------------------------------------------------------------
# Back to the show, as a walk's fixture goes back
# ---------------------------------------------------------------------------

SHOW = 33  # what the show was sending before the test
WHITE = [255] * 5


async def _ended(timeout=2.0):
    for _ in range(int(timeout / 0.02)):
        if not _active():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("the test never ended")


async def test_a_stopped_identify_gives_the_slots_back_to_the_show(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids = await _rig(client, sample_rig_data)
    engine = FakeEngine(dmx_state.write_universe)
    app.state.effects_engine = engine
    dmx_state.get_universe(0).data = [SHOW] * 512

    assert (await _identify(client, rig_id, ids[0])).status_code == 200
    assert await _first_write(dmx_state) == WHITE
    # The show's next frame: everything it says, except the identified fixture.
    engine._dmx_callback(0, [77] * 512)
    data = dmx_state.get_universe(0).data
    assert data[:5] == WHITE and data[20:30] == [77] * 10, "the show painted over the Identify"

    await client.post(f"/api/rigs/{rig_id}/fixtures/{ids[0]}/test/stop")
    assert _slots(dmx_state, 1, 5) == [SHOW] * 5, "the fixture did not go back to the show"
    assert engine._dmx_callback == dmx_state.write_universe, "the show's callback was not put back"
    assert not _active()


async def test_an_identify_that_runs_out_gives_the_slots_back(
    client: AsyncClient, sample_rig_data, dmx_state, monkeypatch
):
    from app.services.fixture_test import fixture_test_service as fts

    monkeypatch.setattr(fts, "IDENTIFY_HOLD_S", 0.1)
    rig_id, ids = await _rig(client, sample_rig_data)
    dmx_state.get_universe(0).data = [SHOW] * 512
    assert (await _identify(client, rig_id, ids[0])).status_code == 200
    await _first_write(dmx_state)
    await _ended()
    assert _slots(dmx_state, 1, 5) == [SHOW] * 5


async def test_a_walk_started_during_an_identify_never_restores_its_white(
    client: AsyncClient, sample_rig_data, dmx_state
):
    """Identify on one light, a dark walk on another: the walk parks the room with no white in it."""
    rig_id, ids = await _rig(client, sample_rig_data, count=2)
    app.state.effects_engine = FakeEngine(dmx_state.write_universe)
    dmx_state.get_universe(0).data = [SHOW] * 512
    assert (await _identify(client, rig_id, ids[1])).status_code == 200
    assert await _first_write(dmx_state, 21) == WHITE

    await _start(client, rig_id, fixture_id=ids[0])
    running = ids[1] in _active()
    await client.post(f"/api/rigs/{rig_id}/fixtures/{ids[1]}/test/stop")
    await client.post(f"/api/rigs/{rig_id}/function-walk/stop")

    assert _slots(dmx_state, 21, 5) == [SHOW] * 5, "the walk put the Identify's white back"
    assert _slots(dmx_state, 1, 5) == [SHOW] * 5
    assert not running, "the Identify kept running under the walk"


async def test_a_walk_started_right_after_an_identify_hands_back_the_show(
    client: AsyncClient, sample_rig_data, dmx_state, monkeypatch
):
    """The walk leaving the show on captures the show's slots, not the Identify's leftovers."""
    from app.services.fixture_test import fixture_test_service as fts

    monkeypatch.setattr(fts, "IDENTIFY_HOLD_S", 0.1)
    rig_id, ids = await _rig(client, sample_rig_data)
    app.state.effects_engine = FakeEngine(dmx_state.write_universe)
    dmx_state.get_universe(0).data = [SHOW] * 512
    assert (await _identify(client, rig_id, ids[0])).status_code == 200
    await _first_write(dmx_state)
    await _ended()

    await _start(client, rig_id, fixture_id=ids[0], others="current")
    await client.post(f"/api/rigs/{rig_id}/function-walk/stop")
    slots = _slots(dmx_state, 1, 5)
    assert slots != WHITE and slots == [SHOW] * 5, f"the walk restored {slots}, not the show"
