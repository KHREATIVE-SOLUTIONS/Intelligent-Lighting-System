"""A zipped OBJ's .mtl texture and Kd colours in the display copy (mesh.py, slice 40).

Polycam and Scaniverse export textured OBJ as an .obj, a .mtl naming map_Kd and
a JPG or PNG, zipped together. Every zip here is built in the test.
"""

import numpy as np
import pytest

from app.services.room_scan import read_scan_file
from app.services.room_scan.display_mesh import build_display_mesh
from app.services.room_scan.extract import extract_room
from app.services.room_scan.gltf import parse_glb
from app.services.room_scan.mesh import _map_file, parse_mtl
from tests.unit.room_scan_meshes import ROOM, as_scanned, write_obj, write_zip
from tests.unit.test_room_scan_display_mesh import fine_room, png

WALL = png(8, 8, (200, 40, 40))
FLOOR = png(4, 4, (40, 200, 40))


def room_uvs(vertices):
    """OBJ vt for the unturned room: u across it, and v so that glTF's (flipped) v runs up the depth."""
    return np.stack([vertices[:, 0] / ROOM["width"] + 0.5, 0.5 - vertices[:, 2] / ROOM["depth"]], axis=1)


def textured_obj(vertices, faces, uvs, groups, mtllib="model.mtl"):
    """An OBJ with one vt per point, its faces in `groups` of (material, face numbers)."""
    lines = [f"mtllib {mtllib}"] if mtllib else []
    lines += [f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in vertices]
    lines += [f"vt {u:.6f} {v:.6f}" for u, v in uvs]
    for material, chosen in groups:
        if material:
            lines.append(f"usemtl {material}")
        lines += [f"f {a + 1}/{a + 1} {b + 1}/{b + 1} {c + 1}/{c + 1}" for a, b, c in faces[chosen]]
    return ("\n".join(lines) + "\n").encode()


def scanned_room():
    vertices, faces = fine_room(20)
    return vertices, faces, as_scanned(vertices, 20.0, offset=(1.0, 0.0, 2.0))


def one_material_zip(texture=WALL, mtl=b"newmtl wall\nKd 1 1 1\nmap_Kd textures/wall.png\n"):
    vertices, faces, scanned = scanned_room()
    obj = textured_obj(scanned, faces, room_uvs(vertices), [("wall", np.arange(len(faces)))])
    files = [("export/model.obj", obj), ("export/model.mtl", mtl)]
    if texture is not None:
        files.append(("export/textures/wall.png", texture))
    return write_zip(files), obj


def display_of(mesh, cap=3000):
    return build_display_mesh(mesh, extract_room(mesh).frame, cap=cap)


def read_back(display):
    return parse_glb(display.glb, "room.glb")


class TestTexture:

    def test_the_uvs_and_texture_are_kept_and_flipped_to_gltf(self):
        archive, _ = one_material_zip()
        mesh = read_scan_file("polycam.zip", archive)
        assert mesh.texture == WALL and mesh.texture_mime == "image/png"
        assert mesh.uvs is not None and len(mesh.uvs) == len(mesh.vertices)
        assert mesh.notes == ["Read 'export/model.obj' from the zip."]

        display = display_of(mesh)
        assert display.info["textured"] is True and display.info["texture_px"] == [8, 8]
        back = read_back(display)
        assert back.texture == WALL and back.uvs is not None
        # Through decimation each UV still goes with its place: u across the room, glTF v (1 - vt) down its depth.
        assert np.median(np.abs(back.uvs[:, 0] - (back.vertices[:, 0] / ROOM["width"] + 0.5))) < 0.03
        assert np.median(np.abs(back.uvs[:, 1] - (back.vertices[:, 2] / ROOM["depth"] + 0.5))) < 0.03

    def test_the_room_read_is_the_room_the_bare_obj_gives(self):
        archive, obj = one_material_zip()
        found = extract_room(read_scan_file("polycam.zip", archive))
        alone = read_scan_file("model.obj", obj)
        assert alone.texture is None and alone.uvs is None
        expected = extract_room(alone)
        assert found.shell["room"] == expected.shell["room"]
        assert found.shell["risers"] == expected.shell["risers"]

    def test_the_room_is_unchanged_when_every_corner_has_its_own_vt(self):
        # The worst seams: each triangle its own three coordinates, so every point is split.
        vertices, faces, scanned = scanned_room()
        uvs = room_uvs(vertices)[faces.reshape(-1)]
        lines = ["mtllib model.mtl"] + [f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in scanned]
        lines += [f"vt {u:.6f} {v:.6f}" for u, v in uvs] + ["usemtl wall"]
        lines += [f"f {a + 1}/{3 * i + 1} {b + 1}/{3 * i + 2} {c + 1}/{3 * i + 3}" for i, (a, b, c) in enumerate(faces)]
        obj = ("\n".join(lines) + "\n").encode()
        mesh = read_scan_file("scan.zip", write_zip([
            ("model.obj", obj), ("model.mtl", b"newmtl wall\nmap_Kd wall.png\n"), ("wall.png", WALL),
        ]))
        alone = read_scan_file("model.obj", obj)
        assert mesh.texture == WALL and len(mesh.vertices) > len(alone.vertices)
        found, expected = extract_room(mesh), extract_room(alone)
        assert found.shell["room"] == expected.shell["room"]
        assert found.shell["risers"] == expected.shell["risers"]

    def test_a_seam_gives_a_point_one_vertex_for_each_coordinate(self):
        obj = (b"mtllib m.mtl\nv 0 0 0\nv 1 0 0\nv 1 0 1\nv 0 0 1\n"
               b"vt 0 0\nvt 1 0\nvt 1 1\nvt 0.5 0.25\nvt 0.5 0.5\nvt 0.5 0.75\n"
               b"usemtl a\nf 1/1 2/2 3/3\nf 1/4 3/5 4/6\n")
        mesh = read_scan_file("s.zip", write_zip([("s.obj", obj), ("m.mtl", b"newmtl a\nmap_Kd t.png\n"),
                                                  ("t.png", WALL)]))
        assert len(mesh.vertices) == 6 and mesh.faces.shape == (2, 3)
        pairs = {(tuple(mesh.vertices[i]), tuple(np.round(mesh.uvs[i], 4))) for i in mesh.faces.reshape(-1)}
        assert ((1.0, 0.0, 1.0), (1.0, 0.0)) in pairs            # vt 1 1 is glTF (1, 0)
        assert ((1.0, 0.0, 1.0), (0.5, 0.5)) in pairs
        assert ((0.0, 0.0, 0.0), (0.5, 0.75)) in pairs           # vt 0.5 0.25

    def test_a_large_texture_is_made_2048_px(self):
        pytest.importorskip("PIL")
        big = png(4096, 8)
        archive, _ = one_material_zip(texture=big)
        display = display_of(read_scan_file("polycam.zip", archive))
        assert display.info["texture_px"] == [2048, 4]
        assert read_back(display).texture != big
        assert any("2048 x 4" in note for note in display.info["notes"])

    def test_the_texture_covering_most_triangles_is_used_and_said(self):
        vertices, faces, scanned = scanned_room()
        on_floor = (vertices[faces][:, :, 1] < 0.01).all(axis=1)
        assert 0 < on_floor.sum() < (~on_floor).sum()
        obj = textured_obj(scanned, faces, room_uvs(vertices),
                           [("floor", np.flatnonzero(on_floor)), ("wall", np.flatnonzero(~on_floor))])
        mtl = b"newmtl floor\nmap_Kd floor.png\n\nnewmtl wall\nmap_Kd -s 1 1 1 wall.png\n"
        mesh = read_scan_file("scan.zip", write_zip([
            ("model.obj", obj), ("model.mtl", mtl), ("floor.png", FLOOR), ("wall.png", WALL),
        ]))
        assert mesh.texture == WALL
        said = [note for note in mesh.notes if "texture images" in note]
        assert len(said) == 1 and "2 texture images" in said[0] and "'wall.png'" in said[0]
        assert f"{int((~on_floor).sum()):,} of its {len(faces):,} triangles" in said[0]
        assert display_of(mesh).info["textured"] is True

    def test_materials_sharing_one_image_count_together(self):
        vertices, faces, scanned = scanned_room()
        on_floor = (vertices[faces][:, :, 1] < 0.01).all(axis=1)
        walls = np.flatnonzero(~on_floor)
        half = len(walls) // 2
        # floor alone beats either half of the walls; both halves together beat the floor.
        obj = textured_obj(scanned, faces, room_uvs(vertices), [
            ("floor", np.flatnonzero(on_floor)), ("a", walls[:half]), ("b", walls[half:]),
        ])
        mtl = b"newmtl floor\nmap_Kd floor.png\nnewmtl a\nmap_Kd wall.png\nnewmtl b\nmap_Kd wall.png\n"
        mesh = read_scan_file("scan.zip", write_zip([
            ("model.obj", obj), ("model.mtl", mtl), ("floor.png", FLOOR), ("wall.png", WALL),
        ]))
        assert mesh.texture == WALL


class TestFallBack:

    def test_a_missing_texture_leaves_the_plain_mesh_with_a_warning(self):
        # Kd 0.8 is what exporters write beside a map: it must not stand in for the missing image.
        archive, obj = one_material_zip(texture=None, mtl=b"newmtl wall\nKd 0.8 0.8 0.8\nmap_Kd textures/wall.png\n")
        mesh = read_scan_file("polycam.zip", archive)
        alone = read_scan_file("model.obj", obj)
        assert mesh.texture is None and mesh.uvs is None and mesh.colors is None
        assert np.array_equal(mesh.vertices, alone.vertices) and np.array_equal(mesh.faces, alone.faces)
        assert any("'textures/wall.png'" in note and "not in the zip" in note for note in mesh.notes)
        display = display_of(mesh)
        assert display is not None and display.info["textured"] is False

    def test_a_texture_that_is_not_png_or_jpeg_is_a_warning(self):
        archive, _ = one_material_zip(texture=b"GIF89a not an image")
        mesh = read_scan_file("polycam.zip", archive)
        assert mesh.texture is None and mesh.uvs is None
        assert any("not a PNG or JPEG" in note for note in mesh.notes)

    def test_an_unreadable_png_draws_the_room_without_it(self):
        pytest.importorskip("PIL")
        archive, _ = one_material_zip(texture=b"\x89PNG\r\n\x1a\n" + bytes(64))
        mesh = read_scan_file("polycam.zip", archive)
        display = display_of(mesh)
        assert display.info["textured"] is False and read_back(display).texture is None
        assert any("could not be read" in note for note in display.info["notes"])

    def test_faces_without_vt_are_not_drawn_with_one_texel(self):
        vertices, faces, scanned = scanned_room()
        obj = ("mtllib model.mtl\n" + "\n".join(f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in scanned)
               + "\nusemtl wall\n" + "\n".join(f"f {a + 1}//1 {b + 1}//1 {c + 1}//1" for a, b, c in faces)
               + "\n").encode()
        mesh = read_scan_file("scan.zip", write_zip([
            ("model.obj", obj), ("model.mtl", b"newmtl wall\nKd 0.8 0.8 0.8\nmap_Kd wall.png\n"), ("wall.png", WALL),
        ]))
        assert mesh.texture is None and mesh.uvs is None and mesh.colors is None
        assert any("no texture coordinates" in note for note in mesh.notes)
        assert display_of(mesh).info["textured"] is False

    def test_a_missing_mtl_is_a_warning(self):
        vertices, faces, scanned = scanned_room()
        obj = textured_obj(scanned, faces, room_uvs(vertices), [("wall", np.arange(len(faces)))])
        mesh = read_scan_file("scan.zip", write_zip([("model.obj", obj)]))
        assert mesh.texture is None
        assert any("'model.mtl'" in note for note in mesh.notes)

    def test_an_obj_sent_alone_reads_as_before(self):
        _, obj = one_material_zip()
        mesh = read_scan_file("model.obj", obj)
        assert mesh.notes == [] and mesh.texture is None and mesh.colors is None


class TestFlatColour:

    def test_kd_without_a_map_is_a_flat_base_colour(self):
        vertices, faces, scanned = scanned_room()
        obj = textured_obj(scanned, faces, room_uvs(vertices), [("wall", np.arange(len(faces)))])
        mesh = read_scan_file("scan.zip", write_zip([("model.obj", obj), ("model.mtl", b"newmtl wall\nKd 1 0.5 0\n")]))
        assert mesh.texture is None and mesh.uvs is None
        # Kd is sRGB, kept linear like PLY colours: 0.5 is 0.214.
        assert mesh.colors[0] == pytest.approx([1.0, 0.2140, 0.0], abs=0.002)
        assert len(mesh.vertices) == len(read_scan_file("model.obj", obj).vertices)
        display = display_of(mesh)
        assert display.info["colours"] is True and display.info["textured"] is False
        assert read_back(display).colors.mean(axis=0) == pytest.approx([1.0, 0.214, 0.0], abs=0.01)

    def test_white_kd_adds_no_colours(self):
        vertices, faces, scanned = scanned_room()
        obj = textured_obj(scanned, faces, room_uvs(vertices), [("wall", np.arange(len(faces)))])
        mesh = read_scan_file("scan.zip", write_zip([("model.obj", obj), ("model.mtl", b"newmtl wall\nKd 1 1 1\n")]))
        assert mesh.colors is None


class TestMtl:

    def test_map_kd_options_are_left_off_the_file(self):
        assert _map_file("-s 1 1 1 -bm 0.5 my wall.jpg") == "my wall.jpg"
        assert _map_file("-o 0 0 -clamp on wall.png") == "wall.png"
        assert _map_file("-imfchan r bump.png") == "bump.png"
        assert _map_file("wall.png") == "wall.png"

    def test_parse_mtl(self):
        found = parse_mtl("# x\nnewmtl a\n  Kd 0.2 0.4 0.6\n  map_Kd tex\\a.jpg\nnewmtl b\nKd 0.5\n")
        assert found["a"].kd == (0.2, 0.4, 0.6) and found["a"].map_kd == "tex\\a.jpg"
        assert found["b"].kd == (0.5, 0.5, 0.5) and found["b"].map_kd is None

    def test_a_windows_path_in_map_kd_is_found_by_its_name(self):
        archive, _ = one_material_zip(mtl=b"newmtl wall\nmap_Kd C:\\Users\\scan\\Desktop\\wall.png\n")
        archive = write_zip([(name, data) for name, data in _entries(archive) if not name.endswith(".png")]
                            + [("export/wall.png", WALL)])
        mesh = read_scan_file("polycam.zip", archive)
        assert mesh.texture == WALL


def _entries(archive):
    import io
    import zipfile
    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        return [(name, zipped.read(name)) for name in zipped.namelist()]


def test_write_obj_helper_is_untextured():
    """The shared helper the other OBJ tests use carries no mtllib, so those tests read as before."""
    assert b"mtllib" not in write_obj(np.zeros((3, 3)), np.array([[0, 1, 2]]))
