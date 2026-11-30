"""
Every way of placing a fixture keeps it out of a pillar, over HTTP (slice 47, backlog #57)
==========================================================================================

Slice 46 kept a scan's suggestion and a palette click out of the room's
pillars. Here the rest of the server's ways of putting a fixture somewhere
do the same: a 3D drag saved through PUT .../position, a flash-and-tap tap,
fixtures carried along by a moved truss, a library patch and a duplicate.

What has to hold: a place inside a pillar (its footprint grown by 0.15 m)
is slid clear of it, inside the walls, and the pillar is named where the
path has words to say; a place already clear is stored as it was, so a
second run moves nothing; and a truss's carried fixtures still come back
with one undo.
"""

import math

import pytest
from httpx import AsyncClient

from tests.integration.test_api_room_scan import fixtures_by_name
from tests.integration.test_api_room_shell_adjust import stored
from tests.integration.test_api_room_shell_carry import middle
from tests.integration.test_flash_and_tap import dmx_state  # noqa: F401 - a fixture used below

PILLARS = "/api/rigs/{}/room-shell/pillars"
CLEARANCE = 0.15


async def add_pillar(client: AsyncClient, rig_id: int, x: float, z: float, radius: float = 0.3) -> dict:
    added = await client.post(PILLARS.format(rig_id), json={"center_x": x, "center_z": z, "radius": radius})
    assert added.status_code == 201, added.text
    return added.json()["item"]


def clear_of(pillar: dict, x: float, z: float) -> bool:
    return math.hypot(x - pillar["center_x"], z - pillar["center_z"]) >= pillar["radius"] + CLEARANCE


class TestADragSaved:

    @pytest.mark.asyncio
    async def test_a_drop_inside_a_pillar_is_slid_clear_and_a_second_save_moves_nothing(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id, _ = await stored(client, sample_rig_data, sample_fixture_data)
        pillar = await add_pillar(client, rig_id, 1.0, 1.0)
        spot = (await fixtures_by_name(client, rig_id))["Spot 1"]
        path = f"/api/rigs/{rig_id}/fixtures/{spot['id']}/position"

        dropped = await client.put(path, json={"position_x": 1.1, "position_z": 1.0, "position_y": 1.0})
        assert dropped.status_code == 200, dropped.text
        at = dropped.json()
        assert clear_of(pillar, at["position_x"], at["position_z"])
        # The nearer way along X: out of its right side, at its own depth.
        assert at["position_z"] == pytest.approx(1.0) and at["position_x"] > 1.0

        again = await client.put(path, json={"position_x": at["position_x"], "position_z": at["position_z"]})
        assert (again.json()["position_x"], again.json()["position_z"]) == (at["position_x"], at["position_z"])

    @pytest.mark.asyncio
    async def test_over_a_short_pillar_and_in_a_room_without_one_nothing_changes(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id, _ = await stored(client, sample_rig_data, sample_fixture_data)
        spot = (await fixtures_by_name(client, rig_id))["Spot 1"]
        path = f"/api/rigs/{rig_id}/fixtures/{spot['id']}/position"
        plain = await client.put(path, json={"position_x": 1.0, "position_z": 1.0, "position_y": 1.0})
        assert (plain.json()["position_x"], plain.json()["position_z"]) == (1.0, 1.0)

        short = await client.post(PILLARS.format(rig_id), json={
            "center_x": 1.0, "center_z": 1.0, "radius": 0.3, "height": 1.0,
        })
        assert short.status_code == 201, short.text
        over = await client.put(path, json={"position_x": 1.0, "position_z": 1.0, "position_y": 3.0})
        assert (over.json()["position_x"], over.json()["position_z"]) == (1.0, 1.0)


class TestATrussCarry:

    @pytest.mark.asyncio
    async def test_a_carried_fixture_is_slid_out_of_a_pillar_named_and_one_undo_puts_all_back(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id, scanned = await stored(client, sample_rig_data, sample_fixture_data)
        before = await fixtures_by_name(client, rig_id)
        line = scanned["truss_lines"][0]
        _, was_z = middle(line)
        shift = 2.0 - was_z
        spot = before["Spot 2"]
        pillar = await add_pillar(client, rig_id, spot["position_x"], spot["position_z"] + shift, radius=0.2)

        response = await client.patch(f"/api/rigs/{rig_id}/room-shell/truss_lines/0", json={"center_z": 2.0})
        assert response.status_code == 200, response.text
        answer = response.json()
        slid = [move for move in answer["fixtures_moved"] if move.get("clear_of")]
        assert [move["name"] for move in slid] == ["Spot 2"] and slid[0]["clear_of"] == "Pillar 1"
        assert "Pillar 1: 1 fixture that would have stood inside it was slid clear of it: Spot 2." in answer["message"]
        after = await fixtures_by_name(client, rig_id)
        assert clear_of(pillar, after["Spot 2"]["position_x"], after["Spot 2"]["position_z"])
        assert after["Spot 2"]["position_z"] == pytest.approx(spot["position_z"] + shift, abs=0.001)

        undone = await client.post(f"/api/rigs/{rig_id}/room-shell/undo")
        assert undone.status_code == 200, undone.text
        assert len(undone.json()["fixtures_restored"]) == 4
        back = await fixtures_by_name(client, rig_id)
        for name in ("Spot 1", "Spot 2", "Spot 3", "Spot 4"):
            assert (back[name]["position_x"], back[name]["position_z"]) == (
                before[name]["position_x"], before[name]["position_z"],
            ), name


class TestNewFixtures:

    @pytest.mark.asyncio
    async def test_a_library_patch_places_no_unit_inside_a_pillar_and_says_so(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id, _ = await stored(client, sample_rig_data, sample_fixture_data)
        profile_id = next(iter((await fixtures_by_name(client, rig_id)).values()))["fixture_id"]
        # On the floor: a truss mount on this 8 m stage hangs over the 5 m room's pillars, so is not in one.
        body = {
            "fixture_id": profile_id, "quantity": 1, "name": "Wash", "mounting_position": "floor", "apply_live": False,
        }
        first = await client.post(f"/api/rigs/{rig_id}/patch-from-library", json=body)
        assert first.status_code == 201, first.text
        assert not any("Pillar" in note for note in first.json()["notes"])
        where = (await fixtures_by_name(client, rig_id))["Wash 1"]
        pillar = await add_pillar(client, rig_id, where["position_x"], where["position_z"])

        second = await client.post(f"/api/rigs/{rig_id}/patch-from-library", json=body)
        assert second.status_code == 201, second.text
        assert any(note.startswith("Pillar 1: 1 fixture") and "Wash 2" in note for note in second.json()["notes"])
        placed = (await fixtures_by_name(client, rig_id))["Wash 2"]
        assert clear_of(pillar, placed["position_x"], placed["position_z"])

    @pytest.mark.asyncio
    async def test_a_duplicate_is_placed_clear_of_a_pillar_a_metre_over(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id, _ = await stored(client, sample_rig_data, sample_fixture_data)
        spot = (await fixtures_by_name(client, rig_id))["Spot 1"]
        pillar = await add_pillar(client, rig_id, spot["position_x"] + 1.0, spot["position_z"])

        copied = await client.post(f"/api/rigs/{rig_id}/fixtures/duplicate/{spot['id']}")
        assert copied.status_code == 200, copied.text
        assert copied.json()["message"].endswith("Placed clear of Pillar 1.")
        copy = (await fixtures_by_name(client, rig_id))["Spot 1 (copy)"]
        assert clear_of(pillar, copy["position_x"], copy["position_z"])


class TestATap:

    @pytest.mark.asyncio
    async def test_a_tap_inside_a_pillar_is_stored_clear_of_it_and_named(
        self, client: AsyncClient, dmx_state, sample_rig_data, sample_fixture_data,  # noqa: F811
    ):
        rig_id, _ = await stored(client, sample_rig_data, sample_fixture_data)
        pillar = await add_pillar(client, rig_id, 0.0, 1.0)
        started = await client.post(f"/api/rigs/{rig_id}/identify/start")
        assert started.status_code == 200, started.text
        state = started.json()
        base = f"/api/rigs/{rig_id}/identify/{state['session_id']}"
        current = state["current"]

        tapped = await client.post(f"{base}/position", json={
            "position_x": 0.05, "position_z": 1.0, "fixture_id": current["fixture_id"],
        })
        assert tapped.status_code == 200, tapped.text
        assert tapped.json()["pillar_note"] == f"{current['label']} was put clear of Pillar 1, which the tap was inside."
        placed = next(f for f in (await fixtures_by_name(client, rig_id)).values() if f["id"] == current["fixture_id"])
        assert clear_of(pillar, placed["position_x"], placed["position_z"])

        following = tapped.json()["current"]
        if following is not None:
            clear = await client.post(f"{base}/position", json={
                "position_x": 3.0, "position_z": -2.0, "fixture_id": following["fixture_id"],
            })
            assert clear.status_code == 200 and clear.json()["pillar_note"] is None
        await client.post(f"{base}/end")
