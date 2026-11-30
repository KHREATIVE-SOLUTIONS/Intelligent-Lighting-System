"""
Room scan API: an OBJ sent as its own files, not zipped (slice 41)
==================================================================

Polycam and Scaniverse also share a textured OBJ as three loose files: the
.obj, its .mtl and the image. POST /api/rigs/{rig_id}/room-scan takes them
together in the repeated `files` field and reads them as the zip of them
(test_api_room_scan_zip.py) would be. The single `file` field is unchanged.

The room is the hall of test_api_room_scan_gltf.py. Everything is built here;
nothing is read from or written to disk. docs/ROOM_SCAN.md.

Nothing here opens a socket or drives a fixture.
"""

import numpy as np
import pytest
from httpx import AsyncClient

from tests.integration.test_api_room_scan import build_rig, upload
from tests.integration.test_api_room_scan_gltf import as_a_phone_has_it, assert_the_hall
from tests.unit.room_scan_meshes import write_obj, write_zip

MTL = b"newmtl hall\nKd 0.8 0.8 0.8\nmap_Kd textures/hall.png\n"


def several(*named):
    """The multipart `files` field, once for each (name, bytes)."""
    return [("files", (name, content, "application/octet-stream")) for name, content in named]


def textured_hall():
    """(the hall as an OBJ with one vt per point naming hall.mtl, its 16 x 16 texture)."""
    from tests.unit.test_room_scan_display_mesh import png
    from tests.unit.test_room_scan_obj_texture import textured_obj

    vertices, faces = as_a_phone_has_it()
    uvs = (vertices[:, [0, 2]] - vertices[:, [0, 2]].min(axis=0)) / np.ptp(vertices[:, [0, 2]], axis=0)
    obj = textured_obj(vertices, faces, uvs, [("hall", np.arange(len(faces)))], mtllib="hall.mtl")
    return obj, png(16, 16)


class TestSeveralFiles:

    @pytest.mark.asyncio
    async def test_obj_mtl_and_png_sent_loose_are_the_zip_textured_room(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        from app.services.room_scan.gltf import parse_glb

        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data, lights=[])
        url = f"/api/rigs/{rig_id}/room-scan"
        obj, texture = textured_hall()
        sent = [("hall.obj", obj), ("hall.mtl", MTL), ("hall.png", texture)]

        preview = await client.post(url, files=several(*sent, ("notes.txt", b"scanned on a phone")))
        assert preview.status_code == 200, preview.text
        preview = preview.json()
        assert (preview["file"], preview["format"]) == ("hall.obj", "obj")
        assert_the_hall(preview)
        said = preview["assumptions"]
        assert "Read 'hall.obj' from the files sent." in said
        assert any("'notes.txt' was sent with the scan and left alone" in line for line in said)
        assert preview["applied"] is None
        assert (await client.get(f"/api/rigs/{rig_id}")).json()["room_shell"] is None

        # The zip of the same files reads to the same room.
        zipped = await client.post(url, files=upload("hall.zip", write_zip(sent)))
        assert zipped.status_code == 200, zipped.text
        assert zipped.json()["room_shell"]["room"] == preview["room_shell"]["room"]

        applied = await client.post(url, files=several(*sent), params={"apply": True})
        assert applied.status_code == 200, applied.text
        assert applied.json()["applied"]["room_shell_stored"] is True
        rig = (await client.get(f"/api/rigs/{rig_id}")).json()
        assert (rig["room_shell"]["scan"]["file"], rig["room_shell"]["scan"]["format"]) == ("hall.obj", "obj")
        assert rig["room_mesh_info"]["textured"] is True and rig["room_mesh_info"]["texture_px"] == [16, 16]

        served = await client.get(f"/api/rigs/{rig_id}/room-scan/mesh")
        assert served.status_code == 200
        back = parse_glb(served.content, "room.glb")
        assert back.texture == texture and back.uvs is not None

        # The display copy is the zip's, point for point and UV for UV (slice 40 flips v to 1 - vt).
        assert (await client.post(url, files=upload("hall.zip", write_zip(sent)), params={"apply": True})).status_code == 200
        from_zip = parse_glb((await client.get(f"/api/rigs/{rig_id}/room-scan/mesh")).content, "room.glb")
        assert from_zip.texture == back.texture
        assert np.array_equal(from_zip.vertices, back.vertices) and np.array_equal(from_zip.faces, back.faces)
        assert np.array_equal(from_zip.uvs, back.uvs)

    @pytest.mark.asyncio
    async def test_a_missing_mtl_or_image_falls_back_and_says_so(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data, lights=[])
        url = f"/api/rigs/{rig_id}/room-scan"
        obj, texture = textured_hall()

        no_mtl = await client.post(url, files=several(("hall.obj", obj), ("hall.png", texture)), params={"apply": True})
        assert no_mtl.status_code == 200, no_mtl.text
        assert "The OBJ names 'hall.mtl', which is not among the files sent; the room is drawn without its colours." \
            in no_mtl.json()["assumptions"]
        assert_the_hall(no_mtl.json())
        assert (await client.get(f"/api/rigs/{rig_id}")).json()["room_mesh_info"]["textured"] is False

        no_image = await client.post(url, files=several(("hall.obj", obj), ("hall.mtl", MTL)), params={"apply": True})
        assert no_image.status_code == 200, no_image.text
        assert "The texture 'textures/hall.png' the .mtl names is not among the files sent; " \
               "the room is drawn without it." in no_image.json()["assumptions"]
        info = (await client.get(f"/api/rigs/{rig_id}")).json()["room_mesh_info"]
        assert info["textured"] is False and info["colours"] is False

    @pytest.mark.asyncio
    async def test_one_file_in_either_field_reads_as_it_always_did(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data, lights=[])
        url = f"/api/rigs/{rig_id}/room-scan"
        vertices, faces = as_a_phone_has_it()
        obj = write_obj(vertices, faces)

        alone = await client.post(url, files=upload("hall.obj", obj))
        in_files = await client.post(url, files=several(("hall.obj", obj)))
        assert alone.status_code == 200 and in_files.status_code == 200
        alone, in_files = alone.json(), in_files.json()
        assert alone["file"] == in_files["file"] == "hall.obj"
        assert alone["room_shell"] == in_files["room_shell"]
        assert alone["assumptions"] == in_files["assumptions"]
        # A bare OBJ says nothing about files sent or a zip.
        assert not any("files sent" in line or "zip" in line for line in alone["assumptions"])

    @pytest.mark.asyncio
    async def test_file_and_files_together_are_one_scan(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data, lights=[])
        obj, texture = textured_hall()
        response = await client.post(
            f"/api/rigs/{rig_id}/room-scan",
            files=[("file", ("hall.obj", obj, "text/plain"))] + several(("hall.mtl", MTL), ("hall.png", texture)),
            params={"apply": True},
        )
        assert response.status_code == 200, response.text
        assert (await client.get(f"/api/rigs/{rig_id}")).json()["room_mesh_info"]["textured"] is True


class TestSeveralFilesRefused:

    @pytest.mark.asyncio
    async def test_files_held_to_the_upload_limit_together(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data, monkeypatch,
    ):
        from app.api.endpoints import room_scan

        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data, lights=[])
        obj, texture = textured_hall()
        sent = [("hall.obj", obj), ("hall.mtl", MTL), ("hall.png", texture)]
        # Each file is under the limit; together they are one byte over it.
        monkeypatch.setattr(room_scan, "MAX_UPLOAD_BYTES", sum(len(data) for _, data in sent) - 1)

        response = await client.post(f"/api/rigs/{rig_id}/room-scan", files=several(*sent), params={"apply": True})

        assert response.status_code == 413
        assert "larger than" in response.json()["detail"] and "together" in response.json()["detail"]
        assert (await client.get(f"/api/rigs/{rig_id}")).json()["room_shell"] is None

    @pytest.mark.asyncio
    async def test_nothing_that_is_a_scan_is_a_400_and_nothing_sent_a_422(
        self, client: AsyncClient, sample_rig_data, sample_fixture_data,
    ):
        rig_id = await build_rig(client, sample_rig_data, sample_fixture_data, lights=[])
        url = f"/api/rigs/{rig_id}/room-scan"
        _, texture = textured_hall()

        refused = await client.post(url, files=several(("hall.mtl", MTL), ("hall.png", texture)))
        assert refused.status_code == 400
        assert "None of the files sent is a scan this can read" in refused.json()["detail"]

        nothing = await client.post(url, data={"note": "no file"})
        assert nothing.status_code == 422
        assert "Send a scan file" in nothing.json()["detail"]
        assert (await client.get(f"/api/rigs/{rig_id}")).json()["room_shell"] is None
