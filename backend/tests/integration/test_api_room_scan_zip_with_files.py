"""
Room scan API: a zip chosen with loose files, and a flat zip's uris found by name (slice 43)
===========================================================================================

POST /api/rigs/{rig_id}/room-scan with a zip and loose files in the repeated
`files` field unpacks the zip into the same bundle: the room applied and its
display copy are those of one zip holding them all. A flat zip whose .gltf
says `textures/hall.png` with hall.png at the top is drawn textured.

Every file is built here; nothing is read from or written to disk. Nothing
here opens a socket or drives a fixture. docs/ROOM_SCAN.md.
"""

import numpy as np
import pytest
from httpx import AsyncClient

from tests.integration.test_api_room_scan import build_rig, upload
from tests.integration.test_api_room_scan_multifile import several
from tests.unit.room_scan_meshes import write_zip
from tests.unit.test_room_scan_gltf_multifile import TEXTURE, loose
from tests.unit.test_room_scan_obj_texture import FLOOR


async def applied_copy(client: AsyncClient, rig_id: int, **send):
    """Apply what is sent; (the answer, the room stored, the display copy read back)."""
    from app.services.room_scan.gltf import parse_glb

    url = f"/api/rigs/{rig_id}/room-scan"
    answer = await client.post(url, params={"apply": True}, **send)
    assert answer.status_code == 200, answer.text
    rig = (await client.get(f"/api/rigs/{rig_id}")).json()
    return answer.json(), rig, parse_glb((await client.get(f"{url}/mesh")).content, "room.glb")


class TestZipWithFilesApi:

    @pytest.mark.asyncio
    async def test_a_zip_and_loose_files_apply_as_the_one_zip(self, client: AsyncClient, sample_rig_data, sample_fixture_data):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data, lights=[])
        gltf, data = loose("buffers/hall.bin", "textures/hall.png")

        body, rig, back = await applied_copy(client, rig_id, files=several(
            ("hall.zip", write_zip([("hall.gltf", gltf), ("hall.bin", data)])), ("hall.png", TEXTURE),
        ))
        assert (body["file"], body["format"]) == ("hall.gltf", "gltf")
        assert "'hall.zip' was unpacked and read together with the other files sent." in body["assumptions"]
        assert rig["room_mesh_info"]["textured"] is True
        mixed_room = rig["room_shell"]["room"]

        _, single_rig, single_back = await applied_copy(client, rig_id, files=upload(
            "hall.zip", write_zip([("hall.gltf", gltf), ("hall.bin", data), ("hall.png", TEXTURE)]),
        ))
        assert single_rig["room_shell"]["room"] == mixed_room
        assert single_rig["room_mesh_info"]["textured"] is True
        assert back.texture == single_back.texture == TEXTURE
        assert np.array_equal(back.vertices, single_back.vertices) and np.array_equal(back.faces, single_back.faces)
        assert np.array_equal(back.uvs, single_back.uvs)

    @pytest.mark.asyncio
    async def test_a_flat_zip_is_textured_and_an_ambiguous_one_says_so(self, client: AsyncClient, sample_rig_data, sample_fixture_data):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data, lights=[])
        gltf, data = loose("hall.bin", "textures/hall.png")

        _, rig, back = await applied_copy(client, rig_id, files=upload(
            "hall.zip", write_zip([("hall.gltf", gltf), ("hall.bin", data), ("hall.png", TEXTURE)]),
        ))
        assert rig["room_mesh_info"]["textured"] is True and back.texture == TEXTURE

        body, rig, _ = await applied_copy(client, rig_id, files=upload(
            "hall.zip", write_zip([("hall.gltf", gltf), ("hall.bin", data), ("a/hall.png", TEXTURE), ("b/hall.png", FLOOR)]),
        ))
        said = body["assumptions"] + body.get("warnings", [])
        assert any("'hall.png'" in line and "ambiguous" in line and "'a/hall.png' and 'b/hall.png'" in line for line in said)
        assert rig["room_mesh_info"]["textured"] is False

    @pytest.mark.asyncio
    async def test_a_zip_with_a_name_that_climbs_out_refuses_and_changes_nothing(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data, lights=[])
        gltf, data = loose()
        refused = await client.post(f"/api/rigs/{rig_id}/room-scan", params={"apply": True}, files=several(
            ("hall.zip", write_zip([("../hall.gltf", gltf), ("hall.bin", data)])), ("hall.png", TEXTURE),
        ))
        assert refused.status_code == 400, refused.text
        assert "points outside the zip" in refused.json()["detail"]
        assert (await client.get(f"/api/rigs/{rig_id}")).json()["room_shell"] is None
