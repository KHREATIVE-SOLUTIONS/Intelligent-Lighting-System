"""
A room scan's undo keeps out of pillars, over HTTP (slice 48, backlog #58)
==========================================================================

POST .../room-scan/undo puts a scan's moved guesses back. A place to go back
to that now stands inside a pillar is slid clear of it and named, and the GET
preview says the same before anything is written. Taking the room off the rig
with `restore_fixtures` puts every place back exactly: its pillars go with it.
"""

import math

import pytest
from httpx import AsyncClient

from tests.integration.test_api_room_scan import LIGHTS, fixtures_by_name
from tests.integration.test_api_room_shell_adjust import stored

UNDO = "/api/rigs/{}/room-scan/undo"
# The test room's ceiling is 5 m: a spot hung at 6 m is above any pillar's top. These hang at 4.5 m.
LOW_LIGHTS = [{**spec, "position_y": 4.5} if spec["name"].startswith("Spot") else spec for spec in LIGHTS]


async def a_moved_fixture_with_a_pillar_on_its_old_place(client, sample_rig_data, sample_fixture_data):
    rig_id, _ = await stored(client, sample_rig_data, sample_fixture_data, lights=LOW_LIGHTS)
    preview = (await client.get(UNDO.format(rig_id))).json()
    assert preview["would_restore"] >= 1, preview
    first = next(r for r in preview["restores"] if r["name"].startswith("Spot"))
    assert first["to"]["y"] == 4.5
    old = first["to"]
    added = await client.post(f"/api/rigs/{rig_id}/room-shell/pillars",
                              json={"center_x": old["x"], "center_z": old["z"], "radius": 0.3})
    assert added.status_code == 201, added.text
    return rig_id, first, added.json()["item"]


@pytest.mark.asyncio
async def test_the_preview_and_the_undo_slide_an_old_place_inside_a_pillar_clear_of_it(
    client: AsyncClient, sample_rig_data, sample_fixture_data,
):
    rig_id, first, column = await a_moved_fixture_with_a_pillar_on_its_old_place(
        client, sample_rig_data, sample_fixture_data)

    preview = (await client.get(UNDO.format(rig_id))).json()
    planned = next(r for r in preview["restores"] if r["rig_fixture_id"] == first["rig_fixture_id"])
    assert planned["clear_of"] == column["name"]
    assert planned["to"]["z"] == pytest.approx(first["to"]["z"]) and planned["to"]["y"] == first["to"]["y"]

    undone = await client.post(UNDO.format(rig_id))
    assert undone.status_code == 200, undone.text
    answer = undone.json()
    assert f"{column['name']}: 1 fixture that would have stood inside it was slid clear of it: " in answer["message"]
    done = next(r for r in answer["restored_fixtures"] if r["rig_fixture_id"] == first["rig_fixture_id"])
    assert done["to"] == planned["to"], "the preview said what the undo did"

    stored_at = next(f for f in (await fixtures_by_name(client, rig_id)).values()
                     if f["id"] == first["rig_fixture_id"])
    assert math.hypot(stored_at["position_x"] - column["center_x"],
                      stored_at["position_z"] - column["center_z"]) >= column["radius"] + 0.15


@pytest.mark.asyncio
async def test_taking_the_room_off_puts_every_place_back_exactly(
    client: AsyncClient, sample_rig_data, sample_fixture_data,
):
    rig_id, first, _ = await a_moved_fixture_with_a_pillar_on_its_old_place(
        client, sample_rig_data, sample_fixture_data)

    removed = await client.delete(f"/api/rigs/{rig_id}/room-shell", params={"restore_fixtures": True})
    assert removed.status_code == 200, removed.text
    assert "Pillar" not in removed.json()["message"]
    stored_at = next(f for f in (await fixtures_by_name(client, rig_id)).values()
                     if f["id"] == first["rig_fixture_id"])
    assert (stored_at["position_x"], stored_at["position_y"], stored_at["position_z"]) == (
        first["to"]["x"], first["to"]["y"], first["to"]["z"])
