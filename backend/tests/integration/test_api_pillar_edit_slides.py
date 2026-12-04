"""
A pillar added, moved or resized, or read by a scan, slides the fixtures standing in it (slice 49, backlog #58)
=============================================================================================================

Until slice 48 editing a pillar moved no fixture: one standing where a pillar
was put stayed inside it until it was next placed. Now a pillar added or
changed in Edit Room, and a room a scan stores, slide any fixture standing
inside a pillar (its footprint grown by 0.15 m, between its base and its top)
clear of it inside the walls, by slice 47's rule, and the message names them.

What has to hold: the slide is in the same step of the room's Undo, which
puts the fixture back exactly; a fixture already clear, or a pillar where
nothing stands, is answered and stored exactly as before; a scan's preview
and apply agree; tags are never changed; move_fixtures false slides nothing;
and taking the room off puts every place back exactly.
"""

import pytest
from httpx import AsyncClient

from tests.integration.test_api_place_clear_of_pillars import clear_of
from tests.integration.test_api_room_scan import build_rig, fixtures_by_name, upload
from tests.integration.test_api_room_shell_adjust import stored
from tests.integration.test_api_room_shell_pillars import with_column

PILLARS = "/api/rigs/{}/room-shell/pillars"


async def put_at(client: AsyncClient, rig_id: int, name: str, x: float, y: float, z: float) -> dict:
    spot = (await fixtures_by_name(client, rig_id))[name]
    placed = await client.put(
        f"/api/rigs/{rig_id}/fixtures/{spot['id']}/position", json={"position_x": x, "position_y": y, "position_z": z},
    )
    assert placed.status_code == 200, placed.text
    return placed.json()


def place(fixture: dict) -> tuple:
    return fixture["position_x"], fixture["position_y"], fixture["position_z"]


class TestByHand:

    @pytest.mark.asyncio
    async def test_a_pillar_added_on_a_fixture_slides_it_and_one_undo_puts_both_back(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id, _ = await stored(client, sample_rig_data, sample_fixture_data)
        await put_at(client, rig_id, "Spot 1", 1.05, 1.0, 1.0)
        before = await fixtures_by_name(client, rig_id)

        added = await client.post(PILLARS.format(rig_id), json={"center_x": 1.0, "center_z": 1.0, "radius": 0.3})
        assert added.status_code == 201, added.text
        answer = added.json()
        assert answer["message"] == (
            "Pillar 1 was added to the stored room as a pillar. "
            "Pillar 1: 1 fixture standing inside it was slid clear of it: Spot 1."
        )
        assert [move["clear_of"] for move in answer["fixtures_moved"]] == ["Pillar 1"]
        assert answer["undo"]["label"] == "Pillar 1 added, with 1 fixture"

        after = await fixtures_by_name(client, rig_id)
        spot = after["Spot 1"]
        assert clear_of(answer["item"], spot["position_x"], spot["position_z"])
        # Along X, the nearer way, at its own depth and height; nothing else of it, and no other fixture, changes.
        assert (spot["position_y"], spot["position_z"]) == (1.0, 1.0) and spot["position_x"] > 1.0
        assert spot["tags"] == before["Spot 1"]["tags"]
        assert {name: f for name, f in after.items() if name != "Spot 1"} == {
            name: f for name, f in before.items() if name != "Spot 1"
        }

        undone = await client.post(f"/api/rigs/{rig_id}/room-shell/undo")
        assert undone.status_code == 200, undone.text
        assert undone.json()["undone"] == "Pillar 1 added, with 1 fixture"
        assert "1 fixture put back where it stood before it." in undone.json()["message"]
        assert undone.json()["room_shell"]["pillars"] == []
        assert await fixtures_by_name(client, rig_id) == before

    @pytest.mark.asyncio
    async def test_a_pillar_where_nothing_stands_moves_nothing_and_says_so_as_before(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id, _ = await stored(client, sample_rig_data, sample_fixture_data)
        await put_at(client, rig_id, "Spot 1", 1.0, 3.0, 1.0)
        before = await fixtures_by_name(client, rig_id)

        far = await client.post(PILLARS.format(rig_id), json={"center_x": -3.0, "center_z": 2.0, "radius": 0.3})
        assert far.json()["message"] == "Pillar 1 was added to the stored room as a pillar. No fixture was moved."
        assert far.json()["fixtures_moved"] == [] and far.json()["undo"]["label"] == "Pillar 1 added"
        # A short pillar under a light hung at 3 m: not in it.
        short = await client.post(PILLARS.format(rig_id), json={
            "center_x": 1.0, "center_z": 1.0, "radius": 0.3, "height": 1.5,
        })
        assert short.json()["fixtures_moved"] == []
        assert short.json()["message"].endswith("No fixture was moved.")
        assert await fixtures_by_name(client, rig_id) == before

    @pytest.mark.asyncio
    async def test_a_pillar_moved_or_grown_onto_a_fixture_slides_it(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id, _ = await stored(client, sample_rig_data, sample_fixture_data)
        await put_at(client, rig_id, "Spot 1", 1.0, 1.0, 1.0)
        added = await client.post(PILLARS.format(rig_id), json={"center_x": -1.0, "center_z": 1.0, "radius": 0.3})
        assert added.json()["fixtures_moved"] == []

        moved = await client.patch(PILLARS.format(rig_id) + "/0", json={"center_x": 0.9})
        assert moved.status_code == 200, moved.text
        answer = moved.json()
        assert [move["name"] for move in answer["fixtures_moved"]] == ["Spot 1"]
        assert answer["message"].endswith("Pillar 1: 1 fixture standing inside it was slid clear of it: Spot 1.")
        assert answer["undo"]["label"].endswith(", with 1 fixture")
        spot = (await fixtures_by_name(client, rig_id))["Spot 1"]
        assert clear_of(answer["item"], spot["position_x"], spot["position_z"])

        # Grown past where it was slid to: slid again, further (with any other fixture it now takes in).
        grown = await client.patch(PILLARS.format(rig_id) + "/0", json={"radius": 0.8})
        assert "Spot 1" in [move["name"] for move in grown.json()["fixtures_moved"]]
        assert {move["clear_of"] for move in grown.json()["fixtures_moved"]} == {"Pillar 1"}
        spot = (await fixtures_by_name(client, rig_id))["Spot 1"]
        assert clear_of(grown.json()["item"], spot["position_x"], spot["position_z"])

        # Two undos: the fixture is where it was put before either.
        for _ in range(2):
            assert (await client.post(f"/api/rigs/{rig_id}/room-shell/undo")).status_code == 200
        assert place((await fixtures_by_name(client, rig_id))["Spot 1"]) == (1.0, 1.0, 1.0)

    @pytest.mark.asyncio
    async def test_deleting_a_pillar_moves_nothing(self, client: AsyncClient, sample_rig_data, sample_fixture_data):
        rig_id, _ = await stored(client, sample_rig_data, sample_fixture_data)
        await client.post(PILLARS.format(rig_id), json={"center_x": -3.0, "center_z": 2.0, "radius": 0.3})
        before = await fixtures_by_name(client, rig_id)
        deleted = await client.delete(PILLARS.format(rig_id) + "/0")
        assert deleted.json()["fixtures_moved"] == []
        assert await fixtures_by_name(client, rig_id) == before


class TestFromTheScan:
    """The scan's column stands at (2.0, 1.5), 0.25 m in radius (test_api_room_shell_pillars.with_column)."""

    @pytest.mark.asyncio
    async def test_a_fixture_the_scan_may_not_move_standing_in_a_scanned_column_is_slid_and_previewed_so(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data)
        # Saved through the position route with no room yet: stored exactly, and the scan may not move it.
        await put_at(client, rig_id, "Spot 1", 2.0, 1.0, 1.5)
        before = (await fixtures_by_name(client, rig_id))["Spot 1"]

        preview = await client.post(f"/api/rigs/{rig_id}/room-scan", files=upload("club.obj", with_column()))
        assert preview.status_code == 200, preview.text
        slides = preview.json()["fixtures"]["pillar_slides"]
        assert [slide["name"] for slide in slides] == ["Spot 1"]
        assert any("standing inside it was slid clear of it: Spot 1." in line for line in preview.json()["warnings"])
        assert place((await fixtures_by_name(client, rig_id))["Spot 1"]) == (2.0, 1.0, 1.5)

        applied = await client.post(
            f"/api/rigs/{rig_id}/room-scan", files=upload("club.obj", with_column()), params={"apply": True},
        )
        assert applied.status_code == 200, applied.text
        answer = applied.json()
        assert answer["applied"]["pillar_slides"] == slides
        assert "Spot 1." in answer["applied"]["message"]
        spot = (await fixtures_by_name(client, rig_id))["Spot 1"]
        assert (spot["position_x"], spot["position_z"]) == (slides[0]["to"]["x"], slides[0]["to"]["z"])
        assert clear_of(answer["room_shell"]["pillars"][0], spot["position_x"], spot["position_z"])
        # A place only: its tags are as they were.
        assert spot["tags"] == before["tags"] and spot["position_y"] == 1.0

        # Taking the room off with its fixtures leaves the slid one where it was slid, and does not
        # list it as skipped. (Backlog #74: the scan's own Undo can still put it back afterwards.)
        removed = await client.delete(f"/api/rigs/{rig_id}/room-shell", params={"restore_fixtures": True})
        assert removed.status_code == 200, removed.text
        assert all(entry["name"] != "Spot 1" for entry in removed.json()["skipped_fixtures"])
        assert (await fixtures_by_name(client, rig_id))["Spot 1"] == spot

    @pytest.mark.asyncio
    async def test_move_fixtures_false_slides_nothing_and_a_clear_rig_says_nothing_new(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data)
        await put_at(client, rig_id, "Spot 1", 2.0, 1.0, 1.5)
        kept = await client.post(
            f"/api/rigs/{rig_id}/room-scan", files=upload("club.obj", with_column()),
            params={"apply": True, "move_fixtures": False},
        )
        assert kept.status_code == 200, kept.text
        assert "pillar_slides" not in kept.json()["fixtures"] and "pillar_slides" not in kept.json()["applied"]
        assert place((await fixtures_by_name(client, rig_id))["Spot 1"]) == (2.0, 1.0, 1.5)

        other = await build_rig(client, sample_rig_data, sample_fixture_data)
        plain = await client.post(
            f"/api/rigs/{other}/room-scan", files=upload("club.obj", with_column()), params={"apply": True},
        )
        assert "pillar_slides" not in plain.json()["fixtures"] and "pillar_slides" not in plain.json()["applied"]
        assert not any("standing inside it" in line for line in plain.json()["warnings"])
