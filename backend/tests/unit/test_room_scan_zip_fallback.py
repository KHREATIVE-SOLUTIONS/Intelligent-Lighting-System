"""A zip whose model names a file in a folder it is not in: found by its name anywhere in the zip (slice 43).

Some apps write a .gltf that says `textures/hall.png`, or an .mtl that says
`map_Kd textures/wall.jpg`, and then zip every file flat at the top. A uri is
looked for first from the model's own folder, exactly as before; only where
nothing is there is its file name looked for anywhere in the zip. One file of
that name is the file. Two or more are not guessed between: the file is taken
as missing and the note says it was ambiguous. A web address, an absolute path
or any `..` is never looked for anywhere. Every zip is built here; nothing is
read from or written to disk, and nothing is ever fetched.
"""

import json

import numpy as np
import pytest

from app.services.room_scan import RoomScanError, read_scan_file
from app.services.room_scan.display_mesh import build_display_mesh
from app.services.room_scan.extract import extract_room
from tests.unit.room_scan_meshes import write_zip
from tests.unit.test_room_scan_gltf_multifile import TEXTURE, as_glb, assert_same_mesh, loose, scene
from tests.unit.test_room_scan_obj_texture import FLOOR, WALL, room_uvs, scanned_room, textured_obj

JPEG = b"\xff\xd8\xff\xe0" + bytes(32)


def obj_and_mtl(map_kd="textures/wall.jpg"):
    """(an OBJ of the room with one material, its .mtl naming `map_kd`)."""
    vertices, faces, scanned = scanned_room()
    obj = textured_obj(scanned, faces, room_uvs(vertices), [("wall", np.arange(len(faces)))])
    return obj, f"newmtl wall\nKd 1 1 1\nmap_Kd {map_kd}\n".encode()


def ambiguous_notes(mesh):
    return [note for note in mesh.notes if "ambiguous" in note]


# ---------------------------------------------------------------------------
# A file in another folder than the uri says, found by its name
# ---------------------------------------------------------------------------

class TestFoundByName:

    def test_a_flat_zips_gltf_texture_in_a_folder_is_found_at_the_top(self):
        gltf, data = loose("hall.bin", "textures/hall.png")
        mesh = read_scan_file("hall.zip", write_zip([("hall.gltf", gltf), ("hall.bin", data), ("hall.png", TEXTURE)]))
        assert mesh.texture == TEXTURE and mesh.texture_mime == "image/png"
        assert_same_mesh(mesh, read_scan_file("hall.glb", as_glb()))
        assert not any("texture" in note for note in mesh.notes)
        assert build_display_mesh(mesh, extract_room(mesh).frame).info["textured"] is True

    def test_a_flat_zips_gltf_bin_in_a_folder_is_found_at_the_top(self):
        gltf, data = loose("buffers/Hall%20Scan.bin", "Textures/HALL.png")
        mesh = read_scan_file("hall.zip", write_zip([
            ("export/hall.gltf", gltf), ("hall scan.bin", data), ("images/hall.png", TEXTURE),
        ]))
        assert_same_mesh(mesh, read_scan_file("hall.glb", as_glb()))
        assert mesh.notes[0] == "Read 'export/hall.gltf' from the zip."

    def test_a_flat_zips_obj_texture_in_a_folder_is_found_at_the_top(self):
        obj, mtl = obj_and_mtl("textures/wall.jpg")
        mesh = read_scan_file("polycam.zip", write_zip([("model.obj", obj), ("model.mtl", mtl), ("wall.jpg", JPEG)]))
        assert mesh.texture == JPEG and mesh.texture_mime == "image/jpeg"
        assert mesh.notes == ["Read 'model.obj' from the zip."]

    def test_an_obj_texture_in_another_folder_is_found(self):
        # The .mtl is in export/, the image in maps/: neither place the .mtl points finds it.
        obj, mtl = obj_and_mtl("textures/wall.jpg")
        mesh = read_scan_file("polycam.zip", write_zip([
            ("export/model.obj", obj), ("export/model.mtl", mtl), ("maps/Wall.JPG", JPEG),
        ]))
        assert mesh.texture == JPEG
        assert mesh.notes == ["Read 'export/model.obj' from the zip."]

    def test_an_obj_mtl_in_another_folder_is_found(self):
        obj, mtl = obj_and_mtl("wall.png")
        mesh = read_scan_file("polycam.zip", write_zip([
            ("export/model.obj", obj), ("materials/model.mtl", mtl), ("materials/wall.png", WALL),
        ]))
        assert mesh.texture == WALL

    def test_the_folder_the_uri_points_at_still_comes_first(self):
        gltf, data = loose("hall.bin", "hall.png")
        mesh = read_scan_file("hall.zip", write_zip([
            ("scan/hall.gltf", gltf), ("scan/hall.bin", data), ("other/hall.png", FLOOR), ("scan/hall.png", TEXTURE),
        ]))
        assert mesh.texture == TEXTURE and not ambiguous_notes(mesh)

    def test_an_image_beside_the_mtl_is_never_passed_over(self):
        # map_Kd textures/wall.png: not there, but wall.png is beside the .mtl. Another wall.png elsewhere
        # must not make that ambiguous: what was found before is found as before.
        obj, mtl = obj_and_mtl("textures/wall.png")
        mesh = read_scan_file("polycam.zip", write_zip([
            ("export/model.obj", obj), ("export/model.mtl", mtl),
            ("export/wall.png", WALL), ("other/wall.png", FLOOR),
        ]))
        assert mesh.texture == WALL
        assert mesh.notes == ["Read 'export/model.obj' from the zip."]


# ---------------------------------------------------------------------------
# Two files of the name: not guessed between
# ---------------------------------------------------------------------------

class TestAmbiguous:

    def test_two_gltf_textures_of_the_name_are_noted_and_the_room_is_untextured(self):
        gltf, data = loose("hall.bin", "textures/hall.png")
        mesh = read_scan_file("hall.zip", write_zip([
            ("hall.gltf", gltf), ("hall.bin", data), ("a/hall.png", TEXTURE), ("b/hall.png", FLOOR),
        ]))
        assert mesh.texture is None and mesh.uvs is None
        said = ambiguous_notes(mesh)
        assert said == [
            "The texture 'textures/hall.png' the glTF names is ambiguous: 2 files in the zip are named "
            "'hall.png' ('a/hall.png' and 'b/hall.png'), none of them where it points, so which is meant "
            "is ambiguous and none was used; the room is drawn without it."
        ]
        assert not any("is not in the zip" in note for note in mesh.notes)
        assert np.array_equal(mesh.vertices, read_scan_file("hall.glb", as_glb()).vertices)
        assert build_display_mesh(mesh, extract_room(mesh).frame).info["textured"] is False

    def test_two_obj_textures_of_the_name_are_noted_and_the_room_is_untextured(self):
        obj, mtl = obj_and_mtl("textures/wall.jpg")
        mesh = read_scan_file("polycam.zip", write_zip([
            ("model.obj", obj), ("model.mtl", mtl), ("left/wall.jpg", JPEG), ("right/WALL.jpg", JPEG),
        ]))
        assert mesh.texture is None and mesh.uvs is None and mesh.colors is None
        said = ambiguous_notes(mesh)
        assert len(said) == 1
        assert said[0].startswith("The texture 'textures/wall.jpg' the .mtl names is ambiguous: 2 files in the zip")
        assert "'left/wall.jpg' and 'right/WALL.jpg'" in said[0] and "drawn without it" in said[0]

    def test_two_mtl_files_of_the_name_are_noted(self):
        obj, mtl = obj_and_mtl("wall.png")
        mesh = read_scan_file("polycam.zip", write_zip([
            ("scan/model.obj", obj), ("a/model.mtl", mtl), ("b/model.mtl", mtl), ("wall.png", WALL),
        ]))
        assert mesh.texture is None
        said = ambiguous_notes(mesh)
        assert len(said) == 1 and "The OBJ names 'model.mtl'" in said[0] and "'a/model.mtl' and 'b/model.mtl'" in said[0]

    def test_two_bins_of_the_name_refuse_the_gltf_and_say_why(self):
        gltf, data = loose("buffers/hall.bin", "hall.png")
        with pytest.raises(RoomScanError) as raised:
            read_scan_file("hall.zip", write_zip([
                ("hall.gltf", gltf), ("one/hall.bin", data), ("two/hall.bin", data), ("hall.png", TEXTURE),
            ]))
        said = str(raised.value)
        assert "'hall.gltf' in the zip could not be read" in said
        assert "It needs 'buffers/hall.bin', and 2 files in the zip are named 'hall.bin'" in said
        assert "'one/hall.bin' and 'two/hall.bin'" in said and "ambiguous" in said

    def test_one_file_named_twice_in_the_zip_is_one_file(self):
        # A zip may list the same path twice; that is one file, not two to choose between.
        gltf, data = loose("hall.bin", "textures/hall.png")
        mesh = read_scan_file("hall.zip", write_zip([
            ("hall.gltf", gltf), ("hall.bin", data), ("hall.png", TEXTURE), ("hall.png", TEXTURE),
        ]))
        assert mesh.texture == TEXTURE


# ---------------------------------------------------------------------------
# Never anywhere: web addresses, absolute paths, `..`
# ---------------------------------------------------------------------------

class TestNeverLookedForAnywhere:

    @pytest.mark.parametrize("uri", [
        "../hall.png", "textures/../../hall.png", "%2E%2E/hall.png", "..\\hall.png",
        "/textures/hall.png", "C:\\scans\\hall.png", "\\\\server\\share\\hall.png",
        "http://example.invalid/hall.png", "file:///hall.png",
    ])
    def test_an_unsafe_texture_uri_is_not_found_by_its_name(self, uri):
        gltf, data = loose("hall.bin", uri)
        mesh = read_scan_file("hall.zip", write_zip([("hall.gltf", gltf), ("hall.bin", data), ("hall.png", TEXTURE)]))
        assert mesh.texture is None
        assert not ambiguous_notes(mesh)
        assert any("drawn without it" in note for note in mesh.notes)

    @pytest.mark.parametrize("uri, words", [
        ("../hall.bin", "outside the zip"),
        ("buffers/../../hall.bin", "outside the zip"),
        ("%2E%2E/hall.bin", "outside the zip"),
        ("/hall.bin", "not a file in the zip"),
        ("C:\\scans\\hall.bin", "not a file in the zip"),
        ("https://example.invalid/hall.bin", "not a file in the zip"),
    ])
    def test_an_unsafe_bin_uri_is_still_refused(self, uri, words):
        # The .gltf at the top, so each points outside the zip; one hall.bin elsewhere, which a plain name would find.
        gltf, data = loose(uri, "hall.png")
        with pytest.raises(RoomScanError) as raised:
            read_scan_file("hall.zip", write_zip([("hall.gltf", gltf), ("buffers/hall.bin", data)]))
        assert words in str(raised.value)
        assert "ambiguous" not in str(raised.value)

    def test_a_dot_dot_that_stays_inside_the_zip_reads_as_before(self):
        gltf, data = loose("../hall.bin", "hall.png")
        mesh = read_scan_file("hall.zip", write_zip([("scan/hall.gltf", gltf), ("hall.bin", data)]))
        assert np.array_equal(mesh.vertices, read_scan_file("hall.glb", as_glb()).vertices)

    def test_an_unsafe_mtl_texture_is_not_found_by_its_name(self):
        obj, mtl = obj_and_mtl("../wall.jpg")
        mesh = read_scan_file("polycam.zip", write_zip([
            ("export/model.obj", obj), ("export/model.mtl", mtl), ("elsewhere/wall.jpg", JPEG),
        ]))
        assert mesh.texture is None and not ambiguous_notes(mesh)

    def test_a_data_uri_is_untouched(self):
        import base64

        doc, data = scene()
        doc["buffers"][0]["uri"] = "hall.bin"
        doc["images"] = [{"uri": "data:image/png;base64," + base64.b64encode(TEXTURE).decode()}]
        mesh = read_scan_file("hall.zip", write_zip([
            ("hall.gltf", json.dumps(doc).encode()), ("x/hall.bin", data), ("a/png", FLOOR), ("b/png", FLOOR),
        ]))
        assert mesh.texture == TEXTURE
