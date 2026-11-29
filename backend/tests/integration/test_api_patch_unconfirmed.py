"""
A patch read off a photo, until a person checks it
==================================================

docs/PATCH_SHEET_IMPORT.md and docs/READINESS.md. Every fixture a photographed
patch sheet creates carries `patch_unconfirmed`. What has to hold:

- readiness warns (never fails) while any fixture carries it, naming them, and
  says nothing once none does;
- Confirm takes it off the fixtures named, or off every fixture with all: true,
  and an empty request confirms nothing;
- editing a fixture's universe, address or mode takes it off that fixture;
  saving the same values, or moving it, does not.
"""

import pytest
from httpx import AsyncClient

from app.services.rig import readiness as readiness_service
from app.services.venue_import.apply import TAG_PATCH_UNCONFIRMED

FROM_PHOTO = ["position_source:template", "position_unconfirmed", TAG_PATCH_UNCONFIRMED]
CHECKED = ["position_source:csv"]


async def build_rig(client: AsyncClient, sample_rig_data, sample_fixture_data, lights):
    """A rig of `lights`: (name, address, tags) each, all of the sample profile's first mode."""
    rig = await client.post("/api/rigs/", json=sample_rig_data)
    assert rig.status_code == 201, rig.text
    rig_id = rig.json()["id"]
    profile = await client.post("/api/fixtures/", json=sample_fixture_data)
    assert profile.status_code in (200, 201), profile.text
    profile = profile.json()
    ids = {}
    for name, address, tags in lights:
        added = await client.post(f"/api/rigs/{rig_id}/fixtures", json={
            "fixture_id": profile["id"], "mode_id": profile["modes"][0]["id"], "universe": 0,
            "dmx_address": address, "name": name, "group_name": "Spots", "tags": list(tags),
            "position_x": 0.0, "position_y": 5.0, "position_z": 0.0,
        })
        assert added.status_code == 201, added.text
        ids[name] = added.json()["id"]
    return rig_id, ids, profile


async def check(client: AsyncClient, rig_id: int) -> dict:
    response = await client.get(f"/api/rigs/{rig_id}/readiness")
    assert response.status_code == 200, response.text
    return {c["id"]: c for c in response.json()["checks"]}["patch_unconfirmed"]


async def tags_by_name(client: AsyncClient, rig_id: int) -> dict:
    listed = await client.get(f"/api/rigs/{rig_id}/fixtures")
    assert listed.status_code == 200, listed.text
    return {entry["name"]: entry["tags"] or [] for entry in listed.json()}


def confirm_path(rig_id: int) -> str:
    return f"/api/rigs/{rig_id}/readiness/fix/confirm-patch"


# ---------------------------------------------------------------------------
# The readiness check
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_unconfirmed_patch_warns_naming_each_fixture(client, sample_rig_data, sample_fixture_data):
    rig_id, ids, _ = await build_rig(client, sample_rig_data, sample_fixture_data, [
        ("Spot 1", 1, FROM_PHOTO), ("Spot 2", 41, FROM_PHOTO), ("Wash 1", 81, CHECKED),
    ])

    found = await check(client, rig_id)

    assert found["status"] == "warn"
    assert found["title"] == "Patch read from a photo"
    assert found["fixture_count"] == 2
    assert found["fixture_ids"] == sorted([ids["Spot 1"], ids["Spot 2"]])
    assert found["fixture_names"] == [
        {"id": ids["Spot 1"], "name": "Spot 1"}, {"id": ids["Spot 2"], "name": "Spot 2"},
    ]
    assert "Spot 1 and Spot 2" in found["message"]
    assert "paper sheet" in found["message"] and "flash-and-tap" in found["message"]
    assert found["fix"] == "confirm-patch"


@pytest.mark.asyncio
async def test_no_unconfirmed_patch_is_ok(client, sample_rig_data, sample_fixture_data):
    rig_id, _, _ = await build_rig(client, sample_rig_data, sample_fixture_data, [
        ("Spot 1", 1, CHECKED), ("Spot 2", 41, CHECKED),
    ])

    found = await check(client, rig_id)

    assert found["status"] == "ok"
    assert found["fixture_count"] == 0 and found["fixture_ids"] == []
    assert found["fix"] is None


def test_unconfirmed_patch_names_at_most_twenty():
    class Row:
        def __init__(self, i):
            self.id, self.name, self.tags = i, f"Par {i}", [TAG_PATCH_UNCONFIRMED]

    found = readiness_service.check_patch_unconfirmed([Row(i) for i in range(1, 26)])

    assert found["status"] == "warn" and found["fixture_count"] == 25
    assert len(found["fixture_names"]) == 20
    assert "Par 20 and 5 more" in found["message"] and "Par 21" not in found["message"]


# ---------------------------------------------------------------------------
# Confirm
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_confirm_unconfirmed_by_ids_clears_only_those(client, sample_rig_data, sample_fixture_data):
    rig_id, ids, _ = await build_rig(client, sample_rig_data, sample_fixture_data, [
        ("Spot 1", 1, FROM_PHOTO), ("Spot 2", 41, FROM_PHOTO), ("Spot 3", 81, FROM_PHOTO),
    ])

    response = await client.post(confirm_path(rig_id), json={"fixture_ids": [ids["Spot 2"], 999999]})

    assert response.status_code == 200, response.text
    body = response.json()
    assert [c["id"] for c in body["confirmed"]] == [ids["Spot 2"]]
    assert body["not_found"] == [999999]
    assert body["remaining"] == 2
    tags = await tags_by_name(client, rig_id)
    assert TAG_PATCH_UNCONFIRMED not in tags["Spot 2"]
    # The position flag is a different question: Confirm leaves it alone.
    assert "position_unconfirmed" in tags["Spot 2"]
    assert TAG_PATCH_UNCONFIRMED in tags["Spot 1"] and TAG_PATCH_UNCONFIRMED in tags["Spot 3"]
    assert (await check(client, rig_id))["fixture_count"] == 2


@pytest.mark.asyncio
async def test_confirm_all_unconfirmed_clears_the_check(client, sample_rig_data, sample_fixture_data):
    rig_id, _, _ = await build_rig(client, sample_rig_data, sample_fixture_data, [
        ("Spot 1", 1, FROM_PHOTO), ("Spot 2", 41, FROM_PHOTO), ("Wash 1", 81, CHECKED),
    ])

    response = await client.post(confirm_path(rig_id), json={"all": True})

    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["confirmed"]) == 2 and body["remaining"] == 0
    assert all(TAG_PATCH_UNCONFIRMED not in t for t in (await tags_by_name(client, rig_id)).values())
    assert (await check(client, rig_id))["status"] == "ok"

    again = await client.post(confirm_path(rig_id), json={"all": True})
    assert again.status_code == 200 and again.json()["confirmed"] == []


@pytest.mark.asyncio
async def test_confirm_unconfirmed_with_nothing_named_is_refused(client, sample_rig_data, sample_fixture_data):
    rig_id, _, _ = await build_rig(client, sample_rig_data, sample_fixture_data, [("Spot 1", 1, FROM_PHOTO)])

    for body in ({}, {"fixture_ids": []}, {"all": False}):
        response = await client.post(confirm_path(rig_id), json=body)
        assert response.status_code == 400, (body, response.text)
    assert TAG_PATCH_UNCONFIRMED in (await tags_by_name(client, rig_id))["Spot 1"]


@pytest.mark.asyncio
async def test_confirm_unconfirmed_on_a_missing_rig_is_404(client):
    response = await client.post(confirm_path(987654), json={"all": True})
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Editing the patch by hand
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_editing_the_address_clears_unconfirmed(client, sample_rig_data, sample_fixture_data):
    rig_id, ids, _ = await build_rig(client, sample_rig_data, sample_fixture_data, [
        ("Spot 1", 1, FROM_PHOTO), ("Spot 2", 41, FROM_PHOTO),
    ])

    response = await client.put(f"/api/rigs/{rig_id}/fixtures/{ids['Spot 1']}", json={"dmx_address": 201})

    assert response.status_code == 200, response.text
    assert TAG_PATCH_UNCONFIRMED not in response.json()["tags"]
    tags = await tags_by_name(client, rig_id)
    assert TAG_PATCH_UNCONFIRMED not in tags["Spot 1"]
    assert TAG_PATCH_UNCONFIRMED in tags["Spot 2"]


@pytest.mark.asyncio
async def test_editing_universe_or_mode_clears_unconfirmed(client, sample_rig_data, sample_fixture_data):
    rig_id, ids, profile = await build_rig(client, sample_rig_data, sample_fixture_data, [
        ("Spot 1", 1, FROM_PHOTO), ("Spot 2", 41, FROM_PHOTO),
    ])
    modes = [m["id"] for m in profile["modes"]]

    moved = await client.put(f"/api/rigs/{rig_id}/fixtures/{ids['Spot 1']}", json={"universe": 1})
    assert moved.status_code == 200, moved.text
    if len(modes) > 1:
        remoded = await client.put(f"/api/rigs/{rig_id}/fixtures/{ids['Spot 2']}", json={"mode_id": modes[1]})
    else:
        remoded = await client.put(f"/api/rigs/{rig_id}/fixtures/{ids['Spot 2']}", json={"mode_id": None})
    assert remoded.status_code == 200, remoded.text

    tags = await tags_by_name(client, rig_id)
    assert TAG_PATCH_UNCONFIRMED not in tags["Spot 1"]
    assert TAG_PATCH_UNCONFIRMED not in tags["Spot 2"]


@pytest.mark.asyncio
async def test_a_stale_tags_list_in_the_edit_does_not_put_unconfirmed_back(
    client, sample_rig_data, sample_fixture_data,
):
    rig_id, ids, _ = await build_rig(client, sample_rig_data, sample_fixture_data, [("Spot 1", 1, FROM_PHOTO)])

    response = await client.put(
        f"/api/rigs/{rig_id}/fixtures/{ids['Spot 1']}", json={"dmx_address": 17, "tags": FROM_PHOTO},
    )

    assert response.status_code == 200, response.text
    assert TAG_PATCH_UNCONFIRMED not in response.json()["tags"]


@pytest.mark.asyncio
async def test_saving_the_same_patch_or_renaming_keeps_unconfirmed(client, sample_rig_data, sample_fixture_data):
    rig_id, ids, profile = await build_rig(client, sample_rig_data, sample_fixture_data, [("Spot 1", 1, FROM_PHOTO)])

    same = await client.put(f"/api/rigs/{rig_id}/fixtures/{ids['Spot 1']}", json={
        "universe": 0, "dmx_address": 1, "mode_id": profile["modes"][0]["id"], "name": "Spot One",
    })

    assert same.status_code == 200, same.text
    assert TAG_PATCH_UNCONFIRMED in same.json()["tags"]


@pytest.mark.asyncio
async def test_batch_edit_clears_unconfirmed_on_address_change_not_on_a_drag(
    client, sample_rig_data, sample_fixture_data,
):
    rig_id, ids, _ = await build_rig(client, sample_rig_data, sample_fixture_data, [
        ("Spot 1", 1, FROM_PHOTO), ("Spot 2", 41, FROM_PHOTO),
    ])

    response = await client.put(f"/api/rigs/{rig_id}/fixtures/batch-update", json={"fixtures": [
        {"id": ids["Spot 1"], "dmx_address": 301},
        {"id": ids["Spot 2"], "position_x": 1.5, "position_y": 5.0, "position_z": -1.0},
    ]})

    assert response.status_code == 200, response.text
    tags = await tags_by_name(client, rig_id)
    assert TAG_PATCH_UNCONFIRMED not in tags["Spot 1"]
    assert TAG_PATCH_UNCONFIRMED in tags["Spot 2"], "moving a light says nothing about its patch"
