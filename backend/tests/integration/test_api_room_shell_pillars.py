"""
Pillars over HTTP (slice 45, backlog #55)
=========================================

POST, PATCH and DELETE /api/rigs/{id}/room-shell/pillars[/{index}] add, change
and delete a pillar; POST .../room-shell/undo takes each back. A scan with a
column in it stores the pillar and names it in the assumptions, and a scan
applied again keeps the pillars a person set.

What has to hold: each change is stored in the database row, is one undo step
and, where no fixture stands in the pillar, moves none (slice 49 slides one
that does: test_api_pillar_edit_slides.py); one outside the walls, or with sizes out of range, is
refused and writes nothing; `shape` is refused for every other kind; and a wall
moved in past a pillar lists it as outside.
"""

import pytest
from httpx import AsyncClient

from tests.integration.test_api_room_scan import build_rig, fixtures_by_name, upload
from tests.integration.test_api_room_shell_adjust import NO_EDITS, column, rig_of, stored
from tests.unit.room_scan_meshes import merge, room_mesh, write_obj
from tests.unit.test_room_scan_pillars import cylinder

PATH = "/api/rigs/{}/room-shell/pillars"


def with_column() -> bytes:
    vertices, faces = merge([room_mesh(), cylinder(2.0, 1.5, 0.25, 0.0, 5.0)])
    return write_obj(vertices, faces)


class TestByHand:

    @pytest.mark.asyncio
    async def test_add_edit_delete_and_undo_each(self, client: AsyncClient, db_session, sample_rig_data, sample_fixture_data):
        rig_id, scanned = await stored(client, sample_rig_data, sample_fixture_data)
        assert scanned["pillars"] == []
        fixtures = await fixtures_by_name(client, rig_id)

        added = await client.post(PATH.format(rig_id), json={"center_x": -2.0, "center_z": 1.0, "radius": 0.3})
        assert added.status_code == 201, added.text
        answer = added.json()
        assert answer["index"] == 0 and answer["fixtures_moved"] == []
        assert answer["item"]["shape"] == "round" and answer["item"]["added_by_hand"] is True
        assert answer["undo"] == {"available": 1, "label": "Pillar 1 added"}
        assert (await column(db_session, rig_id))["pillars"] == [answer["item"]]

        edited = await client.patch(PATH.format(rig_id) + "/0", json={"shape": "box", "width": 0.8, "heading_deg": 20})
        assert edited.status_code == 200, edited.text
        item = edited.json()["item"]
        assert (item["shape"], item["width"], item["depth"], item["heading_deg"]) == ("box", 0.8, 0.6, 20.0)
        # A round pillar had no heading: made a box at one, it was not turned from anything.
        assert edited.json()["undo"]["label"] == "Pillar 1 made a box and resized"

        same = await client.patch(PATH.format(rig_id) + "/0", json={"width": 0.8})
        assert same.json()["changed"] is False and same.json()["undo"]["available"] == 2

        deleted = await client.delete(PATH.format(rig_id) + "/0")
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["room_shell"]["pillars"] == []
        # Added by hand: no record that would keep a later scan's pillar there out.
        assert "deleted_pillars" not in deleted.json()["room_shell"]

        for label, left in (("Pillar 1 deleted", 1), ("Pillar 1 made a box and resized", 1), ("Pillar 1 added", 0)):
            undone = await client.post(f"/api/rigs/{rig_id}/room-shell/undo")
            assert undone.status_code == 200 and undone.json()["undone"] == label
            assert len(undone.json()["room_shell"]["pillars"]) == left
        assert (await rig_of(client, rig_id))["room_shell_edits"] == NO_EDITS
        assert await fixtures_by_name(client, rig_id) == fixtures

    @pytest.mark.asyncio
    @pytest.mark.parametrize("body, words", [
        ({"center_x": 5.9, "center_z": 0.0, "radius": 0.3}, "outside the walls"),
        ({"center_x": 0.0, "center_z": 0.0, "radius": 3.0}, "radius"),
        ({"center_x": 0.0, "center_z": 0.0, "radius": 0.3, "riser_kind": "stage"}, "riser kind"),
        ({"center_x": 0.0, "center_z": 0.0, "shape": "star"}, "round, box"),
    ])
    async def test_refused_and_nothing_written(self, client, db_session, sample_rig_data, sample_fixture_data, body, words):
        rig_id, scanned = await stored(client, sample_rig_data, sample_fixture_data)
        response = await client.post(PATH.format(rig_id), json=body)
        assert response.status_code == 422 and words in response.json()["detail"]
        assert (await column(db_session, rig_id)) == scanned
        assert (await rig_of(client, rig_id))["room_shell_edits"] == NO_EDITS

    @pytest.mark.asyncio
    async def test_shape_is_refused_for_a_raised_area(self, client, sample_rig_data, sample_fixture_data):
        rig_id, _ = await stored(client, sample_rig_data, sample_fixture_data)
        response = await client.patch(f"/api/rigs/{rig_id}/room-shell/risers/0", json={"shape": "round"})
        assert response.status_code == 422 and "Only a pillar" in response.json()["detail"]

    @pytest.mark.asyncio
    async def test_a_wall_moved_in_past_a_pillar_lists_it_outside(self, client, sample_rig_data, sample_fixture_data):
        rig_id, _ = await stored(client, sample_rig_data, sample_fixture_data)
        assert (await client.post(PATH.format(rig_id), json={"center_x": 5.0, "center_z": 0.0, "radius": 0.3})).status_code == 201
        walls = await client.patch(
            f"/api/rigs/{rig_id}/room-shell/outline",
            json={"corners": [[-6, -4.5], [4, -4.5], [4, 4.5], [-6, 4.5]]},
        )
        assert walls.status_code == 200, walls.text
        pillars = [item for item in walls.json()["outside"]["items"] if item["kind"] == "pillars"]
        assert pillars == [{"kind": "pillars", "index": 0, "name": "Pillar 1", "reason": "outside the walls",
                            "already_outside": False}]


class TestFromTheScan:

    @pytest.mark.asyncio
    async def test_a_scanned_column_is_stored_and_named_and_kept_by_hand_on_a_new_reading(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data)
        applied = await client.post(
            f"/api/rigs/{rig_id}/room-scan", files=upload("club.obj", with_column()), params={"apply": True},
        )
        assert applied.status_code == 200, applied.text
        answer = applied.json()
        assert answer["summary"]["pillars"] == 1
        assert answer["room_shell"]["pillars"][0]["shape"] == "round"
        assert any(line.startswith("Pillar 1 was read as a pillar") for line in answer["assumptions"])

        # The scanned pillar deleted, one added by hand: a new reading keeps both of those.
        assert (await client.delete(PATH.format(rig_id) + "/0")).status_code == 200
        assert (await client.post(PATH.format(rig_id), json={"name": "Bar post", "center_x": -3.0, "center_z": 2.0,
                                                             "radius": 0.15})).status_code == 201
        again = await client.post(
            f"/api/rigs/{rig_id}/room-scan", files=upload("club.obj", with_column()), params={"apply": True},
        )
        assert again.status_code == 200, again.text
        shell = again.json()["room_shell"]
        assert [p["name"] for p in shell["pillars"]] == ["Bar post"]
        assert len(shell["deleted_pillars"]) == 1
        assert any("left out" in line for line in again.json()["assumptions"])
