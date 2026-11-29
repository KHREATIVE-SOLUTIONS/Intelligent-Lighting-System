"""
Check DMX mode from a failed function walk (backlog #39)
========================================================

When a fixture fails a walk step, the panel offers Check DMX mode: the
profile's other modes, ranked by how well each would explain the failure,
each with a plain reason. Nothing changes until the operator picks one and
confirms; a change that would collide is refused; Undo puts back exactly the
mode it replaced, and refuses when the patch has changed since. The old walk
stops counting once the mode changes.

The walk runs against a recorder, as in test_function_walk.py.
"""

from types import SimpleNamespace

import pytest
from httpx import AsyncClient

from app.services.fixture_test import walk_mode_fix
from tests.integration.test_function_walk import RGB_WASH, ch, dmx_state  # noqa: F401 - dmx_state is a fixture

# The patched mode: dimmer, red, green, blue, white, strobe, zoom.
MODE_7 = RGB_WASH
# The unit's other modes. 8ch puts strobe second, so every colour sits one channel later.
MODE_8 = [ch(1, "dimmer"), ch(2, "strobe"), ch(3, "red"), ch(4, "green"), ch(5, "blue"),
          ch(6, "white"), ch(7, "zoom"), ch(8, "macro")]
# 5ch keeps the colours where the 7ch has them: it would not explain a colour failure.
MODE_5 = [ch(1, "dimmer"), ch(2, "red"), ch(3, "green"), ch(4, "blue"), ch(5, "white")]


def multi_profile(model="Mode Wash"):
    return {
        "manufacturer": "Walk Test", "model": model, "fixture_type": "wash",
        "modes": [{"name": f"{len(c)}ch", "channel_count": len(c), "channels": c}
                  for c in (MODE_7, MODE_8, MODE_5)],
    }


async def _rig(client, sample_rig_data, addresses=(1, 21)):
    rig = await client.post("/api/rigs/", json=sample_rig_data)
    assert rig.status_code == 201, rig.text
    rig_id = rig.json()["id"]
    made = await client.post("/api/fixtures/", json=multi_profile())
    assert made.status_code in (200, 201), made.text
    modes = {m["name"]: m["id"] for m in made.json()["modes"]}
    ids = []
    for index, address in enumerate(addresses):
        added = await client.post(f"/api/rigs/{rig_id}/fixtures", json={
            "fixture_id": made.json()["id"], "mode_id": modes["7ch"],
            "name": f"Wash {index + 1}", "universe": 0, "dmx_address": address,
        })
        assert added.status_code == 201, added.text
        ids.append(added.json()["id"])
    return rig_id, ids, modes


async def _fail_colour(client, rig_id, fixture_id):
    """Walk the fixture: intensity full and low pass, red fails."""
    url = f"/api/rigs/{rig_id}/function-walk"
    started = await client.post(f"{url}/start", json={"fixture_id": fixture_id})
    assert started.status_code == 200, started.text
    for result in ("pass", "pass", "fail"):
        marked = await client.post(f"{url}/mark", json={"result": result, "note": "came up green"})
        assert marked.status_code == 200, marked.text
    await client.post(f"{url}/stop")


def _check_url(rig_id, fixture_id=None):
    base = f"/api/rigs/{rig_id}/function-walk/mode-check"
    return base if fixture_id is None else f"{base}/{fixture_id}"


async def _walk_record(client, rig_id, fixture_id):
    saved = (await client.get(f"/api/rigs/{rig_id}/function-walk/results")).json()["fixtures"]
    return next(f for f in saved if f["fixture_id"] == fixture_id)


async def _mode_of(client, rig_id, fixture_id):
    rig = (await client.get(f"/api/rigs/{rig_id}")).json()
    return next(f for f in rig["fixtures"] if f["id"] == fixture_id)["mode_id"]


# ---------------------------------------------------------------------------
# Ranking
# ---------------------------------------------------------------------------


async def test_a_colour_failure_ranks_the_mode_with_the_colours_elsewhere_first(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, modes = await _rig(client, sample_rig_data)
    await _fail_colour(client, rig_id, ids[0])

    body = (await client.get(_check_url(rig_id, ids[0]))).json()
    assert body["current"]["id"] == modes["7ch"]
    assert body["failed"] == [{"function": "colour", "titles": ["Colour: Red"]}]
    ranked = [c["name"] for c in body["candidates"]]
    assert ranked == ["8ch", "5ch"], "the patched mode is not a candidate, and 8ch explains it best"
    top, low = body["candidates"]
    assert top["likelihood"] == "likely" and top["score"] > low["score"]
    assert "red channel is channel 3, not 2" in top["reason"]
    assert low["likelihood"] == "unlikely"
    assert all(c["reason"] and "\n" not in c["reason"] for c in body["candidates"])
    # Reading the check changes nothing.
    assert await _mode_of(client, rig_id, ids[0]) == modes["7ch"]


async def test_a_mode_that_would_collide_is_ranked_last_and_marked(
    client: AsyncClient, sample_rig_data, dmx_state
):
    # The next fixture starts at 8: 7ch fills the gap, 8ch would run into it.
    rig_id, ids, modes = await _rig(client, sample_rig_data, addresses=(1, 8))
    await _fail_colour(client, rig_id, ids[0])
    body = (await client.get(_check_url(rig_id, ids[0]))).json()
    assert [c["name"] for c in body["candidates"]] == ["5ch", "8ch"]
    collides = body["candidates"][-1]
    assert collides["collides"] and collides["reason"].startswith("Would collide")
    assert "Wash 2" in collides["reason"]


def test_a_footprint_that_runs_into_the_next_fixture_points_at_the_mode_that_fits():
    def mode(i, channels):
        return SimpleNamespace(id=i, name=f"{len(channels)}ch", channel_count=len(channels), channels=channels)

    m8, m7, m5 = mode(1, MODE_8), mode(2, MODE_7), mode(3, MODE_5)
    rf = SimpleNamespace(id=10, name="Wash 1", universe=0, dmx_address=1, mode_id=1, mode=m8,
                         fixture=None, is_address_locked=False)
    nxt = SimpleNamespace(id=11, name="Wash 2", universe=0, dmx_address=8, mode_id=2, mode=m7,
                          fixture=None, is_address_locked=False)
    body = walk_mode_fix.rank_modes(rf, [m8, m7, m5], [rf, nxt], failed=[])
    top = body["candidates"][0]
    assert top["name"] == "7ch" and "run into Wash 2 at 1.008" in top["reason"]
    assert "ranked by footprint only" in body["message"]


def test_a_profile_with_one_mode_says_the_mode_is_not_the_cause():
    only = SimpleNamespace(id=1, name="7ch", channel_count=7, channels=MODE_7)
    rf = SimpleNamespace(id=10, name="Wash 1", universe=0, dmx_address=1, mode_id=1, mode=only,
                         fixture=None, is_address_locked=False)
    body = walk_mode_fix.rank_modes(rf, [only], [rf], failed=[{"function": "colour", "titles": ["Colour: Red"]}])
    assert body["candidates"] == [] and "no other DMX mode" in body["message"]


# ---------------------------------------------------------------------------
# Dry run, refusal, apply, undo
# ---------------------------------------------------------------------------


async def test_a_dry_run_answers_old_and_new_mode_and_footprint_and_writes_nothing(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, modes = await _rig(client, sample_rig_data)
    await _fail_colour(client, rig_id, ids[0])
    response = await client.post(f"{_check_url(rig_id, ids[0])}/apply?dry_run=true", json={"mode_id": modes["8ch"]})
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["dry_run"] is True and plan["refused"] is False and plan["collisions"] == []
    assert plan["before"]["name"] == "7ch" and plan["before"]["footprint"] == "1.001-007"
    assert plan["after"]["name"] == "8ch" and plan["after"]["footprint"] == "1.001-008"
    assert plan["walk_goes_stale"] is True and plan["undo"] is None
    assert await _mode_of(client, rig_id, ids[0]) == modes["7ch"]
    assert (await _walk_record(client, rig_id, ids[0]))["current"] is True


async def test_a_change_that_would_collide_is_refused_and_changes_nothing(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, modes = await _rig(client, sample_rig_data, addresses=(1, 8))
    dry = (await client.post(f"{_check_url(rig_id, ids[0])}/apply?dry_run=true", json={"mode_id": modes["8ch"]})).json()
    assert dry["refused"] is True and dry["collisions"][0]["kind"] == "overlap"
    assert "Nothing was changed" in dry["message"]

    response = await client.post(f"{_check_url(rig_id, ids[0])}/apply", json={"mode_id": modes["8ch"]})
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert "would overlap Wash 2" in detail["message"] and detail["collisions"]
    assert await _mode_of(client, rig_id, ids[0]) == modes["7ch"]


async def test_a_mode_of_another_profile_or_the_current_one_is_refused(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, modes = await _rig(client, sample_rig_data)
    same = await client.post(f"{_check_url(rig_id, ids[0])}/apply", json={"mode_id": modes["7ch"]})
    assert same.status_code == 422 and "already in 7ch" in same.json()["detail"]
    other = await client.post(f"{_check_url(rig_id, ids[0])}/apply", json={"mode_id": 999999})
    assert other.status_code == 422
    missing = await client.get(_check_url(rig_id, 999999))
    assert missing.status_code == 404


async def test_apply_makes_the_walk_stale_and_undo_restores_exactly(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, modes = await _rig(client, sample_rig_data)
    await _fail_colour(client, rig_id, ids[0])
    readiness = (await client.get(f"/api/rigs/{rig_id}/readiness")).json()
    assert next(c for c in readiness["checks"] if c["id"] == "function_walk")["status"] == "warn"

    applied = await client.post(f"{_check_url(rig_id, ids[0])}/apply", json={"mode_id": modes["8ch"]})
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert body["dry_run"] is False and body["walk_goes_stale"] is True
    token = body["undo"]["token"]
    assert token and "walk it again" in body["message"]
    assert await _mode_of(client, rig_id, ids[0]) == modes["8ch"]
    # Only this fixture changed.
    assert await _mode_of(client, rig_id, ids[1]) == modes["7ch"]

    # The old walk no longer counts (the existing rule), so readiness stops warning about it.
    record = await _walk_record(client, rig_id, ids[0])
    assert record["current"] is False and record["failed"] == []
    readiness = (await client.get(f"/api/rigs/{rig_id}/readiness")).json()
    assert next(c for c in readiness["checks"] if c["id"] == "function_walk")["status"] == "ok"
    # Retry failed has nothing left to retry: re-walk the fixture in full instead.
    retry = await client.post(f"/api/rigs/{rig_id}/function-walk/start", json={"retry_failed": True})
    assert retry.status_code == 409

    undone = await client.post(_check_url(rig_id) + "/undo", json={"undo_token": token})
    assert undone.status_code == 200, undone.text
    assert undone.json()["restored"][0]["to"] == {"mode_id": modes["7ch"]}
    assert await _mode_of(client, rig_id, ids[0]) == modes["7ch"]
    # Back on the patch it was walked on: the failure counts again.
    assert (await _walk_record(client, rig_id, ids[0]))["current"] is True
    # A token is spent once.
    again = await client.post(_check_url(rig_id) + "/undo", json={"undo_token": token})
    assert again.status_code == 409


async def test_undo_is_refused_after_the_fixture_is_readdressed(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, modes = await _rig(client, sample_rig_data)
    token = (await client.post(f"{_check_url(rig_id, ids[0])}/apply", json={"mode_id": modes["8ch"]})).json()["undo"]["token"]
    moved = await client.put(f"/api/rigs/{rig_id}/fixtures/{ids[0]}", json={"dmx_address": 101})
    assert moved.status_code == 200, moved.text

    response = await client.post(_check_url(rig_id) + "/undo", json={"undo_token": token})
    assert response.status_code == 409, response.text
    assert "re-patched since" in response.json()["detail"]["message"]
    assert await _mode_of(client, rig_id, ids[0]) == modes["8ch"]


async def test_undo_is_refused_after_the_mode_is_changed_again(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, modes = await _rig(client, sample_rig_data)
    token = (await client.post(f"{_check_url(rig_id, ids[0])}/apply", json={"mode_id": modes["8ch"]})).json()["undo"]["token"]
    changed = await client.put(f"/api/rigs/{rig_id}/fixtures/{ids[0]}", json={"mode_id": modes["5ch"]})
    assert changed.status_code == 200, changed.text

    response = await client.post(_check_url(rig_id) + "/undo", json={"undo_token": token})
    assert response.status_code == 409
    assert await _mode_of(client, rig_id, ids[0]) == modes["5ch"]


async def test_undo_is_refused_once_another_fix_replaced_it(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, modes = await _rig(client, sample_rig_data)
    token = (await client.post(f"{_check_url(rig_id, ids[0])}/apply", json={"mode_id": modes["8ch"]})).json()["undo"]["token"]
    second = (await client.post(f"{_check_url(rig_id, ids[1])}/apply", json={"mode_id": modes["5ch"]})).json()
    response = await client.post(_check_url(rig_id) + "/undo", json={"undo_token": token})
    assert response.status_code == 409 and "another change" in response.json()["detail"]["message"]
    assert await _mode_of(client, rig_id, ids[0]) == modes["8ch"]
    # The readiness Undo takes back the latest change, as it does for Set modes.
    undone = await client.post(f"/api/rigs/{rig_id}/readiness/fix/undo")
    assert undone.status_code == 200 and undone.json()["fix"] == "set-modes"
    assert await _mode_of(client, rig_id, ids[1]) == modes["7ch"]
    assert second["undo"]["token"]


async def test_a_mode_cannot_change_while_a_walk_with_the_fixture_runs(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, modes = await _rig(client, sample_rig_data)
    started = await client.post(f"/api/rigs/{rig_id}/function-walk/start", json={"fixture_id": ids[0]})
    assert started.status_code == 200
    # The check and the dry run still answer while it runs.
    assert (await client.get(_check_url(rig_id, ids[0]))).status_code == 200
    dry = await client.post(f"{_check_url(rig_id, ids[0])}/apply?dry_run=true", json={"mode_id": modes["8ch"]})
    assert dry.status_code == 200
    response = await client.post(f"{_check_url(rig_id, ids[0])}/apply", json={"mode_id": modes["8ch"]})
    assert response.status_code == 409 and "Stop the walk first" in response.json()["detail"]
    await client.post(f"/api/rigs/{rig_id}/function-walk/stop")
    after = await client.post(f"{_check_url(rig_id, ids[0])}/apply", json={"mode_id": modes["8ch"]})
    assert after.status_code == 200, after.text


async def test_a_finished_walk_that_is_not_stopped_also_holds_the_mode(
    client: AsyncClient, sample_rig_data, dmx_state
):
    # A finished walk can still step Back into the old mode's steps, so it must be stopped first.
    rig_id, ids, modes = await _rig(client, sample_rig_data)
    url = f"/api/rigs/{rig_id}/function-walk"
    await client.post(f"{url}/start", json={"fixture_id": ids[0]})
    for _ in range(20):
        state = (await client.post(f"{url}/mark", json={"result": "pass"})).json()["walk"]
        if state["status"] == "complete":
            break
    assert state["status"] == "complete"
    refused = await client.post(f"{_check_url(rig_id, ids[0])}/apply", json={"mode_id": modes["8ch"]})
    assert refused.status_code == 409
    await client.post(f"{url}/stop")
    assert (await client.post(f"{_check_url(rig_id, ids[0])}/apply", json={"mode_id": modes["8ch"]})).status_code == 200


async def test_a_mode_change_sends_nothing_to_the_lights(
    client: AsyncClient, sample_rig_data, dmx_state
):
    rig_id, ids, modes = await _rig(client, sample_rig_data)
    sent = len(dmx_state.socket.packets)
    applied = await client.post(f"{_check_url(rig_id, ids[0])}/apply", json={"mode_id": modes["8ch"]})
    assert applied.status_code == 200
    await client.post(_check_url(rig_id) + "/undo", json={"undo_token": applied.json()["undo"]["token"]})
    assert len(dmx_state.socket.packets) == sent


@pytest.mark.parametrize("dry_run", [True, False])
async def test_readiness_set_modes_still_answers_as_before(client: AsyncClient, sample_rig_data, dmx_state, dry_run):
    # The shared write path: Set modes with nothing to set still changes nothing and keeps no undo.
    rig_id, ids, modes = await _rig(client, sample_rig_data)
    response = await client.post(f"/api/rigs/{rig_id}/readiness/fix/set-modes?dry_run={str(dry_run).lower()}")
    assert response.status_code == 200 and response.json()["proposals"] == []
    assert response.json()["undo"] is None
