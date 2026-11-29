"""
Find address for a light that does not answer (backlog #40)
===========================================================

A light that stays dark through the function walk is often set to another
start address than the patch says. Find address lists the start addresses its
footprint fits at, most likely first (off by one, swapped digits, its
same-type neighbour's twin, round numbers, then every free one), and holds one
steady open look on each as the operator steps Next and Back. The look goes
through the output stage; the light is let go of on Stop, That one lit, idle,
/test/stop and a closed socket. That one lit offers to move the patch there,
with one step of Undo.

No socket is opened: the controller is given a recorder (test_function_walk.py).
"""

import asyncio
import itertools
from types import SimpleNamespace

import pytest
from httpx import AsyncClient

from app.api.endpoints import function_walk as walk_endpoints
from app.main import app
from app.services.fixture_test import function_walk as fw
from app.services.fixture_test import walk_address_find as waf
from app.services.fixture_test import walk_mode_fix
from app.services.fixture_test.fixture_test_service import FixtureTestService
from app.services.fixture_test.walk_address_find import address_finder
from tests.integration.test_function_walk import (  # noqa: F401 - dmx_state is a fixture
    RGB_WASH, FakeEngine, _settle, dmx_state,
)
from tests.integration.test_walk_mode_fix import _fail_colour, _walk_record
from tests.integration.test_walk_mode_fix import _rig as _mode_rig


def _mode(count, mode_id=1):
    return SimpleNamespace(id=mode_id, name=f"{count}ch", channel_count=count, channels=[])


def _row(i, address, count=7, universe=0, profile=5, name=None):
    return SimpleNamespace(id=i, name=name or f"Wash {i}", universe=universe, dmx_address=address,
                           mode_id=1, mode=_mode(count), fixture=None, fixture_id=profile,
                           is_address_locked=False)


def _reset_finder():
    find = address_finder.current
    if find is not None and find.task is not None and not find.task.done():
        find.task.cancel()
    address_finder.current = None
    address_finder._lock = None


@pytest.fixture(autouse=True)
def _clean_finder():
    _reset_finder()
    yield
    _reset_finder()


# ---------------------------------------------------------------------------
# Ranking
# ---------------------------------------------------------------------------


def test_off_by_one_comes_first_then_swapped_digits_neighbours_and_round_numbers():
    lost = _row(1, 123)
    rows = [lost, _row(2, 41), _row(3, 301, profile=9)]
    found = waf.candidates(lost, rows, 7)
    first = [(c["dmx_address"], c["kind"]) for c in found[:2]]
    assert first == [(124, "off_by_one"), (122, "off_by_one")]
    kinds = [c["kind"] for c in found if c["likely"]]
    # Grouped in that order: no swapped digit after a neighbour, no neighbour after a round number.
    order = ["off_by_one", "swapped_digits", "same_type_neighbour", "round_number"]
    assert [k for k, _ in itertools.groupby(kinds)] == order
    swapped = [c["dmx_address"] for c in found if c["kind"] == "swapped_digits"]
    assert swapped[:2] == [132, 213] and 321 in swapped
    neighbour = [c for c in found if c["kind"] == "same_type_neighbour"]
    # Wash 2 (same profile, before it) at 41-47: straight after is 48, straight before is 34.
    assert [c["dmx_address"] for c in neighbour] == [48, 34]
    assert "Wash 2" in neighbour[0]["reason"]
    # Wash 3 is another type: no neighbour candidate from it.
    assert not any("Wash 3" in c["reason"] for c in found)
    round_numbers = [c["dmx_address"] for c in found if c["kind"] == "round_number"]
    assert round_numbers[0] == 1 and 101 in round_numbers and 201 in round_numbers
    # The rest follow, free and in order.
    rest = [c["dmx_address"] for c in found if c["kind"] == "free"]
    assert rest == sorted(rest) and found[-1]["kind"] == "free"
    assert all(c["reason"] and "\n" not in c["reason"] for c in found)


def test_no_candidate_overlaps_another_fixture_or_passes_512_and_each_appears_once():
    lost = _row(1, 1, count=10)
    rows = [lost, _row(2, 11), _row(3, 20, count=20), _row(4, 500, count=12)]
    found = waf.candidates(lost, rows, 10)
    keys = [(c["universe"], c["dmx_address"]) for c in found]
    assert len(keys) == len(set(keys))
    assert (0, 1) not in keys, "the address it already has is not a candidate"
    for c in found:
        assert c["dmx_address"] + 10 - 1 <= 512
        # The same rule apply uses: no candidate would be refused.
        assert walk_mode_fix.collisions(lost, 10, rows, universe=c["universe"], address=c["dmx_address"]) == []
    addresses = {a for _, a in keys}
    # 2 would run into Wash 2 at 11; 503 would pass 512 (and hit Wash 4); 40 is free.
    assert 2 not in addresses and 503 not in addresses and 40 in addresses
    assert 39 not in addresses, "39-48 overlaps Wash 3 at 20-39"
    assert max(addresses) <= 490


def test_its_own_footprint_does_not_block_off_by_one():
    lost = _row(1, 10)
    found = waf.candidates(lost, [lost], 7)
    assert [c["dmx_address"] for c in found[:2]] == [11, 9]


def test_another_universe_tries_the_patched_address_there_first_after_the_home_guesses():
    lost = _row(1, 21)
    found = waf.candidates(lost, [lost, _row(2, 1, universe=1)], 7, other_universe=1)
    there = [c for c in found if c["universe"] == 1]
    assert there[0]["dmx_address"] == 21 and there[0]["kind"] == "other_universe"
    assert "universe 2" in there[0]["reason"]
    # Home's likely guesses first, then the other universe's, then the free ones.
    likely = [c for c in found if c["likely"]]
    assert found[:len(likely)] == likely
    assert likely[0]["universe"] == 0
    assert not any(c["universe"] == 1 and c["dmx_address"] <= 7 for c in found), "Wash 2 holds 2.001-007"


def test_swapped_digits_stay_in_range():
    # 521 passes 512; the rest nearest first.
    assert waf.swapped_digits(512) == [251, 215, 152, 125]
    assert waf.swapped_digits(21) == [12, 102, 120, 201, 210]


def test_a_plan_names_before_after_and_collisions():
    lost, other = _row(1, 1), _row(2, 21)
    plan = waf.plan_move(lost, 0, 18, [lost, other])
    assert plan["before"]["footprint"] == "1.001-007" and plan["after"]["footprint"] == "1.018-024"
    assert plan["refused"] and "would overlap Wash 2" in plan["collisions"][0]["message"]
    assert waf.plan_move(lost, 0, 8, [lost, other])["refused"] is False


def test_the_look_is_the_walks_steady_full_intensity():
    service = FixtureTestService(None)
    ch_map = service._build_channel_map(RGB_WASH)
    values = waf.steady_look(RGB_WASH, ch_map, 7, 200, flash_limit_hz=3.0, strobe_allowed=True)
    # Dimmer and RGBW at the level, strobe at rest, zoom still.
    assert [values[i] for i in range(7)] == [200, 200, 200, 200, 200, 0, 0]
    assert waf.steady_look([], {}, 1, 200) is None


# ---------------------------------------------------------------------------
# The hold: through the output stage, steady, always let go
# ---------------------------------------------------------------------------


def _app_state(controller, engine=None):
    return SimpleNamespace(dmx_controller=controller, effects_engine=engine)


async def _start(controller, rows=None, engine=None, other_universe=None, service=None):
    lost = _row(1, 1)
    rows = rows or [lost, _row(2, 21)]
    service = service or FixtureTestService(controller)
    ch_map = service._build_channel_map(RGB_WASH)
    values = waf.steady_look(RGB_WASH, ch_map, 7, 255)
    found = waf.candidates(lost, rows, 7, other_universe=other_universe)
    find = await address_finder.start(
        service, _app_state(controller, engine), rig_id=1, fixture_id=lost.id, label=lost.name,
        universe=0, dmx_address=1, channel_count=7, values=values, candidates=found)
    return service, find


def _slots(controller, start, count=7, universe=0):
    return list(controller.get_universe(universe).data[start - 1:start - 1 + count])


async def test_each_candidate_is_held_steady_through_the_output_stage(dmx_state):
    service, find = await _start(dmx_state)
    assert find.candidate["dmx_address"] == 2
    frame = _settle(dmx_state)
    assert list(frame[1:6]) == [255] * 5 and frame[0] == 0, "the look is not at the candidate"
    # Steady: the same bytes frame after frame, nothing pulses or moves.
    frames = [tuple(_settle(dmx_state, 0.05, start=200.0 + i)[:10]) for i in range(10)]
    assert len(set(frames)) == 1
    # Under the grand master and the blackout, like every other writer.
    dmx_state.output_stage.set_master(0.5)
    assert _settle(dmx_state, start=300.0)[1] == 127
    dmx_state.output_stage.set_master(1.0)
    dmx_state.output_stage.blackout()
    assert not _settle(dmx_state, 0.1, start=400.0)[:30].any()
    await address_finder.stop(service)


async def test_next_and_back_move_the_look_and_leave_nothing_behind(dmx_state):
    service, find = await _start(dmx_state)
    app_state = _app_state(dmx_state)
    await address_finder.move(service, app_state, find, +1)
    second = find.candidate["dmx_address"]
    assert second != 2
    assert _slots(dmx_state, second)[:5] == [255] * 5
    data = dmx_state.get_universe(0).data
    lit = [i + 1 for i, v in enumerate(data) if v]
    assert all(second <= slot < second + 7 for slot in lit), "the last candidate was left lit"
    await address_finder.move(service, app_state, find, -1)
    assert find.candidate["dmx_address"] == 2 and _slots(dmx_state, 2)[:5] == [255] * 5
    # Back on the first stays on the first.
    await address_finder.move(service, app_state, find, -1)
    assert find.index == 0
    await address_finder.stop(service)


async def test_neighbouring_candidates_stay_under_the_flash_limit_however_fast_next_is_pressed(dmx_state):
    dmx_state.output_stage.set_flash_policy(True, 2.0)
    lost = _row(1, 1)
    service, find = await _start(dmx_state, rows=[lost])
    app_state = _app_state(dmx_state)
    assert [c["dmx_address"] for c in find.candidates[:2]] == [2, 10]
    fps, seconds = 40, 3.0
    # The dimmer slot of each of the two candidates.
    watched = {1: [], 9: []}
    for i in range(int(seconds * fps)):
        # Next and Back every other frame (10 times a second), far faster than anyone presses.
        await address_finder.move(service, app_state, find, (i // 2) % 2 - find.index)
        dmx_state._transmit_frame(1000.0 + i / fps)
        frame = dmx_state.socket.last()
        for slot, levels in watched.items():
            levels.append(int(frame[slot]))
    for slot, levels in watched.items():
        rises = sum(1 for a, b in zip(levels, levels[1:]) if b - a > 0.18 * 255)
        assert rises <= int(dmx_state.output_stage.flash_limit_hz * seconds) + 1, (slot, levels)
    await address_finder.stop(service)


async def test_stop_gives_the_room_back(dmx_state):
    engine = FakeEngine(dmx_state.write_universe)
    house = dmx_state.get_universe(0)
    house.set_channel(401, 200)
    service, find = await _start(dmx_state, engine=engine)
    assert engine._dmx_callback is None, "the show was left repainting over the hold"
    assert house.data[400] == 0
    stopped = await address_finder.stop(service)
    assert stopped is find and find.status == "released" and find.released_reason == "stopped"
    assert engine._dmx_callback == dmx_state.write_universe
    assert dmx_state.get_universe(0).data[400] == 200 and max(_slots(dmx_state, 2)) == 0
    assert 1 not in service.active_tests
    assert await address_finder.stop(service) is None


# A stop straight after Start, called on the finder with no HTTP round trip in
# between (a request gives the loop enough turns to hide the race). Backlog #42.


def _assert_find_let_go(controller, service, find, engine):
    assert find.status == "released" and find.lit is None
    assert service.active_tests == {}
    assert engine._dmx_callback == controller.write_universe, "the show was left off the wire"
    assert max(_slots(controller, 2)) == 0
    assert not _settle(controller, start=500.0)[:30].any()


async def test_test_stop_straight_after_start_lets_go(dmx_state):
    engine = FakeEngine(dmx_state.write_universe)
    service, find = await _start(dmx_state, engine=engine)
    assert service.active_tests == {1: find.task} and max(_slots(dmx_state, 2)) > 0
    # The same path /test/stop takes: pop the task and cancel it, nothing else.
    await service.stop_test(1)
    _assert_find_let_go(dmx_state, service, find, engine)


async def test_a_test_stop_queued_ahead_of_the_find_task_still_lets_go(dmx_state):
    # Another request's stop, already waiting in the loop when the task is made,
    # cancels it before its first step: the yield alone does not cover it.
    engine = FakeEngine(dmx_state.write_universe)
    service = FixtureTestService(dmx_state)
    stopper = asyncio.create_task(service.stop_test(1))
    _, find = await _start(dmx_state, engine=engine, service=service)
    await stopper
    assert find.task.cancelled()  # the stop really did land on the unstarted task
    _assert_find_let_go(dmx_state, service, find, engine)


async def test_a_candidate_on_another_universe_is_lit_there_and_the_universe_let_go(dmx_state):
    lost = _row(1, 1)
    service, find = await _start(dmx_state, rows=[lost], other_universe=3)
    app_state = _app_state(dmx_state)
    while find.candidate["universe"] != 3:
        await address_finder.move(service, app_state, find, +1)
    assert find.candidate["dmx_address"] == 1
    assert _slots(dmx_state, 1, universe=3)[:5] == [255] * 5
    await address_finder.stop(service)
    assert 3 not in dmx_state.universes, "the universe made for the hold is still sending"


async def test_two_minutes_with_no_answer_lets_go(dmx_state, monkeypatch):
    monkeypatch.setattr(fw, "TICK_S", 0.02)
    monkeypatch.setattr(fw, "IDLE_TIMEOUT_S", 0.15)
    service, find = await _start(dmx_state)
    for _ in range(6):
        await asyncio.sleep(0.06)
        address_finder.state(find)  # reading is not an answer
    assert max(_slots(dmx_state, 2)) == 0
    assert find.status == "released" and find.released_reason == "idle"
    with pytest.raises(LookupError, match="two minutes"):
        await address_finder.move(service, _app_state(dmx_state), find, +1)


async def test_next_and_back_keep_it_alive(dmx_state, monkeypatch):
    monkeypatch.setattr(fw, "TICK_S", 0.02)
    monkeypatch.setattr(fw, "IDLE_TIMEOUT_S", 0.2)
    service, find = await _start(dmx_state)
    for i in range(4):
        await asyncio.sleep(0.1)
        await address_finder.move(service, _app_state(dmx_state), find, 1 if i % 2 == 0 else -1)
    assert find.status == "running"
    await address_finder.stop(service)


async def test_old_test_stop_on_the_fixture_releases_it(dmx_state):
    service, find = await _start(dmx_state)
    assert service.active_tests[1] is find.task
    await service.stop_test(1)
    await asyncio.sleep(0.02)
    assert max(_slots(dmx_state, 2)) == 0 and find.status == "released"


async def test_that_one_lit_lets_go_and_keeps_the_candidate(dmx_state):
    service, find = await _start(dmx_state)
    await address_finder.move(service, _app_state(dmx_state), find, +1)
    chosen = await address_finder.lit(service, find)
    assert chosen["dmx_address"] == find.candidates[1]["dmx_address"]
    assert find.released_reason == "found" and max(dmx_state.get_universe(0).data) == 0
    with pytest.raises(LookupError):
        await address_finder.move(service, _app_state(dmx_state), find, +1)
    assert address_finder.state(find)["chosen"]["dmx_address"] == chosen["dmx_address"]
    await address_finder.stop(service)


# ---------------------------------------------------------------------------
# The API: from a failed walk to a moved patch, and back
# ---------------------------------------------------------------------------


def _url(rig_id, tail=""):
    return f"/api/rigs/{rig_id}/function-walk/address-find{tail}"


async def _address_of(client, rig_id, fixture_id):
    rig = (await client.get(f"/api/rigs/{rig_id}")).json()
    rf = next(f for f in rig["fixtures"] if f["id"] == fixture_id)
    return rf["universe"], rf["dmx_address"]


async def _find_start(client, rig_id, fixture_id, **extra):
    response = await client.post(_url(rig_id, "/start"), json={"fixture_id": fixture_id, **extra})
    assert response.status_code == 200, response.text
    return response.json()["find"]


async def test_find_address_lights_the_off_by_one_address_first_through_the_output_stage(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, _ = await _mode_rig(client, sample_rig_data)
    await _fail_colour(client, rig_id, ids[0])
    find = await _find_start(client, rig_id, ids[0])
    assert find["status"] == "running" and find["holding"] is True
    assert find["candidate"]["dmx_address"] == 2 and find["candidate"]["kind"] == "off_by_one"
    assert find["candidate"]["address_label"] == "1.002" and "off-by-one" in find["candidate"]["reason"]
    assert find["patched"]["footprint"] == "1.001-007" and find["likely_count"] >= 2
    frame = _settle(dmx_state)
    assert frame[0] == 0 and list(frame[1:6]) == [255] * 5, "the look is not at 1.002"
    assert not frame[20:30].any(), "Wash 2 lit as well"
    dmx_state.output_stage.set_master(0.5)
    assert _settle(dmx_state, start=200.0)[1] == 127, "not under the grand master"
    dmx_state.output_stage.set_master(1.0)

    nxt = (await client.post(_url(rig_id, "/next"), json={"find_id": find["find_id"]})).json()["find"]
    assert nxt["index"] == 1 and nxt["candidate"]["dmx_address"] != 2
    back = (await client.post(_url(rig_id, "/back"))).json()["find"]
    assert back["index"] == 0
    # Reading changes nothing.
    assert (await client.get(_url(rig_id))).json()["find"]["index"] == 0
    stopped = (await client.post(_url(rig_id, "/stop"))).json()
    assert stopped["stopped"] is True and stopped["find"] is None
    assert max(dmx_state.get_universe(0).data[:40]) == 0
    assert (await client.post(_url(rig_id, "/stop"))).json()["stopped"] is False


async def test_find_address_refuses_while_the_output_is_not_safe_to_test(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, _ = await _mode_rig(client, sample_rig_data)
    dmx_state.output_stage.blackout()
    refused = await client.post(_url(rig_id, "/start"), json={"fixture_id": ids[0]})
    assert refused.status_code == 409 and "lackout" in refused.json()["detail"]
    assert address_finder.current is None
    missing = await client.post(_url(rig_id, "/start"), json={"fixture_id": 999999})
    assert missing.status_code == 404


async def test_find_address_takes_the_wire_from_a_walk_and_a_walk_takes_it_back(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, _ = await _mode_rig(client, sample_rig_data)
    started = await client.post(f"/api/rigs/{rig_id}/function-walk/start", json={"fixture_id": ids[0]})
    assert started.status_code == 200
    await _find_start(client, rig_id, ids[0])
    assert walk_endpoints.walk_runner.current is None, "the walk was left holding the light"
    restarted = await client.post(f"/api/rigs/{rig_id}/function-walk/start", json={"fixture_id": ids[0]})
    assert restarted.status_code == 200
    assert address_finder.current is None
    await client.post(f"/api/rigs/{rig_id}/function-walk/stop")
    # A setup check takes it too.
    await _find_start(client, rig_id, ids[0])
    shown = await client.post(f"/api/rigs/{rig_id}/fixtures/{ids[1]}/setup-check/show",
                              json={"check": "flash", "look": "white"})
    assert shown.status_code == 200, shown.text
    assert address_finder.current is None


async def test_old_test_stop_route_releases_find_address(client: AsyncClient, sample_rig_data, dmx_state):
    rig_id, ids, _ = await _mode_rig(client, sample_rig_data)
    await _find_start(client, rig_id, ids[0])
    stopped = await client.post(f"/api/rigs/{rig_id}/fixtures/{ids[0]}/test/stop")
    assert stopped.status_code == 200, stopped.text
    await asyncio.sleep(0.05)
    assert max(dmx_state.get_universe(0).data[:40]) == 0
    state = (await client.get(_url(rig_id))).json()["find"]
    assert state["status"] == "released" and state["holding"] is False
    late = await client.post(_url(rig_id, "/next"))
    assert late.status_code == 409


async def test_two_minutes_with_no_answer_lets_go_over_the_api(
    client: AsyncClient, sample_rig_data, dmx_state, monkeypatch
):
    monkeypatch.setattr(fw, "TICK_S", 0.02)
    monkeypatch.setattr(fw, "IDLE_TIMEOUT_S", 0.15)
    rig_id, ids, _ = await _mode_rig(client, sample_rig_data)
    await _find_start(client, rig_id, ids[0])
    for _ in range(6):
        await asyncio.sleep(0.06)
        await client.get(_url(rig_id))
    state = (await client.get(_url(rig_id))).json()["find"]
    assert state["released_reason"] == "idle" and max(dmx_state.get_universe(0).data[:40]) == 0
    late = await client.post(_url(rig_id, "/next"))
    assert late.status_code == 409 and "two minutes" in late.json()["detail"]


async def test_closing_the_socket_lets_go_and_a_stale_socket_does_not(
    client: AsyncClient, sample_rig_data, dmx_state, monkeypatch
):
    from app.api.endpoints import websocket as websocket_module

    monkeypatch.setattr(websocket_module.settings, "AUTH_ENABLED", False)
    rig_id, ids, _ = await _mode_rig(client, sample_rig_data)
    find = await _find_start(client, rig_id, ids[0])

    class FakeSocket:
        def __init__(self, find_id):
            self.query_params = {"find_id": find_id}
            self.app = app
            self.accepted = False

        async def accept(self):
            self.accepted = True

        async def receive(self):
            return {"type": "websocket.disconnect"}

    await walk_endpoints.find_socket(FakeSocket("an-older-session"), rig_id)
    assert address_finder.current is not None and address_finder.current.status == "running"
    socket = FakeSocket(find["find_id"])
    await walk_endpoints.find_socket(socket, rig_id)
    assert socket.accepted and address_finder.current is None
    assert max(dmx_state.get_universe(0).data[:40]) == 0


async def test_that_one_lit_answers_a_dry_run_and_writes_nothing(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, _ = await _mode_rig(client, sample_rig_data)
    await _fail_colour(client, rig_id, ids[0])
    await _find_start(client, rig_id, ids[0])
    lit = await client.post(_url(rig_id, "/lit"))
    assert lit.status_code == 200, lit.text
    body = lit.json()
    plan = body["plan"]
    assert plan["dry_run"] is True and plan["refused"] is False and plan["collisions"] == []
    assert plan["before"]["footprint"] == "1.001-007" and plan["after"]["footprint"] == "1.002-008"
    assert plan["walk_goes_stale"] is True and plan["undo"] is None
    assert body["find"]["status"] == "released" and body["find"]["chosen"]["dmx_address"] == 2
    assert max(dmx_state.get_universe(0).data[:40]) == 0, "the light is still held after That one lit"
    assert await _address_of(client, rig_id, ids[0]) == (0, 1)
    assert (await _walk_record(client, rig_id, ids[0]))["current"] is True


async def test_apply_moves_the_patch_the_walk_goes_stale_and_undo_puts_it_back(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, _ = await _mode_rig(client, sample_rig_data)
    await _fail_colour(client, rig_id, ids[0])
    sent = len(dmx_state.socket.packets)
    applied = await client.post(_url(rig_id, f"/{ids[0]}/apply"), json={"universe": 0, "dmx_address": 2})
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert body["dry_run"] is False and body["walk_goes_stale"] is True
    token = body["undo"]["token"]
    assert token and "walk it again" in body["message"]
    assert await _address_of(client, rig_id, ids[0]) == (0, 2)
    assert await _address_of(client, rig_id, ids[1]) == (0, 21)
    record = await _walk_record(client, rig_id, ids[0])
    assert record["current"] is False and record["failed"] == []

    undone = await client.post(_url(rig_id, "/undo"), json={"undo_token": token})
    assert undone.status_code == 200, undone.text
    assert undone.json()["restored"][0]["to"] == {"universe": 0, "dmx_address": 1}
    assert await _address_of(client, rig_id, ids[0]) == (0, 1)
    assert (await _walk_record(client, rig_id, ids[0]))["current"] is True
    again = await client.post(_url(rig_id, "/undo"), json={"undo_token": token})
    assert again.status_code == 409
    assert len(dmx_state.socket.packets) == sent, "changing the patch sent something to the lights"


async def test_a_move_that_would_collide_or_a_locked_light_is_refused(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, _ = await _mode_rig(client, sample_rig_data)
    dry = (await client.post(_url(rig_id, f"/{ids[0]}/apply?dry_run=true"),
                             json={"universe": 0, "dmx_address": 18})).json()
    assert dry["refused"] is True and "would overlap Wash 2" in dry["message"]
    refused = await client.post(_url(rig_id, f"/{ids[0]}/apply"), json={"universe": 0, "dmx_address": 18})
    assert refused.status_code == 409 and refused.json()["detail"]["collisions"]
    past = await client.post(_url(rig_id, f"/{ids[0]}/apply"), json={"universe": 0, "dmx_address": 510})
    assert past.status_code == 409
    same = await client.post(_url(rig_id, f"/{ids[0]}/apply"), json={"universe": 0, "dmx_address": 1})
    assert same.status_code == 422
    locked = await client.put(f"/api/rigs/{rig_id}/fixtures/{ids[0]}", json={"is_address_locked": True})
    assert locked.status_code == 200, locked.text
    refused = await client.post(_url(rig_id, f"/{ids[0]}/apply"), json={"universe": 0, "dmx_address": 2})
    assert refused.status_code == 409 and "locked" in refused.json()["detail"]["message"]
    assert await _address_of(client, rig_id, ids[0]) == (0, 1)


async def test_an_address_cannot_change_while_a_walk_with_the_fixture_is_not_stopped(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, _ = await _mode_rig(client, sample_rig_data)
    await client.post(f"/api/rigs/{rig_id}/function-walk/start", json={"fixture_id": ids[0]})
    refused = await client.post(_url(rig_id, f"/{ids[0]}/apply"), json={"universe": 0, "dmx_address": 2})
    assert refused.status_code == 409 and "Stop the walk first" in refused.json()["detail"]
    await client.post(f"/api/rigs/{rig_id}/function-walk/stop")
    after = await client.post(_url(rig_id, f"/{ids[0]}/apply"), json={"universe": 0, "dmx_address": 2})
    assert after.status_code == 200, after.text


async def test_apply_lets_go_of_a_find_still_holding_this_light(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, _ = await _mode_rig(client, sample_rig_data)
    await _find_start(client, rig_id, ids[0])
    applied = await client.post(_url(rig_id, f"/{ids[0]}/apply"), json={"universe": 0, "dmx_address": 2})
    assert applied.status_code == 200, applied.text
    assert address_finder.current is None and max(dmx_state.get_universe(0).data[:40]) == 0


async def test_undo_is_refused_after_the_fixture_is_repatched(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, modes = await _mode_rig(client, sample_rig_data)
    token = (await client.post(_url(rig_id, f"/{ids[0]}/apply"),
                               json={"universe": 0, "dmx_address": 2})).json()["undo"]["token"]
    changed = await client.put(f"/api/rigs/{rig_id}/fixtures/{ids[0]}", json={"mode_id": modes["5ch"]})
    assert changed.status_code == 200, changed.text
    response = await client.post(_url(rig_id, "/undo"), json={"undo_token": token})
    assert response.status_code == 409 and "re-patched since" in response.json()["detail"]["message"]
    assert await _address_of(client, rig_id, ids[0]) == (0, 2)

    token = (await client.post(_url(rig_id, f"/{ids[0]}/apply"),
                               json={"universe": 0, "dmx_address": 101})).json()["undo"]["token"]
    moved = await client.put(f"/api/rigs/{rig_id}/fixtures/{ids[0]}", json={"dmx_address": 201})
    assert moved.status_code == 200
    response = await client.post(_url(rig_id, "/undo"), json={"undo_token": token})
    assert response.status_code == 409
    assert await _address_of(client, rig_id, ids[0]) == (0, 201)


async def test_undo_is_refused_once_another_fix_replaced_it_and_tokens_do_not_cross(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, modes = await _mode_rig(client, sample_rig_data)
    token = (await client.post(_url(rig_id, f"/{ids[0]}/apply"),
                               json={"universe": 0, "dmx_address": 2})).json()["undo"]["token"]
    mode_token = (await client.post(f"/api/rigs/{rig_id}/function-walk/mode-check/{ids[1]}/apply",
                                    json={"mode_id": modes["5ch"]})).json()["undo"]["token"]
    response = await client.post(_url(rig_id, "/undo"), json={"undo_token": token})
    assert response.status_code == 409 and "another change" in response.json()["detail"]["message"]
    assert await _address_of(client, rig_id, ids[0]) == (0, 2)
    # A mode change's token does not undo through Find address.
    crossed = await client.post(_url(rig_id, "/undo"), json={"undo_token": mode_token})
    assert crossed.status_code == 409
    # And the other way round.
    token = (await client.post(_url(rig_id, f"/{ids[0]}/apply"),
                               json={"universe": 0, "dmx_address": 101})).json()["undo"]["token"]
    crossed = await client.post(f"/api/rigs/{rig_id}/function-walk/mode-check/undo", json={"undo_token": token})
    assert crossed.status_code == 409
    assert await _address_of(client, rig_id, ids[0]) == (0, 101)
    # The readiness Undo takes back the latest change, as it does for Re-address.
    undone = await client.post(f"/api/rigs/{rig_id}/readiness/fix/undo")
    assert undone.status_code == 200 and undone.json()["fix"] == "readdress"
    assert await _address_of(client, rig_id, ids[0]) == (0, 2)
