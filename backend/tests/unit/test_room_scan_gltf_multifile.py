"""A .gltf sent as its own files: the .gltf, its .bin and its texture, not zipped (bundle.py, slice 42).

Blender and some phone scanners export a .gltf that keeps its mesh in a .bin
and its texture in a PNG or JPEG beside it, each named by a relative `uri`.
Sent together in the `files` field they read as the .glb of the same scene
would: the same points, triangles, UVs and image. Every file is built here;
nothing is read from or written to disk, and nothing is ever fetched.
"""

import base64
import json

import numpy as np
import pytest

from app.services.room_scan import RoomScanError, read_scan_file, read_scan_files
from app.services.room_scan.display_mesh import build_display_mesh
from app.services.room_scan.extract import extract_room
from app.services.room_scan.gltf import parse_glb
from tests.unit.room_scan_meshes import ROOM, as_scanned, gltf_scene, room_mesh, write_glb, write_gltf, write_zip
from tests.unit.test_room_scan_display_mesh import png, with_looks

TEXTURE = png(16, 16, (30, 120, 220))


def scene():
    """(the glTF JSON with UVs and a material, its buffer): the room turned and moved, as a phone has it."""
    vertices, faces = room_mesh()
    vertices = as_scanned(vertices, 25.0, offset=(1.5, 0.2, -3.0))
    uvs = (vertices[:, [0, 2]] - vertices[:, [0, 2]].min(axis=0)) / np.ptp(vertices[:, [0, 2]], axis=0)
    doc, data = gltf_scene([(vertices, faces, {})])
    doc, data = with_looks(doc, data, uvs=uvs)
    doc["textures"] = [{"source": 0}]
    doc["materials"] = [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}]
    doc["meshes"][0]["primitives"][0]["material"] = 0
    return doc, data


def as_glb(texture=TEXTURE):
    """The scene as one .glb, its image in the BIN chunk."""
    doc, data = scene()
    data = bytearray(data)
    while len(data) % 4:
        data.append(0)
    doc["bufferViews"].append({"buffer": 0, "byteOffset": len(data), "byteLength": len(texture)})
    data.extend(texture)
    doc["buffers"][0]["byteLength"] = len(data)
    doc["images"] = [{"bufferView": len(doc["bufferViews"]) - 1, "mimeType": "image/png"}]
    return write_glb(doc, bytes(data))


def loose(bin_uri="hall.bin", image_uri="hall.png"):
    """(the .gltf, the .bin) of the same scene, each buffer and image named by a relative uri."""
    doc, data = scene()
    doc["buffers"][0]["uri"] = bin_uri
    doc["images"] = [{"uri": image_uri}]
    return json.dumps(doc, indent=1).encode(), data


def assert_same_mesh(a, b):
    assert np.array_equal(a.vertices, b.vertices) and np.array_equal(a.faces, b.faces)
    assert np.array_equal(a.uvs, b.uvs)
    assert a.texture == b.texture and a.texture_mime == b.texture_mime


class TestLooseGltf:

    def test_gltf_bin_and_png_sent_loose_are_the_glb(self):
        gltf, data = loose()
        mesh = read_scan_files([("hall.gltf", gltf), ("hall.bin", data), ("hall.png", TEXTURE)])
        glb = read_scan_file("hall.glb", as_glb())
        assert mesh.format == "gltf" and mesh.source_file == "hall.gltf"
        assert_same_mesh(mesh, glb)
        assert mesh.texture == TEXTURE and mesh.texture_mime == "image/png"
        assert "Read 'hall.gltf' from the files sent." in mesh.notes
        assert not any("texture" in note for note in mesh.notes)

        # The room and the display copy (same transform, decimation and image) are the GLB's.
        room, glb_room = extract_room(mesh), extract_room(glb)
        assert room.shell["room"] == glb_room.shell["room"] and room.frame == glb_room.frame
        assert room.shell["room"]["width"] == pytest.approx(ROOM["width"], abs=0.15)
        shown, glb_shown = build_display_mesh(mesh, room.frame), build_display_mesh(glb, glb_room.frame)
        back, glb_back = parse_glb(shown.glb, "room.glb"), parse_glb(glb_shown.glb, "room.glb")
        assert_same_mesh(back, glb_back)
        assert back.texture == TEXTURE and shown.info["textured"] is True

    @pytest.mark.parametrize("bin_uri, image_uri, names", [
        ("buffers/hall.bin", "textures/hall.png", ("hall.bin", "hall.png")),          # folders are let off
        ("Hall%20Scan.bin", "Hall%20Skin.PNG", ("hall scan.bin", "hall skin.png")),    # %20 and capitals
        ("exports\\hall.bin", "./hall.png", ("hall.bin", "hall.png")),                  # Windows slashes, ./
    ])
    def test_a_uri_is_matched_by_its_name_alone(self, bin_uri, image_uri, names):
        gltf, data = loose(bin_uri, image_uri)
        mesh = read_scan_files([("scan.gltf", gltf), (names[0], data), (names[1], TEXTURE)])
        assert_same_mesh(mesh, read_scan_file("hall.glb", as_glb()))

    def test_data_uris_still_read_when_sent_with_other_files(self):
        doc, data = scene()
        doc["images"] = [{"uri": "data:image/png;base64," + base64.b64encode(TEXTURE).decode()}]
        mesh = read_scan_files([("hall.gltf", write_gltf(doc, data)), ("notes.png", png(2, 2))])
        assert_same_mesh(mesh, read_scan_file("hall.glb", as_glb()))

    def test_the_zip_of_the_same_files_reads_the_same(self):
        gltf, data = loose()
        sent = [("hall.gltf", gltf), ("hall.bin", data), ("hall.png", TEXTURE)]
        assert_same_mesh(read_scan_file("hall.zip", write_zip(sent)), read_scan_files(sent))
        # A zip without the image says so too, where the texture used to drop silently.
        zipped = read_scan_file("hall.zip", write_zip(sent[:2]))
        assert zipped.texture is None
        assert "The texture 'hall.png' the glTF names is not in the zip; the room is drawn without it." in zipped.notes

    def test_a_missing_bin_refuses_the_model_and_names_the_file(self):
        gltf, _ = loose()
        with pytest.raises(RoomScanError) as raised:
            read_scan_files([("hall.gltf", gltf), ("hall.png", TEXTURE)])
        said = str(raised.value)
        assert "'hall.gltf' among the files sent could not be read" in said
        assert "It needs 'hall.bin', and that file is not among the files sent" in said
        assert "Send the .gltf together with its .bin" in said

    def test_a_missing_texture_falls_back_and_names_it(self):
        gltf, data = loose()
        mesh = read_scan_files([("hall.gltf", gltf), ("hall.bin", data)])
        assert mesh.texture is None and mesh.uvs is None
        assert np.array_equal(mesh.vertices, read_scan_file("hall.glb", as_glb()).vertices)
        assert "The texture 'hall.png' the glTF names is not among the files sent; " \
               "the room is drawn without it." in mesh.notes
        display = build_display_mesh(mesh, extract_room(mesh).frame)
        assert display.info["textured"] is False

    def test_a_missing_texture_keeps_the_vertex_colours(self):
        doc, data = scene()
        # COLOR_0 for every point, then the image as a loose file that was not sent.
        count = doc["accessors"][doc["meshes"][0]["primitives"][0]["attributes"]["POSITION"]]["count"]
        colours = np.tile(np.array([[0.2, 0.5, 0.9]], dtype=np.float32), (count, 1))
        doc, data = with_looks(doc, data, colours=colours)
        doc["buffers"][0]["uri"] = "hall.bin"
        doc["images"] = [{"uri": "hall.png"}]
        mesh = read_scan_files([("hall.gltf", json.dumps(doc).encode()), ("hall.bin", data)])
        assert mesh.texture is None
        assert mesh.colors is not None and np.allclose(mesh.colors, colours)
        assert any("'hall.png'" in note and "drawn without it" in note for note in mesh.notes)

    def test_a_texture_that_is_not_an_image_falls_back_and_names_it(self):
        gltf, data = loose()
        mesh = read_scan_files([("hall.gltf", gltf), ("hall.bin", data), ("hall.png", b"not an image")])
        assert mesh.texture is None
        assert "The texture 'hall.png' is not a PNG or JPEG image; the room is drawn without it." in mesh.notes


class TestNeverOutside:

    @pytest.mark.parametrize("uri", [
        "../hall.bin", "scans/../hall.bin", "..%2Fhall.bin", "%2E%2E/hall.bin", "..\\hall.bin",
        "/etc/hall.bin", "C:/scans/hall.bin", "C:\\scans\\hall.bin", "\\\\server\\share\\hall.bin",
        "http://example.com/hall.bin", "https://example.com/hall.bin", "file:///hall.bin",
    ])
    def test_a_buffer_outside_the_files_sent_is_refused_and_never_looked_for(self, uri, monkeypatch):
        from app.services.room_scan import bundle

        gltf, data = loose(bin_uri=uri)
        looked: list = []
        find = bundle._Files.find
        monkeypatch.setattr(bundle._Files, "find", lambda self, path: looked.append(path) or find(self, path))
        with pytest.raises(RoomScanError) as raised:
            read_scan_files([("hall.gltf", gltf), ("hall.bin", data), ("hall.png", TEXTURE)])
        said = str(raised.value)
        assert "'hall.gltf' among the files sent could not be read" in said
        assert "not a file among the files sent" in said or "outside the files sent" in said
        assert "hall.bin" not in looked       # the .bin sent beside it was never matched to that uri

    @pytest.mark.parametrize("uri", [
        "../hall.png", "%2E%2E/hall.png", "/hall.png", "C:/hall.png",
        "http://example.com/hall.png", "https://example.com/hall.png",
    ])
    def test_a_texture_outside_the_files_sent_is_never_read_and_the_apply_goes_on(self, uri, monkeypatch):
        from app.services.room_scan import bundle

        gltf, data = loose(image_uri=uri)
        looked: list = []
        find = bundle._Files.find
        monkeypatch.setattr(bundle._Files, "find", lambda self, path: looked.append(path) or find(self, path))
        mesh = read_scan_files([("hall.gltf", gltf), ("hall.bin", data), ("hall.png", TEXTURE)])
        assert mesh.texture is None and len(mesh.faces)
        assert "hall.png" not in looked
        assert any("is not a file of the scan" in note and "never read" in note for note in mesh.notes)

    def test_no_socket_is_opened(self, monkeypatch):
        import socket

        def refuse(*_, **__):
            raise AssertionError("a socket was opened")

        monkeypatch.setattr(socket, "socket", refuse)
        monkeypatch.setattr(socket, "create_connection", refuse)
        gltf, data = loose(image_uri="http://example.com/hall.png")
        mesh = read_scan_files([("hall.gltf", gltf), ("hall.bin", data)])
        assert mesh.texture is None


class TestKeptEndings:

    def test_a_bin_is_kept_and_named_in_the_list_of_what_is_read(self):
        from app.services.room_scan.bundle import LOOSE_ENDINGS, LOOSE_SHOWN

        assert {"gltf", "bin"} <= LOOSE_ENDINGS
        assert ".bin" in LOOSE_SHOWN and ".gltf" in LOOSE_SHOWN

    def test_a_bin_sent_with_an_obj_is_not_left_alone_and_does_not_disturb_it(self):
        from tests.unit.room_scan_meshes import write_obj

        vertices, faces = room_mesh()
        mesh = read_scan_files([("room.obj", write_obj(vertices, faces)), ("extra.bin", b"\x00" * 8)])
        assert mesh.format == "obj"
        assert not any("left alone" in note for note in mesh.notes)

    def test_a_gltf_sent_alone_still_says_to_send_its_bin(self):
        gltf, _ = loose()
        with pytest.raises(RoomScanError) as raised:
            read_scan_file("hall.gltf", gltf)
        assert "'hall.bin'" in str(raised.value) and "only one file was sent" in str(raised.value)
        assert "Choose the .gltf, its .bin and its images together" in str(raised.value)

    def test_a_glb_sent_on_its_own_reads_as_before(self):
        glb = as_glb()
        one = read_scan_files([("hall.glb", glb)])
        assert_same_mesh(one, read_scan_file("hall.glb", glb))
        assert one.notes == read_scan_file("hall.glb", glb).notes
