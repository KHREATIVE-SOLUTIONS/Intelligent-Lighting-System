"""
Room scan API: a .gltf sent as its own files, not zipped (slice 42)
===================================================================

Blender and some phone scanners export a .gltf with its mesh in a .bin and its
texture in a PNG beside it. POST /api/rigs/{rig_id}/room-scan takes them
together in the repeated `files` field, as an OBJ's files are (slice 41), and
the applied room and its display copy are the .glb's of the same scene.

Every file is built here; nothing is read from or written to disk. Nothing
here opens a socket or drives a fixture. docs/ROOM_SCAN.md.
"""

import numpy as np
import pytest
from httpx import AsyncClient

from tests.integration.test_api_room_scan import build_rig, upload
from tests.integration.test_api_room_scan_multifile import several
from tests.unit.test_room_scan_gltf_multifile import TEXTURE, as_glb, loose


class TestLooseGltfApi:

    @pytest.mark.asyncio
    async def test_gltf_bin_and_png_applied_are_the_glb(self, client: AsyncClient, sample_rig_data, sample_fixture_data):
        from app.services.room_scan.gltf import parse_glb

        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data, lights=[])
        url = f"/api/rigs/{rig_id}/room-scan"
        gltf, data = loose("buffers/hall.bin", "textures/Hall.png")
        sent = several(("hall.gltf", gltf), ("hall.bin", data), ("hall.png", TEXTURE))

        applied = await client.post(url, files=sent, params={"apply": True})
        assert applied.status_code == 200, applied.text
        body = applied.json()
        assert (body["file"], body["format"]) == ("hall.gltf", "gltf")
        assert "Read 'hall.gltf' from the files sent." in body["assumptions"]
        rig = (await client.get(f"/api/rigs/{rig_id}")).json()
        assert rig["room_mesh_info"]["textured"] is True and rig["room_mesh_info"]["texture_px"] == [16, 16]
        loose_room = rig["room_shell"]["room"]
        back = parse_glb((await client.get(f"{url}/mesh")).content, "room.glb")

        glb = await client.post(url, files=upload("hall.glb", as_glb()), params={"apply": True})
        assert glb.status_code == 200, glb.text
        assert (await client.get(f"/api/rigs/{rig_id}")).json()["room_shell"]["room"] == loose_room
        from_glb = parse_glb((await client.get(f"{url}/mesh")).content, "room.glb")
        assert back.texture == from_glb.texture == TEXTURE
        assert np.array_equal(back.vertices, from_glb.vertices) and np.array_equal(back.faces, from_glb.faces)
        assert np.array_equal(back.uvs, from_glb.uvs)

    @pytest.mark.asyncio
    async def test_a_missing_texture_applies_and_says_so(self, client: AsyncClient, sample_rig_data, sample_fixture_data):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data, lights=[])
        gltf, data = loose()
        applied = await client.post(
            f"/api/rigs/{rig_id}/room-scan", files=several(("hall.gltf", gltf), ("hall.bin", data)),
            params={"apply": True},
        )
        assert applied.status_code == 200, applied.text
        said = applied.json()["assumptions"] + applied.json().get("warnings", [])
        assert any("The texture 'hall.png' the glTF names is not among the files sent" in line for line in said)
        rig = (await client.get(f"/api/rigs/{rig_id}")).json()
        assert rig["room_shell"] is not None and rig["room_mesh_info"]["textured"] is False

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bin_uri, words", [
        (None, "It needs 'hall.bin', and that file is not among the files sent"),
        ("../hall.bin", "outside the files sent"),
        ("http://example.com/hall.bin", "not a file among the files sent"),
    ])
    async def test_a_bin_that_cannot_be_read_refuses_and_changes_nothing(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data, bin_uri, words,
    ):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data, lights=[])
        gltf, data = loose(bin_uri or "hall.bin")
        files = [("hall.gltf", gltf), ("hall.png", TEXTURE)] + ([] if bin_uri is None else [("hall.bin", data)])
        refused = await client.post(f"/api/rigs/{rig_id}/room-scan", files=several(*files), params={"apply": True})
        assert refused.status_code == 400, refused.text
        assert words in refused.json()["detail"] and "'hall.gltf'" in refused.json()["detail"]
        assert (await client.get(f"/api/rigs/{rig_id}")).json()["room_shell"] is None
