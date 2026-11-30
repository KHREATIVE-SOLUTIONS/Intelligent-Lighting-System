"""A zip chosen together with loose files: unpacked into the same bundle (bundle._Mixed, slice 43).

Before slice 43 a zip among several files was left alone. Now its files join
the loose ones, keeping their folders, and the whole is read as one zip of
them all would be: the same model, the same textures, the same display copy.
The limits count what the zip unpacks to. A zip inside the zip is not read.
Every file is built here; nothing is read from or written to disk.
"""

import numpy as np
import pytest

from app.services.room_scan import RoomScanError, read_scan_file, read_scan_files
from app.services.room_scan.bundle import parse_files
from app.services.room_scan.display_mesh import build_display_mesh
from app.services.room_scan.extract import extract_room
from app.services.room_scan.gltf import parse_glb
from tests.unit.room_scan_meshes import write_zip
from tests.unit.test_room_scan_gltf_multifile import TEXTURE, as_glb, assert_same_mesh, loose
from tests.unit.test_room_scan_obj_texture import FLOOR, WALL, room_uvs, scanned_room, textured_obj


def obj_files():
    vertices, faces, scanned = scanned_room()
    obj = textured_obj(scanned, faces, room_uvs(vertices), [("wall", np.arange(len(faces)))])
    return obj, b"newmtl wall\nKd 1 1 1\nmap_Kd textures/wall.png\n"


def shown(mesh):
    """The display copy, read back: what the 3D view draws."""
    display = build_display_mesh(mesh, extract_room(mesh).frame)
    return display, parse_glb(display.glb, "room.glb")


class TestTheSameAsOneZip:

    def test_an_obj_zip_with_its_image_loose_is_the_one_zips_display_copy(self):
        obj, mtl = obj_files()
        mixed = read_scan_files([
            ("scan.zip", write_zip([("export/model.obj", obj), ("export/model.mtl", mtl)])), ("wall.png", WALL),
        ])
        single = read_scan_file("scan.zip", write_zip([
            ("export/model.obj", obj), ("export/model.mtl", mtl), ("wall.png", WALL),
        ]))
        assert mixed.texture == single.texture == WALL
        assert_same_mesh(mixed, single)
        assert extract_room(mixed).shell["room"] == extract_room(single).shell["room"]
        (mixed_display, mixed_back), (single_display, single_back) = shown(mixed), shown(single)
        assert mixed_display.info["textured"] is single_display.info["textured"] is True
        assert_same_mesh(mixed_back, single_back)
        assert mixed.notes[:2] == [
            "Read 'export/model.obj' from the files sent.",
            "'scan.zip' was unpacked and read together with the other files sent.",
        ]

    def test_a_gltf_zip_with_its_texture_loose_is_the_glb(self):
        gltf, data = loose("hall.bin", "textures/hall.png")
        mixed = read_scan_files([("hall.png", TEXTURE), ("hall.zip", write_zip([("hall.gltf", gltf), ("hall.bin", data)]))])
        single = read_scan_file("hall.zip", write_zip([("hall.gltf", gltf), ("hall.bin", data), ("hall.png", TEXTURE)]))
        assert_same_mesh(mixed, single)
        assert_same_mesh(mixed, read_scan_file("hall.glb", as_glb()))
        assert_same_mesh(shown(mixed)[1], shown(single)[1])

    def test_the_model_nearest_the_top_is_chosen_as_in_one_zip(self):
        obj, mtl = obj_files()
        mixed = read_scan_files([
            ("scan.zip", write_zip([("deep/down/model.obj", obj), ("top.obj", obj)])), ("model.mtl", mtl),
        ])
        assert mixed.notes[0] == "Read 'top.obj' from the files sent."

    def test_two_of_a_name_across_the_zip_and_the_loose_files_are_not_guessed(self):
        gltf, data = loose("hall.bin", "textures/hall.png")
        mesh = read_scan_files([
            ("hall.zip", write_zip([("hall.gltf", gltf), ("hall.bin", data), ("a/hall.png", FLOOR)])),
            ("hall.png", TEXTURE),
        ])
        assert mesh.texture is None
        said = [note for note in mesh.notes if "ambiguous" in note]
        assert len(said) == 1 and "'a/hall.png' and 'hall.png'" in said[0]

    def test_a_loose_file_at_a_path_the_zip_holds_is_second(self):
        obj, mtl = obj_files()
        mesh = read_scan_files([
            ("scan.zip", write_zip([("model.obj", obj), ("model.mtl", mtl), ("wall.png", WALL)])), ("wall.png", FLOOR),
        ])
        assert mesh.texture == WALL
        assert "'wall.png' was sent twice; the first was read." in mesh.notes

    def test_files_left_alone_are_still_named(self):
        obj, mtl = obj_files()
        mesh = read_scan_files([("scan.zip", write_zip([("model.obj", obj), ("model.mtl", mtl)])),
                                ("wall.png", WALL), ("walk.mp4", b"\x00")])
        assert mesh.texture == WALL
        assert any("'walk.mp4' was sent with the scan and left alone" in note for note in mesh.notes)


class TestNestedAndRefused:

    def test_a_zip_inside_the_zip_is_not_read_and_is_said(self):
        obj, mtl = obj_files()
        inner = write_zip([("other.obj", obj)])
        mesh = read_scan_files([
            ("scan.zip", write_zip([("model.obj", obj), ("model.mtl", mtl), ("more/inner.zip", inner)])),
            ("wall.png", WALL),
        ])
        assert mesh.notes[0] == "Read 'model.obj' from the files sent."
        assert "'scan.zip/more/inner.zip' is a zip inside a zip, which is not read. " \
               "Unzip it and send what is in it." in mesh.notes
        assert not any("other.obj" in note for note in mesh.notes)

    def test_a_scan_only_in_a_nested_zip_is_refused(self):
        obj, _ = obj_files()
        with pytest.raises(RoomScanError, match="None of the files sent is a scan this can read"):
            read_scan_files([("scan.zip", write_zip([("inner.zip", write_zip([("m.obj", obj)]))])), ("wall.png", WALL)])

    def test_a_hidden_zip_is_left_alone_as_before(self):
        # macOS's `._scan.zip` beside the files is not a zip of the scan: named and left alone, never opened.
        obj, mtl = obj_files()
        mesh = read_scan_files([("model.obj", obj), ("model.mtl", mtl), ("wall.png", WALL), ("._scan.zip", b"junk")])
        assert mesh.texture == WALL
        assert any("'._scan.zip' was sent with the scan and left alone" in note for note in mesh.notes)
        assert not any("unpacked" in note for note in mesh.notes)

    def test_a_damaged_zip_among_the_files_is_refused_by_name(self):
        with pytest.raises(RoomScanError) as raised:
            read_scan_files([("scan.zip", b"PK\x03\x04 not really"), ("wall.png", WALL)])
        said = str(raised.value)
        assert "'scan.zip', sent with the other files, could not be read." in said and "damaged" in said

    def test_a_zip_with_a_name_that_climbs_out_is_refused_whole(self):
        obj, _ = obj_files()
        with pytest.raises(RoomScanError, match="points outside the zip"):
            read_scan_files([("scan.zip", write_zip([("../evil.obj", obj)])), ("wall.png", WALL)])


class TestLimitsCountTheUnpackedFiles:

    def sent(self):
        obj, mtl = obj_files()
        return [("scan.zip", write_zip([("model.obj", obj), ("model.mtl", mtl)])), ("wall.png", WALL)], obj, mtl

    def test_the_files_counted_are_the_zips_and_the_loose(self):
        sent, _, _ = self.sent()
        assert parse_files(sent, max_entries=3).texture == WALL
        with pytest.raises(RoomScanError, match="More than 2 files were sent, counting what is in the zip"):
            parse_files(sent, max_entries=2)

    def test_the_bytes_counted_are_what_the_zip_unpacks_to(self):
        sent, obj, mtl = self.sent()
        unpacked = len(obj) + len(mtl) + len(WALL)
        assert parse_files(sent, max_bytes=unpacked).texture == WALL
        with pytest.raises(RoomScanError, match="with the zip unpacked"):
            parse_files(sent, max_bytes=unpacked - 1)
