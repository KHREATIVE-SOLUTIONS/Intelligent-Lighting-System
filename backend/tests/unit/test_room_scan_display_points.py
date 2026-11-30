"""A point cloud's display copy, drawn as points (display_mesh.py, slice 39).

Voxel decimation to the cap, colours kept through it, the points standing in
the frame the shell was read in, and the GLB a mode 0 (POINTS) primitive. A
mesh's copy is what it was.
"""

import json
import struct
import time

import numpy as np
import pytest

from app.services.room_scan import display_mesh as dm
from app.services.room_scan.display_mesh import build_display_mesh, decimate_points, write_glb
from app.services.room_scan.extract import extract_room
from app.services.room_scan.gltf import parse_glb
from app.services.room_scan.mesh import parse_obj, parse_ply
from tests.unit.room_scan_meshes import (
    ROOM, STAGE, as_scanned, gltf_scene, room_mesh, sample_surface, write_glb as scene_glb, write_obj, write_ply,
)
from tests.unit.test_room_scan_display_mesh import coloured_ply, with_looks


def glb_json(glb: bytes) -> dict:
    """The JSON chunk of a GLB, as written."""
    length, kind = struct.unpack_from("<II", glb, 12)
    assert kind == 0x4E4F534A
    return json.loads(glb[20:20 + length])


def cloud(count=60_000, seed=7):
    vertices, faces = room_mesh()
    return sample_surface(vertices, faces, count, seed=seed)


# --- decimation ------------------------------------------------------------


class TestDecimatePoints:

    def test_a_dense_cloud_comes_under_the_cap_and_keeps_its_shape(self):
        points = cloud(60_000)
        out, colours = decimate_points(points, cap=5000)
        assert 1000 < len(out) <= 5000 and colours is None
        assert out.min(axis=0) == pytest.approx(points.min(axis=0), abs=0.35)
        assert out.max(axis=0) == pytest.approx(points.max(axis=0), abs=0.35)

    def test_a_cloud_under_the_cap_is_left_as_it_is(self):
        points = cloud(4000)
        out, _ = decimate_points(points, cap=5000)
        assert np.array_equal(out, points)

    def test_unreadable_points_are_dropped(self):
        points = np.vstack([cloud(100), [[np.nan, 0.0, 0.0], [np.inf, 1.0, 1.0]]])
        out, colours = decimate_points(points, np.ones((102, 3)), cap=5000)
        assert len(out) == 100 and len(colours) == 100 and np.isfinite(out).all()

    def test_the_default_cap_is_300k_and_two_million_points_take_seconds(self):
        assert dm.MAX_DISPLAY_POINTS == 300_000
        points = cloud(2_000_000, seed=3)
        started = time.perf_counter()
        out, _ = decimate_points(points)
        took = time.perf_counter() - started
        assert 100_000 < len(out) <= 300_000
        assert took < 10.0, f"2M points took {took:.1f} s"

    def test_colours_are_averaged_per_cube(self):
        points = cloud(40_000)
        colours = np.where((points[:, 1] < 0.01)[:, None], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]).astype(np.float32)
        out, kept = decimate_points(points, colours, cap=3000)
        assert kept is not None and len(kept) == len(out)
        assert kept[out[:, 1] < 0.01][:, 0].mean() > 0.8
        assert kept[out[:, 1] > ROOM["height"] - 0.1][:, 2].mean() > 0.95


# --- the copy -----------------------------------------------------------------


class TestPointsCopy:

    def test_the_points_land_where_the_shell_does(self):
        """Turned 25 degrees, moved, Z-up and in centimetres: the points come back to the shell's room."""
        points = cloud(60_000)
        scanned = as_scanned(points, 25.0, offset=(2.0, 0.5, -3.0), up="z", units_per_metre=100.0)
        mesh = parse_ply(write_ply(scanned), "cloud.ply")
        found = extract_room(mesh)
        display = build_display_mesh(mesh, found.frame, point_cap=20_000)
        back = parse_glb(display.glb, "room.glb").vertices
        assert len(back) <= 20_000

        # Exactly the shell's transform: the same as RoomFrame.apply of the file's own points.
        direct = found.frame.apply(mesh.vertices)
        assert back.min(axis=0) == pytest.approx(direct.min(axis=0), abs=0.15)
        assert back.max(axis=0) == pytest.approx(direct.max(axis=0), abs=0.15)
        room = found.shell["room"]
        assert back.min(axis=0)[[0, 2]] == pytest.approx([-room["width"] / 2, -room["depth"] / 2], abs=0.2)
        assert back.max(axis=0)[[0, 2]] == pytest.approx([room["width"] / 2, room["depth"] / 2], abs=0.2)
        # The stage's top stands where the shell's stage is: upstage, at -Z.
        stage = found.shell["risers"][0]
        # (Away from the walls: a wall has points at the stage's height too.)
        inside = (np.abs(back[:, 0]) < room["width"] / 2 - 0.3) & (np.abs(back[:, 2]) < room["depth"] / 2 - 0.3)
        top = back[inside & (np.abs(back[:, 1] - STAGE["height"]) < 0.03)]
        assert len(top) > 20
        assert top[:, 2].mean() == pytest.approx(stage["center_z"], abs=0.3) and stage["center_z"] < 0

    def test_the_glb_is_one_points_primitive_with_its_summary(self):
        mesh = parse_ply(write_ply(cloud(30_000)), "cloud.ply")
        display = build_display_mesh(mesh, extract_room(mesh).frame, point_cap=8000)
        doc = glb_json(display.glb)
        [primitive] = doc["meshes"][0]["primitives"]
        assert primitive["mode"] == 0 and "indices" not in primitive
        assert set(primitive["attributes"]) == {"POSITION"}
        info = display.info
        assert info["kind"] == "points" and info["triangles"] == 0 and info["colours"] is False
        assert info["points"] == doc["accessors"][primitive["attributes"]["POSITION"]]["count"] <= 8000
        assert info["source_points"] == 30_000 and info["decimated"] is True
        assert info["bytes"] == len(display.glb) and len(info["stamp"]) == 12 and info["file"] == "cloud.ply"

    def test_ply_colours_are_kept(self):
        points = cloud(30_000)
        rgb = np.where((points[:, 1] < 0.01)[:, None], [255, 0, 0], [0, 0, 255]).astype(np.uint8)
        mesh = parse_ply(coloured_ply(points, [], rgb), "cloud.ply")
        assert mesh.is_point_cloud and mesh.colors is not None
        display = build_display_mesh(mesh, extract_room(mesh).frame, point_cap=5000)
        assert display.info["colours"] is True
        assert "COLOR_0" in glb_json(display.glb)["meshes"][0]["primitives"][0]["attributes"]
        back = parse_glb(display.glb, "room.glb")
        assert back.colors is not None and len(back.colors) == len(back.vertices)
        assert back.colors[back.vertices[:, 1] < 0.01][:, 0].mean() > 0.8
        assert back.colors[back.vertices[:, 1] > ROOM["height"] - 0.1][:, 2].mean() > 0.95

    def test_a_glb_of_points_keeps_its_colour_0(self):
        points = cloud(9000)
        colours = np.where((points[:, 1] < 0.01)[:, None], [0.0, 1.0, 0.0], [1.0, 1.0, 1.0])
        # Each "triangle" is three points in turn: a points primitive of the 9000, with no index list.
        doc, data = gltf_scene([(points, np.arange(9000).reshape(-1, 3), {})], indexed=False, mode=0)
        doc, data = with_looks(doc, data, colours=colours)
        mesh = parse_glb(scene_glb(doc, data), "cloud.glb")
        assert mesh.is_point_cloud and mesh.colors is not None
        display = build_display_mesh(mesh, extract_room(mesh).frame)
        assert display.info["kind"] == "points" and display.info["colours"] is True
        assert display.info["decimated"] is False and display.info["points"] == 9000
        back = parse_glb(display.glb, "room.glb")
        assert back.colors[back.vertices[:, 1] < 0.01][:, 1].mean() > 0.9

    def test_an_obj_of_points_alone_is_points_too(self):
        points = cloud(6000)
        content = ("\n".join(f"v {x:.5f} {y:.5f} {z:.5f}" for x, y, z in points) + "\n").encode()
        mesh = parse_obj(content, "cloud.obj")
        assert mesh.is_point_cloud
        display = build_display_mesh(mesh, extract_room(mesh).frame)
        assert display.info["kind"] == "points" and display.info["colours"] is False


# --- a mesh is what it was ------------------------------------------------------


def test_a_mesh_copy_is_still_triangles_with_no_kind():
    vertices, faces = room_mesh()
    mesh = parse_obj(write_obj(vertices, faces), "club.obj")
    display = build_display_mesh(mesh, extract_room(mesh).frame)
    [primitive] = glb_json(display.glb)["meshes"][0]["primitives"]
    assert "mode" not in primitive and "indices" in primitive
    assert "kind" not in display.info and "points" not in display.info
    assert display.info["triangles"] == len(faces)


def test_write_glb_points_are_read_back_by_the_scan_reader():
    points = cloud(500)
    glb = write_glb(points, None, colours=np.full((500, 3), 0.25))
    back = parse_glb(glb, "points.glb")
    assert back.is_point_cloud and back.vertices == pytest.approx(points.astype(np.float32))
    assert back.colors == pytest.approx(np.full((500, 3), 0.25))
