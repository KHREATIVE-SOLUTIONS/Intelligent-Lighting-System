"""The scanned room's display copy (services/room_scan/display_mesh.py, slice 38).

Decimation to the cap, colours and UVs kept through it, the image kept or made
smaller, and the copy standing in the frame the shell was read in.
"""

import struct
import zlib

import numpy as np
import pytest

from app.services.room_scan import display_mesh as dm
from app.services.room_scan.display_mesh import build_display_mesh, decimate, write_glb
from app.services.room_scan.extract import RoomFrame, extract_room
from app.services.room_scan.gltf import parse_glb
from app.services.room_scan.mesh import parse_obj, parse_ply
from tests.unit.room_scan_meshes import (
    ROOM, STAGE, as_scanned, box, gltf_scene, merge, room_mesh, sample_surface, write_glb as scene_glb, write_obj,
    write_ply,
)

# --- helpers ---------------------------------------------------------------


def grid_box(x0, x1, y0, y1, z0, z1, n):
    """A box with each face cut into an n by n grid: 12 n^2 triangles."""
    faces_out, points = [], []
    sides = [
        ((x0, y0, z0), (x1 - x0, 0, 0), (0, 0, z1 - z0)),   # floor
        ((x0, y1, z0), (x1 - x0, 0, 0), (0, 0, z1 - z0)),   # ceiling
        ((x0, y0, z0), (x1 - x0, 0, 0), (0, y1 - y0, 0)),   # upstage wall
        ((x0, y0, z1), (x1 - x0, 0, 0), (0, y1 - y0, 0)),
        ((x0, y0, z0), (0, 0, z1 - z0), (0, y1 - y0, 0)),
        ((x1, y0, z0), (0, 0, z1 - z0), (0, y1 - y0, 0)),
    ]
    t = np.linspace(0.0, 1.0, n + 1)
    for origin, u, v in sides:
        base = len(points) and sum(len(p) for p in points)
        uu, vv = np.meshgrid(t, t, indexing="ij")
        grid = np.array(origin) + uu.reshape(-1, 1) * np.array(u) + vv.reshape(-1, 1) * np.array(v)
        points.append(grid)
        idx = np.arange((n + 1) * (n + 1)).reshape(n + 1, n + 1) + base
        a, b, c, d = idx[:-1, :-1].ravel(), idx[1:, :-1].ravel(), idx[1:, 1:].ravel(), idx[:-1, 1:].ravel()
        faces_out.append(np.stack([a, b, c], axis=1))
        faces_out.append(np.stack([a, c, d], axis=1))
    return np.concatenate(points), np.concatenate(faces_out)


def fine_room(n=40):
    """The synthetic room (12 x 9 x 5 with its stage) with its walls cut fine: well over 10,000 triangles."""
    hw, hd = ROOM["width"] / 2.0, ROOM["depth"] / 2.0
    walls = grid_box(-hw, hw, 0.0, ROOM["height"], -hd, hd, n)
    stage = box(STAGE["x_min"], STAGE["x_max"], 0.0, STAGE["height"], STAGE["z_min"], STAGE["z_max"])
    return merge([walls, stage])


def png(width, height, rgb=(200, 40, 40)):
    """A plain PNG, standard library only."""
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def coloured_ply(vertices, faces, colours):
    """A binary PLY with uchar red, green and blue on every vertex."""
    header = "\n".join([
        "ply", "format binary_little_endian 1.0", f"element vertex {len(vertices)}",
        "property float x", "property float y", "property float z",
        "property uchar red", "property uchar green", "property uchar blue",
        f"element face {len(faces)}", "property list uchar int vertex_indices", "end_header",
    ]) + "\n"
    rows = np.zeros(len(vertices), dtype=[("p", "<f4", 3), ("c", "u1", 3)])
    rows["p"], rows["c"] = vertices, colours
    out = header.encode() + rows.tobytes()
    for a, b, c in faces:
        out += struct.pack("<B3i", 3, int(a), int(b), int(c))
    return out


def with_looks(doc, data, uvs=None, colours=None, image=None):
    """The one-part scene of gltf_scene with TEXCOORD_0, COLOR_0 and a base-colour image added."""
    data = bytearray(data)
    primitive = doc["meshes"][0]["primitives"][0]

    def view(raw):
        while len(data) % 4:
            data.append(0)
        doc["bufferViews"].append({"buffer": 0, "byteOffset": len(data), "byteLength": len(raw)})
        data.extend(raw)
        return len(doc["bufferViews"]) - 1

    def accessor(array, kind):
        doc["accessors"].append({"bufferView": view(array.astype("<f4").tobytes()), "componentType": 5126,
                                 "count": len(array), "type": kind})
        return len(doc["accessors"]) - 1

    if colours is not None:
        primitive["attributes"]["COLOR_0"] = accessor(colours, "VEC3")
    if uvs is not None:
        primitive["attributes"]["TEXCOORD_0"] = accessor(uvs, "VEC2")
    if image is not None:
        doc["images"] = [{"bufferView": view(image), "mimeType": "image/png"}]
        doc["textures"] = [{"source": 0}]
        doc["materials"] = [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}]
        primitive["material"] = 0
    doc["buffers"][0]["byteLength"] = len(data)
    return doc, bytes(data)


def read_back(display):
    """The display copy as any glTF reader would have it."""
    return parse_glb(display.glb, "room.glb")


# --- decimation ------------------------------------------------------------


class TestDecimate:

    def test_a_fine_mesh_comes_under_the_cap_and_keeps_its_shape(self):
        vertices, faces = fine_room(40)
        assert len(faces) > 19_000
        positions, out, _, _ = decimate(vertices, faces, cap=3000)
        assert 300 < len(out) <= 3000
        # The room's box is still the room's box, to within a cube or so.
        assert positions.min(axis=0) == pytest.approx([-6.0, 0.0, -4.5], abs=0.25)
        assert positions.max(axis=0) == pytest.approx([6.0, 5.0, 4.5], abs=0.25)
        # No triangle has two corners the same, and none comes twice.
        assert ((out[:, 0] != out[:, 1]) & (out[:, 1] != out[:, 2]) & (out[:, 0] != out[:, 2])).all()
        assert len(np.unique(np.sort(out, axis=1), axis=0)) == len(out)

    def test_the_default_cap_is_150k(self):
        assert dm.MAX_DISPLAY_TRIANGLES == 150_000
        vertices, faces = fine_room(115)
        assert len(faces) > 150_000
        _, out, _, _ = decimate(vertices, faces)
        assert len(out) <= 150_000

    def test_a_mesh_under_the_cap_is_left_as_it_is(self):
        vertices, faces = room_mesh()
        positions, out, _, _ = decimate(vertices, faces, cap=10_000)
        assert len(out) == len(faces)
        assert sorted(map(tuple, np.round(positions, 6))) == sorted(map(tuple, np.round(vertices, 6)))

    def test_points_no_triangle_uses_are_dropped(self):
        vertices, faces = box(0, 1, 0, 1, 0, 1)
        vertices = np.vstack([vertices, [[50.0, 50.0, 50.0], [np.nan, 0.0, 0.0]]])
        positions, out, _, _ = decimate(vertices, faces)
        assert len(positions) == 8 and np.isfinite(positions).all()


# --- the frame ---------------------------------------------------------------


class TestFrame:

    def test_the_copy_lands_where_the_shell_does(self):
        """Turned 25 degrees, moved, Z-up and in centimetres: the copy comes back to the shell's room."""
        vertices, faces = room_mesh()
        content = write_obj(as_scanned(vertices, 25.0, offset=(2.0, 0.5, -3.0), up="z", units_per_metre=100.0), faces)
        mesh = parse_obj(content, "club.obj")
        found = extract_room(mesh)
        display = build_display_mesh(mesh, found.frame)
        room = found.shell["room"]
        points = read_back(display).vertices

        assert points.min(axis=0) == pytest.approx([-room["width"] / 2, 0.0, -room["depth"] / 2], abs=0.06)
        assert points.max(axis=0) == pytest.approx([room["width"] / 2, room["height"], room["depth"] / 2], abs=0.06)
        # The stage's top stands where the shell's stage is: upstage, at -Z.
        stage = found.shell["risers"][0]
        top = points[np.abs(points[:, 1] - STAGE["height"]) < 0.05]
        assert len(top) == 4
        assert top[:, 0].mean() == pytest.approx(stage["center_x"], abs=0.06)
        assert top[:, 2].mean() == pytest.approx(stage["center_z"], abs=0.06)
        assert stage["center_z"] < 0

    def test_a_further_quarter_turn_turns_the_copy_with_the_shell(self):
        vertices, faces = room_mesh()
        mesh = parse_obj(write_obj(vertices, faces), "club.obj")
        from app.services.room_scan.extract import ScanOptions
        found = extract_room(mesh, ScanOptions(rotate=90))
        points = read_back(build_display_mesh(mesh, found.frame)).vertices
        room = found.shell["room"]
        assert points.max(axis=0)[[0, 2]] == pytest.approx([room["width"] / 2, room["depth"] / 2], abs=0.06)
        stage = found.shell["risers"][0]
        top = points[np.abs(points[:, 1] - STAGE["height"]) < 0.05]
        assert top[:, 0].mean() == pytest.approx(stage["center_x"], abs=0.06)
        assert top[:, 2].mean() == pytest.approx(stage["center_z"], abs=0.06)

    def test_frame_apply_is_the_order_the_points_were_read_in(self):
        frame = RoomFrame(up="z", scale=0.01, floor=1.0, turn=0.0, cx=2.0, cz=-1.0, turns=1)
        # Z-up (x, y, z) in cm -> Y-up (x, z, -y) -> metres -> floor off -> centre off -> quarter turn (x, z) -> (-z, x).
        out = frame.apply(np.array([[300.0, 100.0, 250.0]]))
        assert out[0] == pytest.approx([-(-1.0 + 1.0), 2.5 - 1.0, 3.0 - 2.0])

    def test_a_point_cloud_copy_is_points_since_slice_39(self):
        vertices, faces = room_mesh()
        mesh = parse_ply(write_ply(sample_surface(vertices, faces, 30_000)), "cloud.ply")
        found = extract_room(mesh)
        display = build_display_mesh(mesh, found.frame)
        assert display is not None and display.info["kind"] == "points"
        assert build_display_mesh(mesh, None) is None


# --- colour, UVs and the image ---------------------------------------------------


class TestLooks:

    def test_ply_colours_are_kept_through_decimation(self):
        vertices, faces = fine_room(30)
        rgb = np.where((vertices[:, 1] < 0.01)[:, None], [255, 0, 0], [0, 0, 255]).astype(np.uint8)
        mesh = parse_ply(coloured_ply(vertices, faces, rgb), "room.ply")
        assert mesh.colors is not None
        found = extract_room(mesh)
        display = build_display_mesh(mesh, found.frame, cap=2000)
        assert display.info["colours"] is True and display.info["triangles"] <= 2000
        assert display.info["decimated"] is True
        back = read_back(display)
        floor = back.colors[back.vertices[:, 1] < 0.01]
        ceiling = back.colors[back.vertices[:, 1] > ROOM["height"] - 0.01]
        assert len(floor) and len(ceiling)
        assert floor[:, 0].mean() > 0.6 and floor[:, 2].mean() < 0.4
        assert ceiling[:, 2].mean() > 0.9 and ceiling[:, 0].mean() < 0.1

    def test_ply_bytes_are_read_as_srgb(self):
        vertices, faces = box(0, 1, 0, 1, 0, 1)
        mesh = parse_ply(coloured_ply(vertices, faces, np.full((8, 3), 128, np.uint8)), "box.ply")
        assert mesh.colors[0] == pytest.approx([0.2158] * 3, abs=0.002)   # sRGB 128 is linear 0.216

    def test_gltf_colour_0_is_kept(self):
        vertices, faces = fine_room(20)
        colours = np.where((vertices[:, 1] < 0.01)[:, None], [0.0, 1.0, 0.0], [1.0, 1.0, 1.0])
        doc, data = gltf_scene([(vertices, faces, {})])
        doc, data = with_looks(doc, data, colours=colours)
        mesh = parse_glb(scene_glb(doc, data), "room.glb")
        display = build_display_mesh(mesh, extract_room(mesh).frame, cap=1500)
        back = read_back(display)
        floor = back.colors[back.vertices[:, 1] < 0.01]
        assert display.info["colours"] and floor[:, 1].mean() > 0.9 and floor[:, 0].mean() < 0.3

    def textured(self, image, yaw=20.0):
        vertices, faces = fine_room(30)
        uvs = np.stack([vertices[:, 0] / ROOM["width"] + 0.5, vertices[:, 2] / ROOM["depth"] + 0.5], axis=1)
        doc, data = gltf_scene([(as_scanned(vertices, yaw, offset=(1.0, 0.0, 2.0)), faces, {})])
        doc, data = with_looks(doc, data, uvs=uvs, image=image)
        return parse_glb(scene_glb(doc, data), "room.glb")

    def test_a_glb_texture_keeps_its_uvs_and_image(self):
        image = png(8, 8)
        mesh = self.textured(image)
        assert mesh.texture == image and mesh.uvs is not None
        display = build_display_mesh(mesh, extract_room(mesh).frame, cap=3000)
        assert display.info["textured"] is True and display.info["triangles"] <= 3000
        back = read_back(display)
        assert back.texture == image and back.uvs is not None
        # Each UV still goes with its place in the room: u across, v up and down the room.
        u_expected = back.vertices[:, 0] / ROOM["width"] + 0.5
        v_expected = back.vertices[:, 2] / ROOM["depth"] + 0.5
        assert np.median(np.abs(back.uvs[:, 0] - u_expected)) < 0.03
        assert np.median(np.abs(back.uvs[:, 1] - v_expected)) < 0.03

    def test_a_large_texture_is_made_2048_px(self):
        pytest.importorskip("PIL")
        mesh = self.textured(png(3000, 600))
        display = build_display_mesh(mesh, extract_room(mesh).frame, cap=3000)
        assert display.info["texture_px"][0] == 2048 and abs(display.info["texture_px"][1] - 410) <= 1
        assert read_back(display).texture != mesh.texture

    def test_without_pillow_the_image_is_kept_as_it_is(self, monkeypatch):
        monkeypatch.setattr(dm, "_pil", lambda: None)
        image = png(3000, 10)
        mesh = self.textured(image)
        display = build_display_mesh(mesh, extract_room(mesh).frame, cap=3000)
        assert display.info["textured"] is True and read_back(display).texture == image

    def test_without_pillow_a_huge_image_is_left_out(self, monkeypatch):
        monkeypatch.setattr(dm, "_pil", lambda: None)
        monkeypatch.setattr(dm, "MAX_TEXTURE_BYTES", 10)
        mesh = self.textured(png(64, 64))
        display = build_display_mesh(mesh, extract_room(mesh).frame, cap=3000)
        assert display.info["textured"] is False and read_back(display).texture is None
        assert display.info["notes"]

    def test_an_image_that_is_not_png_or_jpeg_leaves_the_room_read(self):
        mesh = self.textured(b"GIF89a not an image")
        assert mesh.texture is None
        assert extract_room(mesh).shell["room"]["width"] == pytest.approx(ROOM["width"], abs=0.1)


def test_write_glb_is_read_back_by_the_scan_reader():
    vertices, faces = box(0, 2, 0, 1, 0, 3)
    glb = write_glb(vertices, faces, colours=np.ones((8, 3)) * 0.5)
    back = parse_glb(glb, "box.glb")
    assert back.vertices == pytest.approx(vertices.astype(np.float32))
    assert len(back.faces) == 12 and back.colors == pytest.approx(np.full((8, 3), 0.5))
