"""The scanned room's display copy over HTTP (slice 38): GET /api/rigs/{id}/room-scan/mesh.

Stored on apply, in the shell's frame; replaced by the next apply; gone with the
room; 404 where there is none. No fixture is moved by it.
"""

import json
import struct

import numpy as np
import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update

from app.models.room_mesh import RigRoomMesh
from app.services.room_scan.gltf import parse_glb
from tests.integration.test_api_room_scan import build_rig, fixtures_by_name, scan_file, upload
from tests.unit.room_scan_meshes import (
    BIG_ROOM, STAGE, as_scanned, big_room_mesh, room_mesh, sample_surface, write_obj, write_ply,
)


def points_primitive(glb: bytes) -> dict:
    """The one primitive of a served GLB, from its JSON chunk."""
    length, _ = struct.unpack_from("<II", glb, 12)
    [primitive] = json.loads(glb[20:20 + length])["meshes"][0]["primitives"]
    return primitive


async def mesh_of(client: AsyncClient, rig_id: int):
    response = await client.get(f"/api/rigs/{rig_id}/room-scan/mesh")
    return response


async def apply(client: AsyncClient, rig_id: int, name: str, content: bytes, **params) -> dict:
    response = await client.post(
        f"/api/rigs/{rig_id}/room-scan", params={"apply": "true", **params}, files=upload(name, content),
    )
    assert response.status_code == 200, response.text
    return response.json()


class TestRoomScanMesh:

    @pytest.mark.asyncio
    async def test_apply_stores_a_copy_where_the_shell_is(self, client: AsyncClient, sample_rig_data, sample_fixture_data):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data)
        assert (await mesh_of(client, rig_id)).status_code == 404
        assert (await client.get(f"/api/rigs/{rig_id}")).json()["room_mesh_info"] is None

        answer = await apply(client, rig_id, "club.obj", scan_file())
        rig = (await client.get(f"/api/rigs/{rig_id}")).json()
        info = rig["room_mesh_info"]
        assert info["triangles"] > 0 and info["textured"] is False and info["colours"] is False
        assert info["file"] == "club.obj" and len(info["stamp"]) == 12

        response = await mesh_of(client, rig_id)
        assert response.status_code == 200
        assert response.headers["content-type"] == "model/gltf-binary"
        assert response.content[:4] == b"glTF" and len(response.content) == info["bytes"]
        points = parse_glb(response.content, "room.glb").vertices

        # A box room turned, moved, Z-up and in cm lands on the stored shell's walls, floor and ceiling.
        room = rig["room_shell"]["room"]
        assert points.min(axis=0) == pytest.approx([-room["width"] / 2, 0.0, -room["depth"] / 2], abs=0.06)
        assert points.max(axis=0) == pytest.approx([room["width"] / 2, room["height"], room["depth"] / 2], abs=0.06)
        stage = rig["room_shell"]["risers"][0]
        top = points[np.abs(points[:, 1] - STAGE["height"]) < 0.05]
        assert top[:, 2].mean() == pytest.approx(stage["center_z"], abs=0.06) and stage["center_z"] < 0
        # `applied` is what it always was: the copy is said only on the rig.
        assert "room_mesh_info" not in answer["applied"]

    @pytest.mark.asyncio
    async def test_a_preview_stores_nothing(self, client: AsyncClient, sample_rig_data, sample_fixture_data):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data)
        response = await client.post(f"/api/rigs/{rig_id}/room-scan", files=upload("club.obj", scan_file()))
        assert response.status_code == 200
        assert (await mesh_of(client, rig_id)).status_code == 404

    @pytest.mark.asyncio
    async def test_another_scan_replaces_it(self, client: AsyncClient, sample_rig_data, sample_fixture_data):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data)
        await apply(client, rig_id, "club.obj", scan_file())
        first = (await client.get(f"/api/rigs/{rig_id}")).json()["room_mesh_info"]

        vertices, faces = big_room_mesh()
        await apply(client, rig_id, "hall.obj", write_obj(as_scanned(vertices, 10.0), faces))
        rig = (await client.get(f"/api/rigs/{rig_id}")).json()
        second = rig["room_mesh_info"]
        assert second["stamp"] != first["stamp"] and second["file"] == "hall.obj"
        points = parse_glb((await mesh_of(client, rig_id)).content, "room.glb").vertices
        span = points.max(axis=0) - points.min(axis=0)
        assert sorted(span[[0, 2]]) == pytest.approx(sorted([BIG_ROOM["width"], BIG_ROOM["depth"]]), abs=0.1)

        # A point cloud's copy is points (slice 39): it replaces the mesh, and the mesh does not stay behind.
        cloud_v, cloud_f = room_mesh()
        await apply(client, rig_id, "cloud.ply", write_ply(sample_surface(cloud_v, cloud_f, 40_000)))
        third = (await client.get(f"/api/rigs/{rig_id}")).json()["room_mesh_info"]
        assert third["kind"] == "points" and third["file"] == "cloud.ply" and third["stamp"] != second["stamp"]
        response = await mesh_of(client, rig_id)
        assert response.status_code == 200 and points_primitive(response.content)["mode"] == 0

        # And a mesh again replaces the points.
        await apply(client, rig_id, "club.obj", scan_file())
        fourth = (await client.get(f"/api/rigs/{rig_id}")).json()["room_mesh_info"]
        assert "kind" not in fourth and fourth["stamp"] == first["stamp"]
        assert "mode" not in points_primitive((await mesh_of(client, rig_id)).content)

    @pytest.mark.asyncio
    async def test_removing_the_room_removes_it(self, client: AsyncClient, sample_rig_data, sample_fixture_data):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data)
        await apply(client, rig_id, "club.obj", scan_file(), move_fixtures="false")
        before = await fixtures_by_name(client, rig_id)
        assert (await mesh_of(client, rig_id)).status_code == 200

        removed = await client.delete(f"/api/rigs/{rig_id}/room-shell")
        assert removed.status_code == 200, removed.text
        assert (await mesh_of(client, rig_id)).status_code == 404
        assert (await client.get(f"/api/rigs/{rig_id}")).json()["room_mesh_info"] is None
        assert await fixtures_by_name(client, rig_id) == before

    @pytest.mark.asyncio
    async def test_the_copy_moves_no_fixture(self, client: AsyncClient, sample_rig_data, sample_fixture_data):
        """With move_fixtures off, an apply with a display copy leaves every fixture as it was."""
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data)
        before = await fixtures_by_name(client, rig_id)
        await apply(client, rig_id, "club.obj", scan_file(), move_fixtures="false")
        assert await fixtures_by_name(client, rig_id) == before

    @pytest.mark.asyncio
    async def test_deleting_the_rig_deletes_its_copy(self, client: AsyncClient, db_session, sample_rig_data, sample_fixture_data):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data)
        await apply(client, rig_id, "club.obj", scan_file(), move_fixtures="false")
        count = select(func.count()).select_from(RigRoomMesh).where(RigRoomMesh.rig_id == rig_id)
        assert (await db_session.execute(count)).scalar_one() == 1
        assert (await client.delete(f"/api/rigs/{rig_id}")).status_code in (200, 204)
        assert (await db_session.execute(count)).scalar_one() == 0

    @pytest.mark.asyncio
    async def test_a_copy_whose_stamp_is_not_the_rigs_is_not_served(
        self, client: AsyncClient, db_session, sample_rig_data, sample_fixture_data,
    ):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data)
        await apply(client, rig_id, "club.obj", scan_file(), move_fixtures="false")
        await db_session.execute(update(RigRoomMesh).where(RigRoomMesh.rig_id == rig_id).values(stamp="left-behind"))
        await db_session.commit()
        assert (await mesh_of(client, rig_id)).status_code == 404

    @pytest.mark.asyncio
    async def test_a_point_cloud_is_served_as_points_where_the_shell_is(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        """Slice 39: a PLY of points alone, turned and in cm, served as a mode 0 GLB in the shell's frame."""
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data)
        before = await fixtures_by_name(client, rig_id)
        vertices, faces = room_mesh()
        scanned = as_scanned(sample_surface(vertices, faces, 50_000), 15.0, offset=(1.0, 0.0, -2.0), up="z",
                             units_per_metre=100.0)
        await apply(client, rig_id, "cloud.ply", write_ply(scanned), move_fixtures="false")
        rig = (await client.get(f"/api/rigs/{rig_id}")).json()
        info = rig["room_mesh_info"]
        assert info["kind"] == "points" and info["triangles"] == 0 and 0 < info["points"] <= 300_000
        assert info["source_points"] == 50_000 and info["colours"] is False

        response = await mesh_of(client, rig_id)
        assert response.status_code == 200 and response.headers["content-type"] == "model/gltf-binary"
        primitive = points_primitive(response.content)
        assert primitive["mode"] == 0 and "indices" not in primitive
        points = parse_glb(response.content, "room.glb").vertices
        room = rig["room_shell"]["room"]
        assert points.min(axis=0)[[0, 2]] == pytest.approx([-room["width"] / 2, -room["depth"] / 2], abs=0.2)
        assert points.max(axis=0)[[0, 2]] == pytest.approx([room["width"] / 2, room["depth"] / 2], abs=0.2)
        assert points.min(axis=0)[1] == pytest.approx(0.0, abs=0.05)
        assert await fixtures_by_name(client, rig_id) == before

        # Removing the room clears the points as it clears a mesh.
        assert (await client.delete(f"/api/rigs/{rig_id}/room-shell")).status_code == 200
        assert (await mesh_of(client, rig_id)).status_code == 404
        assert (await client.get(f"/api/rigs/{rig_id}")).json()["room_mesh_info"] is None

    @pytest.mark.asyncio
    async def test_deleting_the_rig_deletes_its_points(self, client: AsyncClient, db_session, sample_rig_data, sample_fixture_data):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data)
        vertices, faces = room_mesh()
        await apply(client, rig_id, "cloud.ply", write_ply(sample_surface(vertices, faces, 30_000)), move_fixtures="false")
        count = select(func.count()).select_from(RigRoomMesh).where(RigRoomMesh.rig_id == rig_id)
        assert (await db_session.execute(count)).scalar_one() == 1
        assert (await client.delete(f"/api/rigs/{rig_id}")).status_code in (200, 204)
        assert (await db_session.execute(count)).scalar_one() == 0

    @pytest.mark.asyncio
    async def test_unknown_rig_is_404(self, client: AsyncClient):
        response = await mesh_of(client, 999_999)
        assert response.status_code == 404 and response.json()["detail"] == "Rig not found"
