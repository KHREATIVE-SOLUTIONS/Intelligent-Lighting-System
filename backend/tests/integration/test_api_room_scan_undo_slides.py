"""
The scan's Undo puts back the fixtures the scan slid out of its pillars (backlog #74)
=====================================================================================

Since slice 49 a scan applied with its fixtures slides any fixture it does not
move (a confirmed or tapped one) that stands inside one of the scan's pillars
clear of it, and lists each in the answer's `pillar_slides` with where it was
(`from`). Until #74 the scan's Undo left them where they were slid; now it puts
each back to exactly its `from`, as the room's own Undo puts back a pillar's
slides, unless it has been moved since.

What has to hold: after an apply, POST .../room-scan/undo puts the slid fixture
back at its `pillar_slides[].from` with its tags as they were; one moved since
is left alone and named; a second scan keeps the first's record of the slide;
Edit Room's own pillar Undo is untouched by any of it.
"""

import pytest
from httpx import AsyncClient

from tests.integration.test_api_pillar_edit_slides import PILLARS, place, put_at
from tests.integration.test_api_room_scan import build_rig, fixtures_by_name, upload
from tests.integration.test_api_room_shell_pillars import with_column


def point(slide_place: dict) -> tuple:
    return slide_place["x"], slide_place["y"], slide_place["z"]


async def applied_with_a_slide(client: AsyncClient, rig_id: int) -> dict:
    """Spot 1 put inside the scan's column (2.0, 1.5), then the scan applied: its answer."""
    await put_at(client, rig_id, "Spot 1", 2.0, 1.0, 1.5)
    applied = await client.post(
        f"/api/rigs/{rig_id}/room-scan", files=upload("club.obj", with_column()), params={"apply": True},
    )
    assert applied.status_code == 200, applied.text
    answer = applied.json()
    assert [slide["name"] for slide in answer["applied"]["pillar_slides"]] == ["Spot 1"]
    return answer


class TestScanUndoPutsSlidesBack:
    """The scan's column stands at (2.0, 1.5), 0.25 m in radius (test_api_room_shell_pillars.with_column)."""

    @pytest.mark.asyncio
    async def test_undo_after_an_apply_puts_the_slid_fixture_back_at_its_from(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data)
        answer = await applied_with_a_slide(client, rig_id)
        slide = answer["applied"]["pillar_slides"][0]
        assert answer["applied"]["undo_available"] >= 1
        slid = (await fixtures_by_name(client, rig_id))["Spot 1"]
        assert place(slid) != point(slide["from"])

        preview = await client.get(f"/api/rigs/{rig_id}/room-scan/undo")
        assert preview.status_code == 200, preview.text
        assert [entry["name"] for entry in preview.json()["pillar_slides"]] == ["Spot 1"]
        assert preview.json()["available"] >= 1

        undone = await client.post(f"/api/rigs/{rig_id}/room-scan/undo")
        assert undone.status_code == 200, undone.text
        body = undone.json()
        assert [entry["name"] for entry in body["pillar_slides_restored"]] == ["Spot 1"]
        assert body["pillar_slides_skipped"] == []
        assert "1 fixture the scan slid out of a pillar put back where it stood before it." in body["message"]

        spot = (await fixtures_by_name(client, rig_id))["Spot 1"]
        assert place(spot) == point(slide["from"]) == (2.0, 1.0, 1.5)
        # A place only: tags and heading are as the slide left them, which is as they were.
        assert spot["tags"] == slid["tags"] and spot["rotation_y"] == slid["rotation_y"]
        # The record is spent, and the room stays.
        after = await client.get(f"/api/rigs/{rig_id}/room-scan/undo")
        assert after.json()["available"] == 0 and "pillar_slides" not in after.json()
        assert (await client.get(f"/api/rigs/{rig_id}")).json()["room_shell"]["pillars"]

    @pytest.mark.asyncio
    async def test_a_slid_fixture_moved_since_is_left_alone_and_named(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data)
        await applied_with_a_slide(client, rig_id)
        moved = await put_at(client, rig_id, "Spot 1", -1.0, 1.0, 0.5)

        undone = await client.post(f"/api/rigs/{rig_id}/room-scan/undo")
        assert undone.status_code == 200, undone.text
        body = undone.json()
        assert body["pillar_slides_restored"] == []
        assert [(entry["name"], entry["reason"]) for entry in body["pillar_slides_skipped"]] == [
            ("Spot 1", "it was moved since"),
        ]
        assert "left alone, because it has been moved since." in body["message"]
        assert place((await fixtures_by_name(client, rig_id))["Spot 1"]) == place(moved)

    @pytest.mark.asyncio
    async def test_a_second_scan_keeps_the_first_scans_slide_and_one_undo_puts_it_back(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data)
        first = await applied_with_a_slide(client, rig_id)
        # The same room again: Spot 1 is already clear of the column, so this one slides nothing.
        again = await client.post(
            f"/api/rigs/{rig_id}/room-scan", files=upload("club.obj", with_column()), params={"apply": True},
        )
        assert again.status_code == 200, again.text
        assert "pillar_slides" not in again.json()["applied"]

        undone = await client.post(f"/api/rigs/{rig_id}/room-scan/undo")
        assert [entry["name"] for entry in undone.json()["pillar_slides_restored"]] == ["Spot 1"]
        spot = (await fixtures_by_name(client, rig_id))["Spot 1"]
        assert place(spot) == point(first["applied"]["pillar_slides"][0]["from"])

    @pytest.mark.asyncio
    async def test_taking_the_room_off_with_its_fixtures_leaves_the_slide_to_the_scans_undo(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data)
        answer = await applied_with_a_slide(client, rig_id)
        slid = (await fixtures_by_name(client, rig_id))["Spot 1"]

        removed = await client.delete(f"/api/rigs/{rig_id}/room-shell", params={"restore_fixtures": True})
        assert removed.status_code == 200, removed.text
        # As before #74, the slid fixture stays where it was slid; but its record is kept, not thrown away.
        assert (await fixtures_by_name(client, rig_id))["Spot 1"] == slid
        assert removed.json()["undo_available"] == 1
        assert "Undo room scan moves still puts it back." in removed.json()["message"]
        assert "no room scan moves to undo" not in removed.json()["message"]

        undone = await client.post(f"/api/rigs/{rig_id}/room-scan/undo")
        assert [entry["name"] for entry in undone.json()["pillar_slides_restored"]] == ["Spot 1"]
        assert place((await fixtures_by_name(client, rig_id))["Spot 1"]) == point(
            answer["applied"]["pillar_slides"][0]["from"],
        )

    @pytest.mark.asyncio
    async def test_a_scan_without_slides_answers_its_undo_as_before(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data)
        applied = await client.post(
            f"/api/rigs/{rig_id}/room-scan", files=upload("club.obj", with_column()), params={"apply": True},
        )
        assert "pillar_slides" not in applied.json()["applied"]
        assert "pillar_slides" not in ((await client.get(f"/api/rigs/{rig_id}")).json()["room_scan_undo"] or {})
        undone = await client.post(f"/api/rigs/{rig_id}/room-scan/undo")
        assert undone.status_code == 200, undone.text
        assert "pillar_slides_restored" not in undone.json() and "pillar_slides_skipped" not in undone.json()
        assert "slid out of a pillar" not in undone.json()["message"]


class TestEditRoomPillarUndoAsBefore:

    @pytest.mark.asyncio
    async def test_the_rooms_undo_takes_back_its_own_pillar_slide_only_and_the_scans_undo_its_own(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data)
        scan = await applied_with_a_slide(client, rig_id)
        await put_at(client, rig_id, "Spot 2", -2.05, 1.0, 1.0)
        before_edit = await fixtures_by_name(client, rig_id)

        added = await client.post(PILLARS.format(rig_id), json={"center_x": -2.0, "center_z": 1.0, "radius": 0.3})
        assert added.status_code == 201, added.text
        assert [move["name"] for move in added.json()["fixtures_moved"]] == ["Spot 2"]

        # The room's Undo: its pillar and the fixture it slid, exactly as before #74; the scan's slide stays.
        undone = await client.post(f"/api/rigs/{rig_id}/room-shell/undo")
        assert undone.status_code == 200, undone.text
        assert "1 fixture put back where it stood before it." in undone.json()["message"]
        assert await fixtures_by_name(client, rig_id) == before_edit
        assert (await client.get(f"/api/rigs/{rig_id}/room-scan/undo")).json()["pillar_slides"]

        # Then the scan's Undo: the scan's slide, and nothing of Spot 2.
        scan_undone = await client.post(f"/api/rigs/{rig_id}/room-scan/undo")
        assert [entry["name"] for entry in scan_undone.json()["pillar_slides_restored"]] == ["Spot 1"]
        after = await fixtures_by_name(client, rig_id)
        assert place(after["Spot 1"]) == point(scan["applied"]["pillar_slides"][0]["from"])
        assert after["Spot 2"] == before_edit["Spot 2"]
