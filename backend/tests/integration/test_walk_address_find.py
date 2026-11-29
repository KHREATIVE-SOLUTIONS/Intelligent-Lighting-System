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

from app.services.fixture_test import function_walk as fw
from app.services.fixture_test import walk_address_find as waf
from app.services.fixture_test import walk_mode_fix
from app.services.fixture_test.fixture_test_service import FixtureTestService
from app.services.fixture_test.walk_address_find import address_finder
from tests.integration.test_function_walk import (  # noqa: F401 - dmx_state is a fixture
    RGB_WASH, FakeEngine, _settle, dmx_state,
)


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


async def _start(controller, rows=None, engine=None, other_universe=None):
    lost = _row(1, 1)
    rows = rows or [lost, _row(2, 21)]
    service = FixtureTestService(controller)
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
