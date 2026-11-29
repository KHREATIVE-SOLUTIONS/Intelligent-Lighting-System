"""
Fixture Function Walk
=====================

A walk steps one fixture (or a group, in turn) through every function its
patched DMX mode has, and the operator says Pass, Fail or Skip to each. For
that to be worth having:

- the steps come from the profile and the patched mode, and a function the
  mode does not have is not a step;
- every value reaches the wire through the output stage (grand master and
  blackout still win), and the strobe step never flashes faster than the
  flash limit;
- the fixture goes back to the show however the walk ends: stopped, finished,
  socket closed, /test/stop, or two minutes with no answer;
- what the operator answered is kept with the patch it was about, and
  readiness warns about a fixture with a failed function.

No socket is opened: the controller is given a recorder and its transmitter
is stepped by hand.
"""

import asyncio

import numpy as np
import pytest
from httpx import AsyncClient

from app.api.endpoints import function_walk as walk_endpoints
from app.main import app
from app.services.dmx.dmx_controller import DMXController
from app.services.fixture_test import function_walk as fw
from app.services.fixture_test.fixture_test_service import FixtureTestService
from app.services.fixture_test.function_walk import walk_runner
from app.services.fixture_test.setup_check import setup_hold

WALK_PATHS = [
    ("POST", "/api/rigs/1/function-walk/start"),
    ("GET", "/api/rigs/1/function-walk"),
    ("POST", "/api/rigs/1/function-walk/mark"),
    ("POST", "/api/rigs/1/function-walk/back"),
    ("POST", "/api/rigs/1/function-walk/next"),
    ("POST", "/api/rigs/1/function-walk/stop"),
    ("GET", "/api/rigs/1/function-walk/results"),
    ("GET", "/api/rigs/1/function-walk/summary"),
    ("GET", "/api/rigs/1/function-walk/summary.csv"),
    ("GET", "/api/rigs/1/function-walk/mode-check/{fixture_id}"),
    ("POST", "/api/rigs/1/function-walk/mode-check/{fixture_id}/apply"),
    ("POST", "/api/rigs/1/function-walk/mode-check/undo"),
    ("POST", "/api/rigs/1/function-walk/address-find/start"),
    ("GET", "/api/rigs/1/function-walk/address-find"),
    ("POST", "/api/rigs/1/function-walk/address-find/next"),
    ("POST", "/api/rigs/1/function-walk/address-find/back"),
    ("POST", "/api/rigs/1/function-walk/address-find/stop"),
    ("POST", "/api/rigs/1/function-walk/address-find/lit"),
    ("POST", "/api/rigs/1/function-walk/address-find/{fixture_id}/apply"),
    ("POST", "/api/rigs/1/function-walk/address-find/undo"),
]


# ---------------------------------------------------------------------------
# Profiles
# ---------------------------------------------------------------------------

def ch(number, ctype, **extra):
    return {"channel_number": number, "channel_type": ctype, "name": ctype.title(), **extra}


RGB_WASH = [
    ch(1, "dimmer"), ch(2, "red"), ch(3, "green"), ch(4, "blue"), ch(5, "white"),
    ch(6, "strobe", value_ranges=[
        {"name": "No strobe", "min_value": 0, "max_value": 9},
        {"name": "Strobe 1Hz-20Hz", "min_value": 10, "max_value": 255},
    ]),
    ch(7, "zoom"),
]

SPOT = [
    ch(1, "pan"), ch(2, "pan_fine", is_fine=True), ch(3, "tilt"), ch(4, "tilt_fine", is_fine=True),
    ch(5, "dimmer"),
    ch(6, "shutter", value_ranges=[
        {"name": "Closed", "min_value": 0, "max_value": 9},
        {"name": "Open", "min_value": 10, "max_value": 19},
        {"name": "Strobe slow-fast", "min_value": 20, "max_value": 255},
    ]),
    ch(7, "color_wheel", value_ranges=[
        {"name": "Open", "min_value": 0, "max_value": 9},
        {"name": "Red", "min_value": 10, "max_value": 19},
        {"name": "Blue", "min_value": 20, "max_value": 29},
        {"name": "Rotation CW", "min_value": 128, "max_value": 255},
    ]),
    ch(8, "gobo", value_ranges=[
        {"name": "Open", "min_value": 0, "max_value": 9},
        {"name": "Gobo 1", "min_value": 10, "max_value": 19},
        {"name": "Gobo 2", "min_value": 20, "max_value": 29},
        {"name": "Gobo shake", "min_value": 64, "max_value": 127},
    ]),
    ch(9, "focus"),
]

DIMMER_ONLY = [ch(1, "dimmer")]


def steps_for(channels, count=None, level=255, **policy):
    service = FixtureTestService(None)
    ch_map = service._build_channel_map(channels)
    return fw.build_steps(channels, ch_map, count or len(channels), level, **policy)


def profile(model, channels, fixture_type="wash"):
    return {
        "manufacturer": "Walk Test", "model": model, "fixture_type": fixture_type,
        "modes": [{"name": f"{len(channels)}ch", "channel_count": len(channels), "channels": channels}],
    }


# ---------------------------------------------------------------------------
# Test rig
# ---------------------------------------------------------------------------

class Recorder:
    def __init__(self):
        self.packets = []

    def sendto(self, packet, target):
        universe = packet[14] | (packet[15] << 8)
        self.packets.append((universe, np.frombuffer(bytes(packet[18:]), dtype=np.uint8)))

    def last(self, universe=0):
        return [data for u, data in self.packets if u == universe][-1]

    def close(self):
        pass


class FakeEngine:
    def __init__(self, callback):
        self._dmx_callback = callback

    def set_dmx_callback(self, callback):
        self._dmx_callback = callback


def _reset_runner():
    walk = walk_runner.current
    if walk is not None and walk.task is not None and not walk.task.done():
        walk.task.cancel()
    walk_runner.current = None
    walk_runner._lock = None
    from app.services.fixture_test.walk_address_find import address_finder
    find = address_finder.current
    if find is not None and find.task is not None and not find.task.done():
        find.task.cancel()
    address_finder.current = None
    address_finder._lock = None


@pytest.fixture
def dmx_state():
    from app.api.endpoints import fixture_test as fixture_test_module
    from app.api.endpoints import rig_identify as identify_module

    controller = DMXController()
    controller.config.ip_address = "127.0.0.1"
    controller.config.broadcast = False
    controller.socket = Recorder()
    controller.is_connected = True
    controller.output_stage.set_flash_policy(True, 3.0)

    previous_dmx = getattr(app.state, "dmx_controller", None)
    previous_engine = getattr(app.state, "effects_engine", None)
    previous_service = fixture_test_module._test_service
    app.state.dmx_controller = controller
    app.state.effects_engine = None
    fixture_test_module._test_service = None
    identify_module._sessions.clear()
    setup_hold.current = None
    setup_hold._lock = None
    _reset_runner()

    yield controller

    _reset_runner()
    hold = setup_hold.current
    if hold is not None and hold.task is not None and not hold.task.done():
        hold.task.cancel()
    setup_hold.current = None
    setup_hold._lock = None
    identify_module._sessions.clear()
    controller.is_connected = False
    fixture_test_module._test_service = previous_service
    if previous_dmx is None:
        delattr(app.state, "dmx_controller")
    else:
        app.state.dmx_controller = previous_dmx
    if previous_engine is None:
        if hasattr(app.state, "effects_engine"):
            delattr(app.state, "effects_engine")
    else:
        app.state.effects_engine = previous_engine


async def _rig(client, sample_rig_data, channels=RGB_WASH, count=1, group=None, model="Wash"):
    rig = await client.post("/api/rigs/", json=sample_rig_data)
    assert rig.status_code == 201, rig.text
    rig_id = rig.json()["id"]
    made = await client.post("/api/fixtures/", json=profile(model, channels))
    assert made.status_code in (200, 201), made.text
    body = made.json()
    ids = []
    for index in range(count):
        added = await client.post(f"/api/rigs/{rig_id}/fixtures", json={
            "fixture_id": body["id"], "mode_id": body["modes"][0]["id"],
            "name": f"{model} {index + 1}", "universe": 0, "dmx_address": 1 + index * 20,
            "group_name": group,
        })
        assert added.status_code == 201, added.text
        ids.append(added.json()["id"])
    return rig_id, ids


async def _start(client, rig_id, **body):
    response = await client.post(f"/api/rigs/{rig_id}/function-walk/start", json=body)
    assert response.status_code == 200, response.text
    return response.json()["walk"]


async def _goto(client, rig_id, key):
    state = (await client.get(f"/api/rigs/{rig_id}/function-walk")).json()["walk"]
    for _ in range(40):
        if state["step"] and state["step"]["key"] == key:
            return state
        state = (await client.post(f"/api/rigs/{rig_id}/function-walk/next")).json()["walk"]
    raise AssertionError(f"never reached step {key}")


def _slots(controller, address=1, count=10, universe=0):
    return list(controller.get_universe(universe).data[address - 1:address - 1 + count])


def _settle(controller, seconds=1.0, fps=40, start=100.0):
    now = start
    for _ in range(int(seconds * fps)):
        controller._transmit_frame(now)
        now += 1.0 / fps
    return controller.socket.last()


# ---------------------------------------------------------------------------
# Steps come from the patched mode
# ---------------------------------------------------------------------------


def test_an_rgb_wash_walks_intensity_each_colour_its_strobe_and_zoom():
    steps, left_out = steps_for(RGB_WASH, strobe_allowed=True, flash_limit_hz=3.0)
    assert [s.key for s in steps] == [
        "intensity_full", "intensity_low", "colour_red", "colour_green", "colour_blue",
        "colour_white", "strobe", "zoom"]
    assert left_out == []
    by_key = {s.key: s for s in steps}
    # Red alone: one emitter lit, the dimmer up.
    assert [by_key["colour_red"].values[i] for i in range(5)] == [255, 255, 0, 0, 0]
    assert "red" in by_key["colour_red"].expect
    low = by_key["intensity_low"].values
    assert 0 < low[0] < 128, "the low step is not low"
    # The strobe channel rests at "No strobe" in every other step.
    assert all(s.values[5] == 0 for s in steps if s.key != "strobe")
    # Zoom moves; colours do not.
    assert by_key["zoom"].moving and not by_key["colour_red"].moving
    assert by_key["zoom"].values_at(0)[6] != by_key["zoom"].values_at(2.0)[6]


def test_a_colour_wheel_spot_walks_named_slots_gobos_shutter_movement_and_focus():
    steps, left_out = steps_for(SPOT, strobe_allowed=True, flash_limit_hz=3.0)
    keys = [s.key for s in steps]
    assert keys == [
        "intensity_full", "intensity_low", "colour_wheel_1", "colour_wheel_2", "colour_wheel_3",
        "shutter", "strobe", "pan_sweep", "tilt_sweep", "gobo_1", "gobo_2", "focus"]
    by_key = {s.key: s for s in steps}
    # No RGB step on a wheel fixture, and no step for the wheel's rotation range.
    assert not any(k.startswith("colour_red") for k in keys)
    assert by_key["colour_wheel_2"].title == "Colour wheel: Red"
    assert by_key["colour_wheel_2"].values[6] == 14
    assert by_key["gobo_2"].values[7] == 24
    # Every step has the shutter open (not strobing) unless it is the shutter or strobe step.
    assert all(s.values[5] == 14 for s in steps)
    # Pan and tilt rest at the middle of their travel and the sweep is gentle.
    assert by_key["intensity_full"].values[0] == 128 and by_key["intensity_full"].values[2] == 128
    pan = [by_key["pan_sweep"].values_at(t / 20)[0] for t in range(0, 400)]
    assert 128 - fw.PAN_SWEEP_AMPLITUDE <= min(pan) < 128 < max(pan) <= 128 + fw.PAN_SWEEP_AMPLITUDE
    assert max(abs(a - b) for a, b in zip(pan, pan[1:])) <= 2, "the pan sweep jumps"
    # The shutter step closes and opens; the strobe step (an unrated strobe) pulses the dimmer.
    assert {by_key["shutter"].values_at(t)[5] for t in (0.5, 2.5)} == {14, 0}
    assert by_key["strobe"].title == "Strobe (slow pulse)"
    assert {by_key["strobe"].values_at(t)[4] for t in (0.2, 0.7)} == {255, 0}
    assert left_out == []


def test_a_dimmer_only_fixture_walks_intensity_only():
    steps, left_out = steps_for(DIMMER_ONLY)
    assert [s.key for s in steps] == ["intensity_full", "intensity_low"]
    assert steps[0].values == {0: 255} and steps[1].values[0] < 255


def test_a_mode_with_nothing_to_light_has_no_steps_and_says_why():
    steps, left_out = steps_for([])
    assert steps == [] and "no DMX mode" in left_out[0]["reason"]
    steps, left_out = steps_for([ch(1, "pan"), ch(2, "tilt")])
    assert steps == [] and "cannot turn it on" in left_out[0]["reason"]


def test_strobes_switched_off_leave_the_strobe_step_out():
    steps, left_out = steps_for(RGB_WASH, strobe_allowed=False, flash_limit_hz=3.0)
    assert "strobe" not in [s.key for s in steps]
    assert left_out[0]["function"] == "strobe" and "switched off" in left_out[0]["reason"]
    steps, left_out = steps_for(RGB_WASH, strobe_allowed=True, flash_limit_hz=0.0)
    assert "strobe" not in [s.key for s in steps] and "zero" in left_out[0]["reason"]


def test_the_strobe_step_never_asks_for_more_than_the_flash_limit():
    # Rated 1-20 Hz: held at its slowest byte when 1 Hz fits under the limit.
    steps, _ = steps_for(RGB_WASH, strobe_allowed=True, flash_limit_hz=3.0)
    strobe = next(s for s in steps if s.key == "strobe")
    assert strobe.values[5] == 10 and not strobe.moving
    # A limit under its slowest rate: the fixture's own strobe is not used.
    steps, _ = steps_for(RGB_WASH, strobe_allowed=True, flash_limit_hz=0.5)
    strobe = next(s for s in steps if s.key == "strobe")
    assert strobe.values[5] == 0, "the fixture's own strobe was asked for faster than the limit"
    [pulse] = strobe.motions
    assert pulse.period >= 1 / 0.5


# ---------------------------------------------------------------------------
# Reachable, operator only
# ---------------------------------------------------------------------------


def test_the_walk_routes_are_registered():
    registered = {route.path for route in app.routes}
    for _, path in WALK_PATHS:
        assert path.replace("/rigs/1", "/rigs/{rig_id}") in registered
    assert "/ws/function-walk/{rig_id}" in registered
    assert "/ws/function-walk/{rig_id}/address-find" in registered


@pytest.mark.parametrize("method,path", WALK_PATHS)
async def test_walk_routes_require_an_operator(unauthenticated_client: AsyncClient, method, path):
    response = await unauthenticated_client.request(method, path, json={})
    assert response.status_code == 401, f"{method} {path} answered {response.status_code}"


# ---------------------------------------------------------------------------
# Output: through the stage, one fixture
# ---------------------------------------------------------------------------


async def test_every_step_reaches_the_wire_through_the_output_stage(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids = await _rig(client, sample_rig_data, count=2)
    walk = await _start(client, rig_id, fixture_id=ids[0])
    assert walk["step"]["key"] == "intensity_full" and walk["total_steps"] == 8
    assert walk["step"]["expect"]

    frame = _settle(dmx_state)
    assert list(frame[:5]) == [255, 255, 255, 255, 255]
    assert not frame[20:30].any(), "the other fixture lit as well"

    dmx_state.output_stage.set_master(0.5)
    assert _settle(dmx_state, start=200.0)[0] == 127, "the walk is not under the grand master"
    dmx_state.output_stage.set_master(1.0)

    walk = (await client.post(f"/api/rigs/{rig_id}/function-walk/mark", json={"result": "pass"})).json()["walk"]
    assert walk["step"]["key"] == "intensity_low"
    walk = (await client.post(f"/api/rigs/{rig_id}/function-walk/mark", json={"result": "pass"})).json()["walk"]
    assert walk["step"]["key"] == "colour_red"
    frame = _settle(dmx_state, start=300.0)
    assert list(frame[:5]) == [255, 255, 0, 0, 0]

    dmx_state.output_stage.blackout()
    assert not _settle(dmx_state, 0.1, start=400.0)[:10].any(), "the walk lit through a blackout"
    state = (await client.get(f"/api/rigs/{rig_id}/function-walk")).json()
    assert "lackout" in state["output_blocked_reason"]


async def test_a_blackout_refuses_to_start_a_walk(client: AsyncClient, sample_rig_data, dmx_state):
    rig_id, ids = await _rig(client, sample_rig_data)
    dmx_state.output_stage.blackout()
    refused = await client.post(f"/api/rigs/{rig_id}/function-walk/start", json={"fixture_id": ids[0]})
    assert refused.status_code == 409 and "lackout" in refused.json()["detail"]
    assert walk_runner.current is None


async def test_the_strobe_step_on_the_wire_stays_under_the_flash_limit(
    client: AsyncClient, sample_rig_data, dmx_state
):
    """An unrated strobe is pulsed in software. Stepped by hand on the walk's
    own clock, the wire may not flash more often than the limit allows."""
    dmx_state.output_stage.set_flash_policy(True, 2.0)
    rig_id, ids = await _rig(client, sample_rig_data, channels=SPOT, model="Spot")
    await _start(client, rig_id, fixture_id=ids[0])
    await _goto(client, rig_id, "strobe")
    walk = walk_runner.current
    from app.api.endpoints import fixture_test as fixture_test_module
    service = fixture_test_module._test_service

    fps, seconds = 40, 6.0
    dimmer = []
    for i in range(int(seconds * fps)):
        t = i / fps
        await walk_runner._write(service, walk, now=walk.step_started + t)
        dmx_state._transmit_frame(1000.0 + t)
        dimmer.append(int(dmx_state.socket.last()[4]))
    rises = sum(1 for a, b in zip(dimmer, dimmer[1:]) if b - a > 0.18 * 255)
    assert rises >= 3, "the strobe step did not flash at all"
    assert rises <= int(dmx_state.output_stage.flash_limit_hz * seconds) + 1
    assert rises <= int(fw.PULSE_MAX_HZ * seconds) + 1


# ---------------------------------------------------------------------------
# The fixture always goes back
# ---------------------------------------------------------------------------


async def test_stop_gives_the_fixture_and_the_room_back(client: AsyncClient, sample_rig_data, dmx_state):
    rig_id, ids = await _rig(client, sample_rig_data)
    engine = FakeEngine(dmx_state.write_universe)
    app.state.effects_engine = engine
    house = dmx_state.get_universe(0)
    house.set_channel(401, 200)
    house.set_channel(1, 90)

    await _start(client, rig_id, fixture_id=ids[0])
    assert engine._dmx_callback is None, "dark mode left the show repainting over the walk"
    assert _slots(dmx_state)[0] == 255 and dmx_state.get_universe(0).data[400] == 0

    stopped = (await client.post(f"/api/rigs/{rig_id}/function-walk/stop")).json()
    assert stopped["stopped"] is True and stopped["walk"] is None
    assert stopped["summary"]["status"] == "released"
    assert engine._dmx_callback == dmx_state.write_universe
    assert dmx_state.get_universe(0).data[400] == 200 and dmx_state.get_universe(0).data[0] == 90
    again = (await client.post(f"/api/rigs/{rig_id}/function-walk/stop")).json()
    assert again["stopped"] is False


async def test_keeping_the_rest_of_the_show_overlays_only_the_walked_fixture(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids = await _rig(client, sample_rig_data, count=2)
    engine = FakeEngine(dmx_state.write_universe)
    app.state.effects_engine = engine
    dmx_state.get_universe(0).data = [33] * 512

    walk = await _start(client, rig_id, fixture_id=ids[0], others="current")
    assert walk["others"] == "current"
    assert engine._dmx_callback is not None and engine._dmx_callback != dmx_state.write_universe
    # The show's next frame: everything it says, except the walked fixture.
    engine._dmx_callback(0, [77] * 512)
    data = dmx_state.get_universe(0).data
    assert data[:5] == [255] * 5 and data[20:30] == [77] * 10 and data[400] == 77

    dmx_state.output_stage.set_master(0.5)
    assert _settle(dmx_state)[0] == 127, "the overlay is not under the grand master"

    await client.post(f"/api/rigs/{rig_id}/function-walk/stop")
    assert engine._dmx_callback == dmx_state.write_universe
    assert dmx_state.get_universe(0).data[:7] == [33] * 7, "the fixture's own levels were not put back"


async def test_old_test_stop_route_releases_a_walk(client: AsyncClient, sample_rig_data, dmx_state):
    rig_id, ids = await _rig(client, sample_rig_data)
    engine = FakeEngine(dmx_state.write_universe)
    app.state.effects_engine = engine
    await _start(client, rig_id, fixture_id=ids[0])
    stopped = await client.post(f"/api/rigs/{rig_id}/fixtures/{ids[0]}/test/stop")
    assert stopped.status_code == 200, stopped.text
    await asyncio.sleep(0.05)
    assert max(_slots(dmx_state)) == 0 and engine._dmx_callback == dmx_state.write_universe
    assert walk_runner.current.status == "released"


async def test_two_minutes_with_no_answer_lets_go(
    client: AsyncClient, sample_rig_data, dmx_state, monkeypatch
):
    rig_id, ids = await _rig(client, sample_rig_data)
    engine = FakeEngine(dmx_state.write_universe)
    app.state.effects_engine = engine
    monkeypatch.setattr(fw, "TICK_S", 0.02)
    monkeypatch.setattr(fw, "IDLE_TIMEOUT_S", 0.15)

    await _start(client, rig_id, fixture_id=ids[0])
    # Reading the step is not an answer: it must not keep the light up.
    for _ in range(6):
        await asyncio.sleep(0.06)
        await client.get(f"/api/rigs/{rig_id}/function-walk")
    assert max(_slots(dmx_state)) == 0, "the fixture is still lit with nobody answering"
    assert engine._dmx_callback == dmx_state.write_universe
    state = (await client.get(f"/api/rigs/{rig_id}/function-walk")).json()["walk"]
    assert state["status"] == "released" and state["released_reason"] == "idle"
    late = await client.post(f"/api/rigs/{rig_id}/function-walk/mark", json={"result": "pass"})
    assert late.status_code == 409 and "two minutes" in late.json()["detail"]


async def test_answers_keep_the_walk_alive(client: AsyncClient, sample_rig_data, dmx_state, monkeypatch):
    rig_id, ids = await _rig(client, sample_rig_data)
    monkeypatch.setattr(fw, "TICK_S", 0.02)
    monkeypatch.setattr(fw, "IDLE_TIMEOUT_S", 0.2)
    await _start(client, rig_id, fixture_id=ids[0])
    for _ in range(3):
        await asyncio.sleep(0.1)
        await client.post(f"/api/rigs/{rig_id}/function-walk/back")
    assert walk_runner.current.status == "running"


async def test_closing_the_socket_stops_the_walk(
    client: AsyncClient, sample_rig_data, dmx_state, monkeypatch
):
    from app.api.endpoints import websocket as websocket_module

    rig_id, ids = await _rig(client, sample_rig_data)
    walk = await _start(client, rig_id, fixture_id=ids[0])
    monkeypatch.setattr(websocket_module.settings, "AUTH_ENABLED", False)

    class FakeSocket:
        query_params = {"walk_id": walk["walk_id"]}

        def __init__(self):
            self.app = app
            self.accepted = False

        async def accept(self):
            self.accepted = True

        async def receive(self):
            return {"type": "websocket.disconnect"}

    socket = FakeSocket()
    await walk_endpoints.walk_socket(socket, rig_id)
    assert socket.accepted
    assert walk_runner.current is None
    assert max(_slots(dmx_state)) == 0


async def test_a_socket_with_no_token_is_refused_and_stops_nothing(
    client: AsyncClient, sample_rig_data, dmx_state, monkeypatch
):
    from app.api.endpoints import websocket as websocket_module

    rig_id, ids = await _rig(client, sample_rig_data)
    await _start(client, rig_id, fixture_id=ids[0])
    monkeypatch.setattr(websocket_module.settings, "AUTH_ENABLED", True)

    class Stranger:
        query_params = {}
        app = app
        closed_with = None

        async def close(self, code=1000):
            self.closed_with = code

        async def accept(self):  # pragma: no cover - must not be reached
            raise AssertionError("an untokened socket was accepted")

    stranger = Stranger()
    await walk_endpoints.walk_socket(stranger, rig_id)
    assert stranger.closed_with == 1008
    assert walk_runner.current is not None and walk_runner.current.status == "running"
    await client.post(f"/api/rigs/{rig_id}/function-walk/stop")


async def test_a_setup_check_takes_the_wire_from_a_walk(client: AsyncClient, sample_rig_data, dmx_state):
    rig_id, ids = await _rig(client, sample_rig_data, count=2)
    await _start(client, rig_id, fixture_id=ids[0])
    shown = await client.post(f"/api/rigs/{rig_id}/fixtures/{ids[1]}/setup-check/show",
                              json={"check": "flash", "look": "white"})
    assert shown.status_code == 200, shown.text
    assert walk_runner.current is None
    assert max(_slots(dmx_state)) == 0
    # And the walk takes it back from the check.
    await _start(client, rig_id, fixture_id=ids[0])
    assert setup_hold.active() is None
    await client.post(f"/api/rigs/{rig_id}/function-walk/stop")


# ---------------------------------------------------------------------------
# A group, in turn, to the end
# ---------------------------------------------------------------------------


async def test_a_group_walks_each_fixture_in_turn_and_ends_with_a_summary(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids = await _rig(client, sample_rig_data, channels=DIMMER_ONLY, count=2,
                             group="Front pars", model="Par")
    walk = await _start(client, rig_id, group="front pars")
    assert walk["fixture_count"] == 2 and walk["total_steps"] == 4
    assert walk["fixture"]["fixture_id"] == ids[0]

    url = f"/api/rigs/{rig_id}/function-walk"
    await client.post(f"{url}/mark", json={"result": "pass"})
    walk = (await client.post(f"{url}/mark", json={"result": "fail", "note": "stays full"})).json()["walk"]
    assert walk["fixture"]["fixture_id"] == ids[1] and walk["position"] == 2
    assert _slots(dmx_state, 1, 1) == [0] and _slots(dmx_state, 21, 1) == [255]

    # Back crosses to the first fixture's last step, and lights it again.
    walk = (await client.post(f"{url}/back")).json()["walk"]
    assert walk["fixture"]["fixture_id"] == ids[0] and walk["step"]["key"] == "intensity_low"
    assert walk["step"]["result"] == "fail"
    assert _slots(dmx_state, 21, 1) == [0]
    await client.post(f"{url}/next")

    await client.post(f"{url}/mark", json={"result": "pass"})
    done = (await client.post(f"{url}/mark", json={"result": "skip"})).json()["walk"]
    assert done["status"] == "complete" and done["step"] is None and done["holding"] is False
    assert done["counts"] == {"pass": 2, "fail": 1, "skip": 1, "no_response": 0}
    assert [s["result"] for s in done["results"][0]["steps"]] == ["pass", "fail"]
    assert done["results"][0]["steps"][1]["note"] == "stays full"
    assert max(_slots(dmx_state, 1, 30)) == 0, "a finished walk left a fixture lit"


# ---------------------------------------------------------------------------
# Kept, and readiness warns
# ---------------------------------------------------------------------------


async def test_results_are_saved_and_readiness_names_the_failed_fixture(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids = await _rig(client, sample_rig_data, count=2)

    def walk_check(body):
        return next(c for c in body["checks"] if c["id"] == "function_walk")

    before = walk_check((await client.get(f"/api/rigs/{rig_id}/readiness")).json())
    assert before["status"] == "ok" and "No fixture" in before["message"]

    await _start(client, rig_id, fixture_id=ids[0])
    url = f"/api/rigs/{rig_id}/function-walk"
    await client.post(f"{url}/mark", json={"result": "pass"})
    await client.post(f"{url}/mark", json={"result": "pass"})
    await client.post(f"{url}/mark", json={"result": "fail", "note": "came up green"})
    await client.post(f"{url}/stop")

    saved = (await client.get(f"{url}/results")).json()["fixtures"]
    assert len(saved) == 1 and saved[0]["fixture_id"] == ids[0] and saved[0]["current"]
    assert saved[0]["walked_at"]
    assert saved[0]["results"]["colour_red"] == {
        "function": "colour", "title": "Colour: Red", "result": "fail", "note": "came up green"}
    assert saved[0]["results"]["intensity_full"]["result"] == "pass"
    assert saved[0]["failed"] == ["Colour: Red"]

    check = walk_check((await client.get(f"/api/rigs/{rig_id}/readiness")).json())
    assert check["status"] == "warn" and check["fixture_ids"] == [ids[0]]
    assert "Wash 1: Colour: Red" in check["message"] and "DMX mode" in check["message"]

    # A new walk replaces the last one; a pass clears the warning.
    await _start(client, rig_id, fixture_id=ids[0])
    await client.post(f"{url}/mark", json={"result": "pass"})
    await client.post(f"{url}/stop")
    check = walk_check((await client.get(f"/api/rigs/{rig_id}/readiness")).json())
    assert check["status"] == "ok"


async def test_a_failure_does_not_outlive_the_patch_it_was_found_on(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids = await _rig(client, sample_rig_data)
    url = f"/api/rigs/{rig_id}/function-walk"
    await _start(client, rig_id, fixture_id=ids[0])
    await client.post(f"{url}/mark", json={"result": "fail"})
    await client.post(f"{url}/stop")
    readiness = (await client.get(f"/api/rigs/{rig_id}/readiness")).json()
    assert next(c for c in readiness["checks"] if c["id"] == "function_walk")["status"] == "warn"

    moved = await client.put(f"/api/rigs/{rig_id}/fixtures/{ids[0]}", json={"dmx_address": 101})
    assert moved.status_code == 200, moved.text
    readiness = (await client.get(f"/api/rigs/{rig_id}/readiness")).json()
    assert next(c for c in readiness["checks"] if c["id"] == "function_walk")["status"] == "ok"
    saved = (await client.get(f"{url}/results")).json()["fixtures"]
    assert saved[0]["current"] is False and saved[0]["failed"] == []


async def test_bad_answers_are_refused(client: AsyncClient, sample_rig_data, dmx_state):
    rig_id, ids = await _rig(client, sample_rig_data)
    url = f"/api/rigs/{rig_id}/function-walk"
    assert (await client.post(f"{url}/mark", json={"result": "pass"})).status_code == 404
    await _start(client, rig_id, fixture_id=ids[0])
    assert (await client.post(f"{url}/mark", json={"result": "maybe"})).status_code == 422
    assert (await client.post(f"{url}/start", json={"fixture_id": ids[0], "others": "x"})).status_code == 422
    assert (await client.post(f"{url}/start", json={"fixture_id": 99999})).status_code == 404
    await client.post(f"{url}/stop")


# ---------------------------------------------------------------------------
# Group and whole rig, step by step
# ---------------------------------------------------------------------------


async def _add(client, rig_id, channels, model, address, group=None, name=None):
    made = await client.post("/api/fixtures/", json=profile(model, channels))
    assert made.status_code in (200, 201), made.text
    body = made.json()
    added = await client.post(f"/api/rigs/{rig_id}/fixtures", json={
        "fixture_id": body["id"], "mode_id": body["modes"][0]["id"],
        "name": name or f"{model} at {address}", "universe": 0, "dmx_address": address,
        "group_name": group,
    })
    assert added.status_code == 201, added.text
    return added.json()["id"]


async def _mixed_rig(client, sample_rig_data):
    """Two RGB washes and a dimmer-only par in "Stage", and a spot outside it."""
    rig_id, washes = await _rig(client, sample_rig_data, count=2, group="Stage")
    par = await _add(client, rig_id, DIMMER_ONLY, "Par", 41, group="Stage", name="Par")
    spot = await _add(client, rig_id, SPOT, "Spot", 61, name="Spot")
    return rig_id, washes, par, spot


def _stage_ids(walk):
    return [f["fixture_id"] for f in walk["stage"]["fixtures"]]


async def test_a_group_step_by_step_lights_every_fixture_with_the_step_at_once(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, washes, par, spot = await _mixed_rig(client, sample_rig_data)
    walk = await _start(client, rig_id, group="Stage", order="step")
    assert walk["order"] == "step" and walk["fixture_count"] == 3
    # 8 steps on each wash and 2 on the par, one answer each.
    assert walk["total_steps"] == 18
    assert walk["stage"]["key"] == "intensity_full"
    assert _stage_ids(walk) == [washes[0], washes[1], par], "not in patch order"
    assert walk["fixture"] is None and walk["step"]["count"] == walk["stage_count"]

    frame = _settle(dmx_state)
    assert frame[0] == 255 and frame[20] == 255 and frame[40] == 255, "not every light came on"
    assert not frame[60:69].any(), "a fixture outside the group lit"

    url = f"/api/rigs/{rig_id}/function-walk"
    keys = []
    lit = {}
    while walk["status"] == "running":
        keys.append(walk["stage"]["key"])
        lit[walk["stage"]["title"]] = _stage_ids(walk)
        walk = (await client.post(f"{url}/mark", json={"result": "pass"})).json()["walk"]
    # Step-major: all intensity, then each colour, then strobe and zoom.
    assert keys == ["intensity_full", "intensity_low", "colour_red", "colour_green", "colour_blue",
                    "colour_white", "strobe", "strobe", "zoom"]
    # The par has no colour: it is not lit for the colour steps.
    assert lit["Colour: Red"] == washes and lit["Intensity: low"] == [*washes, par]
    # The washes' own strobe (rated in Hz) is never run on two units at once.
    assert lit["Strobe: Wash 1"] == [washes[0]] and lit["Strobe: Wash 2"] == [washes[1]]
    assert walk["counts"] == {"pass": 18, "fail": 0, "skip": 0, "no_response": 0}
    assert max(_slots(dmx_state, 1, 70)) == 0, "a finished walk left a light lit"


async def test_mixed_modes_walk_each_step_only_on_the_fixtures_that_have_it(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, washes, par, spot = await _mixed_rig(client, sample_rig_data)
    walk = await _start(client, rig_id, whole_rig=True, order="step")
    assert walk["fixture_count"] == 4
    url = f"/api/rigs/{rig_id}/function-walk"
    seen = {}
    while walk["status"] == "running":
        seen[walk["stage"]["title"]] = _stage_ids(walk)
        if walk["stage"]["key"] == "pan_sweep":
            # Only the spot moves; the washes and the par are not lit.
            frame = _settle(dmx_state, start=500.0)
            assert frame[64] == 255 and not frame[:41].any()
        walk = (await client.post(f"{url}/mark", json={"result": "pass"})).json()["walk"]
    assert seen["Intensity: full"] == [*washes, par, spot]
    assert seen["Pan sweep"] == [spot] and seen["Tilt sweep"] == [spot]
    assert seen["Colour wheel: Red"] == [spot] and seen["Colour: Red"] == washes
    assert seen["Zoom"] == washes and seen["Focus"] == [spot]
    # The order is by function: every colour step before the wheel, the wheel
    # before the shutter, pan before gobo.
    titles = list(seen)
    assert titles.index("Colour: White") < titles.index("Colour wheel: Open")
    assert titles.index("Shutter") < titles.index("Pan sweep") < titles.index("Gobo: Gobo 1")


async def test_fail_for_named_fixtures_saves_each_fixture_with_its_own_stamp(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, washes, par, spot = await _mixed_rig(client, sample_rig_data)
    url = f"/api/rigs/{rig_id}/function-walk"
    await _start(client, rig_id, group="Stage", order="step")
    await client.post(f"{url}/mark", json={"result": "pass"})
    await client.post(f"{url}/mark", json={"result": "pass"})
    walk = (await client.post(f"{url}/mark", json={
        "result": "pass",
        "fixtures": [{"fixture_id": washes[1], "result": "fail", "note": "came up green"}],
    })).json()["walk"]
    assert walk["stage"]["key"] == "colour_green"

    # Naming a fixture that is not lit in this step is refused, and nothing moves.
    refused = await client.post(f"{url}/mark", json={
        "result": "pass", "fixtures": [{"fixture_id": par, "result": "fail"}]})
    assert refused.status_code == 422 and "Not lit" in refused.json()["detail"]
    bad = await client.post(f"{url}/mark", json={
        "result": "pass", "fixtures": [{"fixture_id": washes[0], "result": "maybe"}]})
    assert bad.status_code == 422
    assert (await client.get(url)).json()["walk"]["stage"]["key"] == "colour_green"
    await client.post(f"{url}/stop")

    saved = {f["fixture_id"]: f for f in (await client.get(f"{url}/results")).json()["fixtures"]}
    assert set(saved) == {*washes, par}
    assert saved[washes[0]]["failed"] == [] and saved[washes[0]]["results"]["colour_red"]["result"] == "pass"
    assert saved[washes[1]]["results"]["colour_red"] == {
        "function": "colour", "title": "Colour: Red", "result": "fail", "note": "came up green"}
    assert saved[par]["results"].keys() == {"intensity_full", "intensity_low"}
    # The same stamp a single walk uses, so readiness reads it unchanged.
    rig = (await client.get(f"/api/rigs/{rig_id}")).json()
    for rf in rig["fixtures"]:
        if rf["id"] in saved:
            assert saved[rf["id"]]["signature"] == f"u0a{rf['dmx_address']}m{rf['mode_id']}"
    check = next(c for c in (await client.get(f"/api/rigs/{rig_id}/readiness")).json()["checks"]
                 if c["id"] == "function_walk")
    assert check["status"] == "warn" and check["fixture_ids"] == [washes[1]]


async def test_retry_failed_walks_only_the_failed_steps_of_the_failed_fixtures(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, washes, par, spot = await _mixed_rig(client, sample_rig_data)
    url = f"/api/rigs/{rig_id}/function-walk"
    nothing = await client.post(f"{url}/start", json={"retry_failed": True})
    assert nothing.status_code == 409 and "Nothing failed" in nothing.json()["detail"]

    walk = await _start(client, rig_id, group="Stage", order="step")
    while walk["status"] == "running":
        key = walk["stage"]["key"]
        failing = {"colour_red": [washes[1]], "zoom": [washes[1]], "intensity_low": [par]}.get(key, [])
        walk = (await client.post(f"{url}/mark", json={
            "result": "pass",
            "fixtures": [{"fixture_id": i, "result": "fail"} for i in failing]})).json()["walk"]

    walk = await _start(client, rig_id, retry_failed=True, order="step")
    assert walk["retry"] is True
    assert [f["fixture_id"] for f in walk["results"]] == [washes[1], par]
    assert walk["stage"]["key"] == "intensity_low" and _stage_ids(walk) == [par]
    assert walk["total_steps"] == 3 and walk["counts"] == {"pass": 0, "fail": 0, "skip": 0, "no_response": 0}
    # Only the failed fixtures light: wash 1 stays dark.
    frame = _settle(dmx_state)
    assert frame[40] > 0 and not frame[:20].any()

    await client.post(f"{url}/mark", json={"result": "pass"})          # the par, fixed
    walk = (await client.get(url)).json()["walk"]
    assert walk["stage"]["key"] == "colour_red" and _stage_ids(walk) == [washes[1]]
    await client.post(f"{url}/mark", json={"result": "pass"})          # wash 2 red, fixed
    await client.post(f"{url}/stop")                                    # zoom not reached

    saved = {f["fixture_id"]: f for f in (await client.get(f"{url}/results")).json()["fixtures"]}
    # The retry's answers on top of the first walk's: a step it did not reach keeps its failure.
    assert saved[par]["failed"] == []
    assert saved[washes[1]]["failed"] == ["Zoom"]
    assert saved[washes[1]]["results"]["intensity_full"]["result"] == "pass"
    assert saved[washes[1]]["results"]["colour_red"]["result"] == "pass"
    assert list(saved[washes[1]]["results"])[:3] == ["intensity_full", "intensity_low", "colour_red"]

    walk = await _start(client, rig_id, retry_failed=True)
    assert [f["fixture_id"] for f in walk["results"]] == [washes[1]] and walk["total_steps"] == 1
    assert walk["step"]["key"] == "zoom"
    await client.post(f"{url}/stop")


async def test_a_group_walk_goes_through_the_output_stage(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, washes, par, spot = await _mixed_rig(client, sample_rig_data)
    await _start(client, rig_id, group="Stage", order="step")
    dmx_state.output_stage.set_master(0.5)
    frame = _settle(dmx_state)
    assert frame[0] == 127 and frame[20] == 127 and frame[40] == 127, "not under the grand master"
    dmx_state.output_stage.set_master(1.0)
    dmx_state.output_stage.blackout()
    assert not _settle(dmx_state, 0.1, start=200.0)[:70].any(), "the group lit through a blackout"
    state = (await client.get(f"/api/rigs/{rig_id}/function-walk")).json()
    assert "lackout" in state["output_blocked_reason"]
    dmx_state.output_stage.restore()
    await client.post(f"/api/rigs/{rig_id}/function-walk/stop")


async def test_a_group_pulse_runs_in_step_and_stays_under_the_flash_limit(
    client: AsyncClient, sample_rig_data, dmx_state
):
    """Three spots pulse their dimmers together for the strobe step. On one clock
    they rise in the same frame, so the room sees one flash per pulse, not three."""
    dmx_state.output_stage.set_flash_policy(True, 2.0)
    rig_id, ids = await _rig(client, sample_rig_data, channels=SPOT, count=3, group="Spots", model="Spot")
    await _start(client, rig_id, group="Spots", order="step")
    walk = await _goto_stage(client, rig_id, "strobe")
    assert _stage_ids(walk) == ids
    runner_walk = walk_runner.current
    from app.api.endpoints import fixture_test as fixture_test_module
    service = fixture_test_module._test_service

    fps, seconds = 40, 6.0
    dimmers = [[], [], []]
    for i in range(int(seconds * fps)):
        t = i / fps
        await walk_runner._write(service, runner_walk, now=runner_walk.step_started + t)
        dmx_state._transmit_frame(2000.0 + t)
        frame = dmx_state.socket.last()
        for n in range(3):
            dimmers[n].append(int(frame[4 + 20 * n]))

    def rises(levels):
        return [i for i, (a, b) in enumerate(zip(levels, levels[1:])) if b - a > 0.18 * 255]

    assert rises(dimmers[0]), "the strobe step did not flash"
    assert rises(dimmers[0]) == rises(dimmers[1]) == rises(dimmers[2]), "the pulses are not in step"
    assert len(rises(dimmers[0])) <= int(dmx_state.output_stage.flash_limit_hz * seconds) + 1
    await client.post(f"/api/rigs/{rig_id}/function-walk/stop")


async def _goto_stage(client, rig_id, key):
    state = (await client.get(f"/api/rigs/{rig_id}/function-walk")).json()["walk"]
    for _ in range(60):
        if state["stage"] and state["stage"]["key"] == key:
            return state
        state = (await client.post(f"/api/rigs/{rig_id}/function-walk/next")).json()["walk"]
    raise AssertionError(f"never reached stage {key}")


async def test_stop_gives_every_lit_fixture_and_the_room_back(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, washes, par, spot = await _mixed_rig(client, sample_rig_data)
    engine = FakeEngine(dmx_state.write_universe)
    app.state.effects_engine = engine
    dmx_state.get_universe(0).set_channel(401, 200)
    await _start(client, rig_id, whole_rig=True, order="step")
    assert engine._dmx_callback is None
    assert all(_slots(dmx_state, a, 1) == [255] for a in (1, 21, 41))
    stopped = (await client.post(f"/api/rigs/{rig_id}/function-walk/stop")).json()
    assert stopped["summary"]["status"] == "released" and stopped["summary"]["order"] == "step"
    assert engine._dmx_callback == dmx_state.write_universe
    assert max(_slots(dmx_state, 1, 70)) == 0 and dmx_state.get_universe(0).data[400] == 200


async def test_leaving_the_show_on_overlays_every_lit_fixture(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, washes, par, spot = await _mixed_rig(client, sample_rig_data)
    engine = FakeEngine(dmx_state.write_universe)
    app.state.effects_engine = engine
    dmx_state.get_universe(0).data = [33] * 512
    await _start(client, rig_id, group="Stage", order="step", others="current")
    engine._dmx_callback(0, [77] * 512)
    data = dmx_state.get_universe(0).data
    assert data[0] == 255 and data[20] == 255 and data[40] == 255, "the show painted over a walked light"
    assert data[60:69] == [77] * 9 and data[400] == 77
    # Colour: only the washes are walked; the par goes back to the show.
    await _goto_stage(client, rig_id, "colour_red")
    engine._dmx_callback(0, [77] * 512)
    data = dmx_state.get_universe(0).data
    assert data[1:4] == [255, 0, 0] and data[21:24] == [255, 0, 0] and data[40] == 77
    await client.post(f"/api/rigs/{rig_id}/function-walk/stop")
    assert engine._dmx_callback == dmx_state.write_universe
    assert dmx_state.get_universe(0).data[:5] == [33] * 5


async def test_old_test_stop_on_any_lit_fixture_releases_a_group_walk(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, washes, par, spot = await _mixed_rig(client, sample_rig_data)
    await _start(client, rig_id, group="Stage", order="step")
    stopped = await client.post(f"/api/rigs/{rig_id}/fixtures/{par}/test/stop")
    assert stopped.status_code == 200, stopped.text
    await asyncio.sleep(0.05)
    assert walk_runner.current.status == "released"
    assert max(_slots(dmx_state, 1, 70)) == 0


async def test_a_group_walk_lets_go_after_two_minutes_with_no_answer(
    client: AsyncClient, sample_rig_data, dmx_state, monkeypatch
):
    rig_id, washes, par, spot = await _mixed_rig(client, sample_rig_data)
    monkeypatch.setattr(fw, "TICK_S", 0.02)
    monkeypatch.setattr(fw, "IDLE_TIMEOUT_S", 0.15)
    await _start(client, rig_id, whole_rig=True, order="step")
    for _ in range(6):
        await asyncio.sleep(0.06)
        await client.get(f"/api/rigs/{rig_id}/function-walk")
    assert max(_slots(dmx_state, 1, 70)) == 0
    state = (await client.get(f"/api/rigs/{rig_id}/function-walk")).json()["walk"]
    assert state["released_reason"] == "idle"


async def test_a_start_that_fails_before_its_first_light_gives_the_show_back(
    client: AsyncClient, sample_rig_data, dmx_state, monkeypatch
):
    rig_id, washes, par, spot = await _mixed_rig(client, sample_rig_data)
    engine = FakeEngine(dmx_state.write_universe)
    app.state.effects_engine = engine
    dmx_state.get_universe(0).set_channel(401, 200)

    async def broken(self, service, app_state, walk, stage):
        assert walk.suspension.active, "the show should be parked before the first light"
        raise RuntimeError("another test would not stop")

    monkeypatch.setattr(fw.WalkRunner, "_take", broken)
    with pytest.raises(RuntimeError):
        await client.post(f"/api/rigs/{rig_id}/function-walk/start",
                          json={"whole_rig": True, "order": "step"})
    assert engine._dmx_callback == dmx_state.write_universe, "the show was left parked"
    assert dmx_state.get_universe(0).data[400] == 200
    assert walk_runner.current is None


async def test_back_in_a_step_walk_returns_to_the_last_step_and_relights_it(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, washes, par, spot = await _mixed_rig(client, sample_rig_data)
    url = f"/api/rigs/{rig_id}/function-walk"
    await _start(client, rig_id, group="Stage", order="step")
    await client.post(f"{url}/mark", json={"result": "pass"})
    walk = (await client.post(f"{url}/mark", json={"result": "skip"})).json()["walk"]
    assert walk["stage"]["key"] == "colour_red" and _slots(dmx_state, 41, 1) == [0]
    walk = (await client.post(f"{url}/back")).json()["walk"]
    assert walk["stage"]["key"] == "intensity_low" and walk["step"]["result"] == "skip"
    assert _slots(dmx_state, 41, 1)[0] > 0, "the par was not lit again"
    await client.post(f"{url}/stop")


async def test_the_summary_and_csv_list_every_fixture_step_and_note(
    client: AsyncClient, sample_rig_data, dmx_state
):
    import csv
    import io

    rig_id, washes, par, spot = await _mixed_rig(client, sample_rig_data)
    url = f"/api/rigs/{rig_id}/function-walk"
    await _start(client, rig_id, group="Stage", order="step")
    await client.post(f"{url}/mark", json={"result": "pass"})
    await client.post(f"{url}/mark", json={
        "result": "pass", "fixtures": [{"fixture_id": par, "result": "skip", "note": "=HYPERLINK(1)"}]})
    await client.post(f"{url}/mark", json={
        "result": "pass", "fixtures": [{"fixture_id": washes[1], "result": "fail", "note": "came up green"}]})
    await client.post(f"{url}/stop")

    summary = (await client.get(f"{url}/summary")).json()
    by_id = {f["fixture_id"]: f for f in summary["fixtures"]}
    assert [f["fixture_id"] for f in summary["fixtures"]] == [*washes, par, spot]
    assert by_id[spot]["walked"] is False and by_id[spot]["steps"] == []
    assert by_id[washes[1]]["failed"] == ["Colour: Red"] and by_id[washes[1]]["mode"] == "7ch"
    assert [(s["key"], s["result"]) for s in by_id[washes[1]]["steps"]] == [
        ("intensity_full", "pass"), ("intensity_low", "pass"), ("colour_red", "fail")]
    # Full: 3 pass. Low: 2 pass, the par skipped. Red: wash 1 pass, wash 2 fail.
    assert summary["counts"] == {"pass": 6, "fail": 1, "skip": 1, "no_response": 0}
    assert summary["with_failures"] == [washes[1]]

    response = await client.get(f"{url}/summary.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(response.text)))
    assert rows[0] == ["Fixture", "Group", "Universe", "Address", "Mode", "Walked at",
                       "Patch unchanged since walk", "Step", "Result", "Note"]
    assert ["Wash 2", "Stage", "0", "21", "7ch"] == rows[5][:5]
    assert rows[6][0] == "Wash 2" and rows[6][6:] == ["yes", "Colour: Red", "fail", "came up green"]
    par_rows = [r for r in rows if r[0] == "Par"]
    assert [r[7:9] for r in par_rows] == [["Intensity: full", "pass"], ["Intensity: low", "skip"]]
    # A note is never handed to a spreadsheet as a formula.
    assert par_rows[1][9] == "'=HYPERLINK(1)"
    assert rows[-1][0] == "Spot" and rows[-1][7:] == ["", "not walked", ""]
    assert len(rows) == 1 + 3 + 3 + 2 + 1


# ---------------------------------------------------------------------------
# No response: the light did not answer at all (backlog #43)
# ---------------------------------------------------------------------------


def _active_tests():
    from app.api.endpoints import fixture_test as fixture_test_module
    return fixture_test_module._test_service.active_tests


async def test_no_response_skips_the_rest_of_that_light_and_moves_on(
    client: AsyncClient, sample_rig_data, dmx_state
):
    import csv
    import io

    rig_id, ids = await _rig(client, sample_rig_data, channels=DIMMER_ONLY, count=2,
                             group="Front pars", model="Par")
    url = f"/api/rigs/{rig_id}/function-walk"
    walk = await _start(client, rig_id, group="Front pars")
    assert walk["fixture"]["fixture_id"] == ids[0] and walk["total_steps"] == 4

    walk = (await client.post(f"{url}/mark", json={"result": "no_response", "note": "no DMX light"})).json()["walk"]
    # Its second step is not asked: straight on to the next light.
    assert walk["fixture"]["fixture_id"] == ids[1] and walk["step"]["key"] == "intensity_full"
    assert walk["total_steps"] == 3 and walk["position"] == 1
    assert walk["no_response_fixtures"] == [ids[0]] and walk["counts"]["no_response"] == 1
    assert walk["results"][0]["no_response"] == {"key": "intensity_full", "title": "Intensity: full",
                                                 "note": "no DMX light"}
    # Through the output stage as ever: the silent light is let go of, dark, and no longer held.
    assert _slots(dmx_state, 1, 1) == [0] and _slots(dmx_state, 21, 1) == [255]
    assert ids[0] not in _active_tests() and ids[1] in _active_tests()

    # Back lands on the step it was marked on (the skipped one is passed over) and lights it again.
    walk = (await client.post(f"{url}/back")).json()["walk"]
    assert walk["fixture"]["fixture_id"] == ids[0] and walk["step"]["key"] == "intensity_full"
    assert walk["step"]["result"] == "no_response" and _slots(dmx_state, 1, 1) == [255]
    walk = (await client.post(f"{url}/next")).json()["walk"]
    assert walk["fixture"]["fixture_id"] == ids[1]

    await client.post(f"{url}/mark", json={"result": "pass"})
    done = (await client.post(f"{url}/mark", json={"result": "pass"})).json()["walk"]
    assert done["status"] == "complete"
    assert done["counts"] == {"pass": 2, "fail": 0, "skip": 0, "no_response": 1}

    summary = (await client.get(f"{url}/summary")).json()
    by_id = {f["fixture_id"]: f for f in summary["fixtures"]}
    assert by_id[ids[0]]["outcome"] == "no response" and by_id[ids[0]]["failed"] == []
    assert by_id[ids[0]]["no_response"]["note"] == "no DMX light"
    assert by_id[ids[1]]["outcome"] == "pass"
    assert summary["line"] == "Walked 2 of 2, 0 failed, 1 no response, 0 not walked."
    assert (summary["failed_fixtures"], summary["no_response"], summary["no_response_fixtures"]) == (0, 1, [ids[0]])
    assert summary["with_failures"] == []

    rows = list(csv.reader(io.StringIO((await client.get(f"{url}/summary.csv")).text)))
    assert [r[7:] for r in rows if r[0] == "Par 1"] == [["Intensity: full", "no response", "no DMX light"]]

    saved = {f["fixture_id"]: f for f in (await client.get(f"{url}/results")).json()["fixtures"]}
    assert saved[ids[0]]["no_response"] is True and saved[ids[0]]["failed"] == []
    assert saved[ids[1]]["no_response"] is False
    check = next(c for c in (await client.get(f"/api/rigs/{rig_id}/readiness")).json()["checks"]
                 if c["id"] == "function_walk")
    assert check["status"] == "warn" and check["fixture_ids"] == [ids[0]]
    assert "did not respond" in check["message"] and "failed a function" not in check["message"]

    # Retry failed does not take it: a step retried will not light a unit that does not answer.
    nothing = await client.post(f"{url}/start", json={"retry_failed": True})
    assert nothing.status_code == 409

    # Re-walk this fixture: its first answer replaces the record, and no response is gone.
    await _start(client, rig_id, fixture_id=ids[0])
    await client.post(f"{url}/mark", json={"result": "pass"})
    await client.post(f"{url}/stop")
    summary = (await client.get(f"{url}/summary")).json()
    assert summary["line"] == "Walked 2 of 2, 0 failed, 0 no response, 0 not walked."
    check = next(c for c in (await client.get(f"/api/rigs/{rig_id}/readiness")).json()["checks"]
                 if c["id"] == "function_walk")
    assert check["status"] == "ok"


async def test_another_answer_on_the_no_response_step_asks_the_rest_again(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids = await _rig(client, sample_rig_data, channels=DIMMER_ONLY, model="Par")
    url = f"/api/rigs/{rig_id}/function-walk"
    await _start(client, rig_id, fixture_id=ids[0])
    done = (await client.post(f"{url}/mark", json={"result": "no_response"})).json()["walk"]
    assert done["status"] == "complete" and done["total_steps"] == 1 and done["holding"] is False

    walk = (await client.post(f"{url}/back")).json()["walk"]
    assert walk["step"]["key"] == "intensity_full" and walk["holding"] is True
    walk = (await client.post(f"{url}/mark", json={"result": "pass"})).json()["walk"]
    assert walk["step"]["key"] == "intensity_low" and walk["total_steps"] == 2
    assert walk["no_response_fixtures"] == []
    await client.post(f"{url}/stop")
    summary = (await client.get(f"{url}/summary")).json()
    assert summary["fixtures"][0]["outcome"] == "pass"


async def test_no_response_for_one_light_in_a_step_walk_leaves_it_dark_for_the_rest(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, washes, par, spot = await _mixed_rig(client, sample_rig_data)
    url = f"/api/rigs/{rig_id}/function-walk"
    walk = await _start(client, rig_id, group="Stage", order="step")
    walk = (await client.post(f"{url}/mark", json={
        "result": "pass", "fixtures": [{"fixture_id": washes[1], "result": "no_response"}]})).json()["walk"]
    assert walk["stage"]["key"] == "intensity_low" and _stage_ids(walk) == [washes[0], par]
    # 18 answers less wash 2's seven later steps.
    assert walk["total_steps"] == 11
    frame = _settle(dmx_state)
    assert frame[0] > 0 and frame[40] > 0 and frame[20] == 0, "the silent light is still lit"
    assert washes[1] not in _active_tests()

    titles = []
    while walk["status"] == "running":
        titles.append(walk["stage"]["title"])
        assert washes[1] not in _stage_ids(walk)
        walk = (await client.post(f"{url}/mark", json={"result": "pass"})).json()["walk"]
    # Wash 2's own strobe stage has nobody left in it: it is passed over.
    assert "Strobe: Wash 2" not in titles and "Strobe: Wash 1" in titles
    assert walk["counts"] == {"pass": 10, "fail": 0, "skip": 0, "no_response": 1}
    assert max(_slots(dmx_state, 1, 70)) == 0


# ---------------------------------------------------------------------------
# A stop straight after the task is made still lets go (backlog #41)
# ---------------------------------------------------------------------------
#
# Called on the runner itself, with no HTTP round trip in between: a request
# gives the event loop plenty of turns, which would hide a task cancelled
# before it ever ran (its ``finally``, the release, never runs).


def _walk_fixtures():
    steps, _ = steps_for(DIMMER_ONLY)
    return [fw.WalkFixture(fixture_id=fid, label=f"Par {fid}", universe=0, dmx_address=address,
                           channel_count=1, signature="par", steps=steps)
            for fid, address in ((1, 1), (2, 21))]


def _runner_app_state(controller):
    from types import SimpleNamespace
    return SimpleNamespace(dmx_controller=controller, effects_engine=None)


def _assert_let_go(controller, service, walk):
    assert not walk.output_held and walk.holding == {}
    assert service.active_tests == {}
    assert _slots(controller, 1, 1) == [0] and _slots(controller, 21, 1) == [0]
    wire = _settle(controller)
    assert wire[0] == 0 and wire[20] == 0


async def _start_runner(controller):
    service = FixtureTestService(controller)
    app_state = _runner_app_state(controller)
    walk = await walk_runner.start(service, app_state, rig_id=1, fixtures=_walk_fixtures(),
                                   others=fw.OTHERS_DARK, order=fw.ORDER_STEP)
    return service, app_state, walk


async def test_test_stop_straight_after_start_lets_go(dmx_state):
    service, _, walk = await _start_runner(dmx_state)
    assert walk.output_held and service.active_tests == {1: walk.task, 2: walk.task}
    assert max(_slots(dmx_state, 1, 1)) > 0
    # The same path /test/stop takes: pop the task and cancel it, nothing else.
    await service.stop_test(1)
    _assert_let_go(dmx_state, service, walk)
    assert walk.status == "released"


async def test_a_test_stop_queued_ahead_of_the_walk_task_still_lets_go(dmx_state):
    # Another request's stop, already waiting in the loop when the task is made,
    # runs before the task's first step: the yield alone does not cover it.
    service = FixtureTestService(dmx_state)
    stopper = asyncio.create_task(service.stop_test(1))
    walk = await walk_runner.start(service, _runner_app_state(dmx_state), rig_id=1,
                                   fixtures=_walk_fixtures(), others=fw.OTHERS_DARK,
                                   order=fw.ORDER_STEP)
    await stopper
    assert walk.task.cancelled()  # the stop really did land on the unstarted task
    _assert_let_go(dmx_state, service, walk)


async def test_a_test_stop_queued_ahead_of_the_back_restart_still_lets_go(dmx_state):
    service, app_state, walk = await _start_runner(dmx_state)
    while walk.status != "complete":
        await walk_runner.move(service, app_state, walk, +1)
    stopper = asyncio.create_task(service.stop_test(1))
    await walk_runner.move(service, app_state, walk, -1)
    await stopper
    assert walk.task.cancelled()
    _assert_let_go(dmx_state, service, walk)


async def test_test_stop_straight_after_back_from_the_summary_lets_go(dmx_state):
    service, app_state, walk = await _start_runner(dmx_state)
    while walk.status != "complete":
        await walk_runner.move(service, app_state, walk, +1)
    assert not walk.output_held and service.active_tests == {}
    await walk_runner.move(service, app_state, walk, -1)
    # Back took the lights again, and /test/stop on either one finds the new task.
    assert walk.output_held and walk.task is not None and not walk.task.done()
    assert service.active_tests == {1: walk.task, 2: walk.task}
    await service.stop_test(2)
    _assert_let_go(dmx_state, service, walk)
    assert walk.status == "released"
