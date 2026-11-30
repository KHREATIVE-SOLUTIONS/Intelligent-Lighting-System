"""An OBJ sent as its own three files, not zipped (bundle.parse_files, slice 41).

Polycam and Scaniverse also share a textured OBJ as the .obj, the .mtl and the
image, loose. Sent together they must give what the same three files zipped give.
"""

import numpy as np
import pytest

from app.services.room_scan import RoomScanError, read_scan_file, read_scan_files
from app.services.room_scan.bundle import parse_files
from app.services.room_scan.extract import extract_room
from tests.unit.room_scan_meshes import write_obj, write_ply, write_zip
from tests.unit.test_room_scan_obj_texture import (
    FLOOR, WALL, display_of, read_back, room_uvs, scanned_room, textured_obj,
)

MTL = b"newmtl wall\nKd 1 1 1\nmap_Kd textures/wall.png\n"


def three_files(texture=WALL, mtl=MTL):
    """The files an app shares, as a browser sends them: by name alone, no folder."""
    vertices, faces, scanned = scanned_room()
    obj = textured_obj(scanned, faces, room_uvs(vertices), [("wall", np.arange(len(faces)))])
    sent = [("model.obj", obj)]
    if mtl is not None:
        sent.append(("model.mtl", mtl))
    if texture is not None:
        sent.append(("wall.png", texture))
    return sent, obj


class TestTheSameAsTheZip:

    def test_loose_files_give_the_zipped_files_display_copy(self):
        sent, _ = three_files()
        loose = read_scan_files(sent)
        zipped = read_scan_file("polycam.zip", write_zip([
            ("model.obj", sent[0][1]), ("model.mtl", MTL), ("textures/wall.png", WALL),
        ]))
        assert loose.texture == WALL and loose.texture_mime == "image/png"
        assert np.array_equal(loose.vertices, zipped.vertices)
        assert np.array_equal(loose.faces, zipped.faces)
        assert np.array_equal(loose.uvs, zipped.uvs)
        assert loose.notes == ["Read 'model.obj' from the files sent."]
        # Named by its own file: there is no zip to name it by.
        assert loose.source_file == "model.obj"
        assert extract_room(loose).shell["scan"]["file"] == "model.obj"

    def test_the_uvs_are_flipped_to_gltf_through_the_display_copy(self):
        from tests.unit.room_scan_meshes import ROOM

        sent, _ = three_files()
        display = display_of(read_scan_files(sent))
        assert display.info["textured"] is True and display.info["texture_px"] == [8, 8]
        back = read_back(display)
        assert back.texture == WALL and back.uvs is not None
        assert np.median(np.abs(back.uvs[:, 0] - (back.vertices[:, 0] / ROOM["width"] + 0.5))) < 0.03
        assert np.median(np.abs(back.uvs[:, 1] - (back.vertices[:, 2] / ROOM["depth"] + 0.5))) < 0.03

    def test_a_seam_point_has_its_flipped_coordinates(self):
        obj = (b"mtllib m.mtl\nv 0 0 0\nv 1 0 0\nv 1 0 1\nv 0 0 1\n"
               b"vt 0 0\nvt 1 0\nvt 1 1\nvt 0.5 0.25\nvt 0.5 0.5\nvt 0.5 0.75\n"
               b"usemtl a\nf 1/1 2/2 3/3\nf 1/4 3/5 4/6\n")
        mesh = read_scan_files([("s.obj", obj), ("m.mtl", b"newmtl a\nmap_Kd t.png\n"), ("t.png", WALL)])
        pairs = {(tuple(mesh.vertices[i]), tuple(np.round(mesh.uvs[i], 4))) for i in mesh.faces.reshape(-1)}
        assert ((1.0, 0.0, 1.0), (1.0, 0.0)) in pairs            # vt 1 1 is glTF (1, 0)
        assert ((0.0, 0.0, 0.0), (0.5, 0.75)) in pairs           # vt 0.5 0.25

    def test_the_texture_covering_most_triangles_is_chosen_as_in_a_zip(self):
        vertices, faces, scanned = scanned_room()
        on_floor = (vertices[faces][:, :, 1] < 0.01).all(axis=1)
        obj = textured_obj(scanned, faces, room_uvs(vertices),
                           [("floor", np.flatnonzero(on_floor)), ("wall", np.flatnonzero(~on_floor))])
        mtl = b"newmtl floor\nmap_Kd floor.png\nnewmtl wall\nmap_Kd wall.png\n"
        mesh = read_scan_files([("model.obj", obj), ("model.mtl", mtl), ("floor.png", FLOOR), ("wall.png", WALL)])
        assert mesh.texture == WALL
        assert any("2 texture images" in note and "'wall.png'" in note for note in mesh.notes)

    def test_the_order_files_are_sent_in_does_not_matter(self):
        sent, _ = three_files()
        assert read_scan_files(list(reversed(sent))).texture == WALL

    def test_a_jpeg_named_jpg_is_kept(self):
        jpeg = b"\xff\xd8\xff\xe0" + bytes(32)
        sent, _ = three_files(texture=None, mtl=b"newmtl wall\nmap_Kd wall.jpg\n")
        mesh = read_scan_files(sent + [("wall.jpg", jpeg)])
        assert mesh.texture == jpeg and mesh.texture_mime == "image/jpeg"


class TestFallBack:

    def test_a_missing_mtl_is_said_and_the_mesh_is_the_bare_obj(self):
        sent, obj = three_files(mtl=None)
        mesh = read_scan_files(sent)
        alone = read_scan_file("model.obj", obj)
        assert mesh.texture is None and mesh.uvs is None and mesh.colors is None
        assert np.array_equal(mesh.vertices, alone.vertices) and np.array_equal(mesh.faces, alone.faces)
        assert "The OBJ names 'model.mtl', which is not among the files sent; " \
               "the room is drawn without its colours." in mesh.notes

    def test_a_missing_image_is_said_and_kd_does_not_stand_in(self):
        sent, obj = three_files(texture=None, mtl=b"newmtl wall\nKd 0.8 0.8 0.8\nmap_Kd textures/wall.png\n")
        mesh = read_scan_files(sent)
        alone = read_scan_file("model.obj", obj)
        assert mesh.texture is None and mesh.uvs is None and mesh.colors is None
        assert np.array_equal(mesh.vertices, alone.vertices) and np.array_equal(mesh.faces, alone.faces)
        assert "The texture 'textures/wall.png' the .mtl names is not among the files sent; " \
               "the room is drawn without it." in mesh.notes
        assert display_of(mesh).info["textured"] is False

    def test_the_zips_own_words_are_unchanged(self):
        sent, _ = three_files(texture=None)
        mesh = read_scan_file("scan.zip", write_zip(sent))
        assert any("is not in the zip" in note for note in mesh.notes)
        assert mesh.notes[0] == "Read 'model.obj' from the zip."


class TestOneFile:

    def test_one_file_reads_exactly_as_it_did(self):
        _, obj = three_files()
        mesh = read_scan_files([("model.obj", obj)])
        assert mesh.notes == [] and mesh.texture is None and mesh.uvs is None and mesh.colors is None
        before = read_scan_file("model.obj", obj)
        assert np.array_equal(mesh.vertices, before.vertices) and np.array_equal(mesh.faces, before.faces)

    def test_one_zip_is_still_a_zip(self):
        sent, _ = three_files()
        mesh = read_scan_files([("polycam.zip", write_zip(sent))])
        assert mesh.texture == WALL and mesh.notes[0] == "Read 'model.obj' from the zip."

    def test_nothing_sent_is_refused(self):
        with pytest.raises(RoomScanError, match="No file"):
            read_scan_files([])


class TestWhatIsSent:

    def test_files_outside_the_list_are_left_alone_and_named(self):
        sent, _ = three_files()
        mesh = read_scan_files(sent + [("notes.txt", b"hello"), ("walk.mp4", b"\x00" * 10), (".DS_Store", b"x")])
        assert mesh.texture == WALL
        assert mesh.notes[0] == "Read 'model.obj' from the files sent."
        said = [note for note in mesh.notes if "left alone" in note]
        assert len(said) == 1
        assert "'notes.txt', 'walk.mp4' and '.DS_Store' were sent with the scan and left alone" in said[0]
        assert ".obj, .mtl, .png, .jpg, .jpeg" in said[0]

    def test_a_zip_among_several_files_is_unpacked_with_them(self):
        # Slice 43: was left alone. Its files are the same three, so each is a second copy, said as sent twice.
        sent, _ = three_files()
        mesh = read_scan_files(sent + [("other.zip", write_zip(sent))])
        assert mesh.texture == WALL
        assert "'other.zip' was unpacked and read together with the other files sent." in mesh.notes
        assert "'model.obj', 'model.mtl' and 'wall.png' were sent twice; the first was read." in mesh.notes
        assert not any("left alone" in note for note in mesh.notes)

    def test_a_folder_in_a_name_is_dropped(self):
        sent, obj = three_files()
        mesh = read_scan_files([("C:\\scans\\model.obj", obj), ("export/model.mtl", MTL), ("wall.png", WALL)])
        assert mesh.texture == WALL and mesh.source_file == "model.obj"

    def test_a_name_sent_twice_reads_the_first(self):
        sent, _ = three_files()
        mesh = read_scan_files(sent + [("WALL.png", FLOOR)])
        assert mesh.texture == WALL
        assert "'WALL.png' was sent twice; the first was read." in mesh.notes

    def test_models_are_chosen_in_the_zip_order(self):
        vertices, faces, scanned = scanned_room()
        mesh = read_scan_files([("room.ply", write_ply(scanned, faces)), ("room.obj", write_obj(scanned, faces))])
        assert mesh.format == "obj"
        assert mesh.notes[0] == "Read 'room.obj' from the files sent."
        assert "'room.ply' was also sent and not read: one scan is read at a time. " \
               "Check the room against the venue." in mesh.notes

    def test_no_model_among_them_is_refused_naming_them(self):
        with pytest.raises(RoomScanError, match="None of the files sent is a scan this can read") as raised:
            read_scan_files([("model.mtl", MTL), ("wall.png", WALL)])
        assert "'model.mtl' and 'wall.png'" in str(raised.value)
        with pytest.raises(RoomScanError, match="None of the files sent is a scan or part of one") as raised:
            read_scan_files([("a.txt", b"x"), ("b.txt", b"y")])
        assert "'a.txt' and 'b.txt' were left alone." in str(raised.value)

    def test_a_zip_sent_with_a_thumbnail_is_read(self):
        # Slice 43: was refused, telling the zip to be sent on its own. Now the zip is unpacked and its scan read.
        sent, _ = three_files()
        mesh = read_scan_files([("polycam.zip", write_zip(sent)), ("thumb.png", WALL)])
        assert mesh.texture == WALL and mesh.source_file == "model.obj"
        assert mesh.notes[:2] == [
            "Read 'model.obj' from the files sent.",
            "'polycam.zip' was unpacked and read together with the other files sent.",
        ]


class TestLimits:

    def test_more_than_the_bytes_a_zip_may_hold_is_refused(self):
        sent, _ = three_files()
        total = sum(len(data) for _, data in sent)
        assert parse_files(sent, max_bytes=total).texture == WALL
        with pytest.raises(RoomScanError, match="come to more than"):
            parse_files(sent, max_bytes=total - 1)

    def test_more_files_than_a_zip_may_hold_is_refused(self):
        sent, _ = three_files()
        assert parse_files(sent, max_entries=3).texture == WALL
        with pytest.raises(RoomScanError, match="More than 2 files were sent"):
            parse_files(sent, max_entries=2)

    def test_ignored_files_count_toward_the_limits(self):
        sent, _ = three_files()
        total = sum(len(data) for _, data in sent)
        with pytest.raises(RoomScanError, match="come to more than"):
            parse_files(sent + [("walk.mp4", b"\x00")], max_bytes=total)
