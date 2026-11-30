"""
The scanned room as it looks, for the 3D view
=============================================

When a scan is applied the room is read out of it as scenery shapes (extract.py).
This keeps a second thing beside that: a display copy of the scan's own mesh,
so the 3D view can draw the room as it actually looks (docs/ROOM_SCAN.md, "What
slice 38 built").

- **In the room's frame.** The mesh is put through the exact transform the
  shell was read with (`RoomFrame`): metres, Y up, the floor at 0, centred on
  the room, upstage -Z. A wall of the mesh stands where the shell's wall does.
- **At most `MAX_DISPLAY_TRIANGLES` triangles**, by vertex clustering: the
  space is cut into cubes, every vertex in a cube becomes one at their mean,
  and the triangles that no longer have three corners are dropped. The cube
  grows until the mesh is under the cap. A textured mesh also keeps vertices
  far apart in the texture apart, so a seam is not smeared across.
- **Per-vertex colour** where the file has it (PLY colours, glTF COLOR_0), and
  for a glTF with one base-colour image, its UVs and the image (no wider or
  taller than `MAX_TEXTURE_PX` where Pillow is installed; kept as it is under
  `MAX_TEXTURE_BYTES` where it is not).
- **Written as a one-primitive GLB**, which the browser's GLTFLoader reads and
  any glTF viewer opens.

A point cloud (slice 39, "What slice 39 built") has no surface, so its copy is
points: put through the same frame, thinned on a voxel grid to at most
`MAX_DISPLAY_POINTS` (every point in a cube becomes one at their mean, its
colour the mean of theirs), and written as a GLB whose one primitive is mode 0
(POINTS) with no indices. Its summary says `"kind": "points"`; a mesh's summary
carries no kind, as it did before.

Scenery only: nothing here touches a fixture or DMX. numpy and the standard
library; Pillow only where it is already installed.
"""

import hashlib
import io
import json
import struct
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

import numpy as np

from .extract import RoomFrame
from .mesh import ScanMesh

MAX_DISPLAY_TRIANGLES = 150_000
MAX_DISPLAY_POINTS = 300_000
# A point cloud's display copy is marked so in its summary (`info["kind"]`).
KIND_POINTS = "points"
MAX_TEXTURE_PX = 2048
# Without Pillow an image cannot be made smaller; past this it is left out.
MAX_TEXTURE_BYTES = 16 * 1024 * 1024
# Each growth of the clustering cube; and how many tries before the mesh is thinned by lot.
_GROW = 1.3
_MAX_ROUNDS = 40
# A texture coordinate bucket at the first cube size: 1/64 of the image, grown with the cube.
_UV_BUCKET = 1.0 / 64.0


@dataclass
class DisplayMesh:
    glb: bytes
    info: Dict[str, Any]


# ---------------------------------------------------------------------------
# Decimation
# ---------------------------------------------------------------------------

def _compact(positions, faces, colours, uvs):
    """Only the points a triangle uses, renumbered."""
    used, inverse = np.unique(faces.reshape(-1), return_inverse=True)
    faces = inverse.reshape(-1, 3).astype(np.int64)
    return (
        positions[used], faces,
        colours[used] if colours is not None else None,
        uvs[used] if uvs is not None else None,
    )


def _clean_faces(faces: np.ndarray) -> np.ndarray:
    """Triangles with three different corners, each once (the first of any two the same, as wound)."""
    keep = (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 0] != faces[:, 2])
    faces = faces[keep]
    if not len(faces):
        return faces
    _, first = np.unique(np.sort(faces, axis=1), axis=0, return_index=True)
    return faces[np.sort(first)]


def _cluster(positions, faces, colours, uvs, cell: float, uv_cell: float):
    """One round of vertex clustering at this cube size."""
    keys = np.floor((positions - positions.min(axis=0)) / cell).astype(np.int64)
    if uvs is not None:
        keys = np.concatenate([keys, np.floor(uvs / uv_cell).astype(np.int64)], axis=1)
    _, label, counts = np.unique(keys, axis=0, return_inverse=True, return_counts=True)
    label = label.reshape(-1)
    n = len(counts)

    def mean(values: np.ndarray) -> np.ndarray:
        out = np.zeros((n, values.shape[1]), dtype=np.float64)
        np.add.at(out, label, values)
        return out / counts[:, None]

    return (
        mean(positions), _clean_faces(label[faces]),
        mean(colours).astype(np.float32) if colours is not None else None,
        mean(uvs).astype(np.float32) if uvs is not None else None,
    )


def decimate(
    positions: np.ndarray, faces: np.ndarray, colours: Optional[np.ndarray] = None,
    uvs: Optional[np.ndarray] = None, cap: Optional[int] = None,
) -> Tuple[np.ndarray, np.ndarray, Optional[np.ndarray], Optional[np.ndarray]]:
    """(positions, faces, colours, uvs) with at most `cap` triangles. Pure."""
    cap = MAX_DISPLAY_TRIANGLES if cap is None else cap
    positions = np.asarray(positions, dtype=np.float64)
    faces = np.asarray(faces, dtype=np.int64).reshape(-1, 3)
    finite = np.isfinite(positions).all(axis=1)
    faces = faces[finite[faces].all(axis=1)]
    if not len(faces):
        return positions[:0], faces, None if colours is None else colours[:0], None if uvs is None else uvs[:0]
    positions, faces, colours, uvs = _compact(positions, faces, colours, uvs)
    if len(faces) <= cap:
        return positions, _clean_faces(faces), colours, uvs

    a = positions[faces[:, 0]]
    area = float(np.linalg.norm(np.cross(positions[faces[:, 1]] - a, positions[faces[:, 2]] - a), axis=1).sum()) / 2.0
    extent = float(np.max(positions.max(axis=0) - positions.min(axis=0)))
    # About two triangles to a cube face of surface.
    cell = max(np.sqrt(2.0 * max(area, 1e-9) / cap), extent * 1e-6, 1e-9)
    uv_cell = _UV_BUCKET
    for _ in range(_MAX_ROUNDS):
        out = _cluster(positions, faces, colours, uvs, cell, uv_cell)
        if len(out[1]) <= cap:
            return out
        cell *= _GROW
        uv_cell *= _GROW
    # Not reached for any mesh of a room; thinned by lot so the cap always holds.
    p, f, c, u = out
    keep = np.sort(np.random.default_rng(0).choice(len(f), cap, replace=False))
    return _compact(p, f[keep], c, u)


def _voxel_labels(positions: np.ndarray, cell: float) -> Tuple[np.ndarray, int]:
    """(the cube each point is in, numbered from 0; how many cubes have a point) at this cube size."""
    keys = np.floor((positions - positions.min(axis=0)) / cell).astype(np.int64)
    dims = [int(d) for d in keys.max(axis=0) + 1]
    if dims[0] * dims[1] * dims[2] < 2 ** 62:
        # One whole number per cube: a 1-D sort, several times quicker than sorting rows.
        packed = keys[:, 0] + dims[0] * (keys[:, 1] + dims[1] * keys[:, 2])
        _, label = np.unique(packed, return_inverse=True)
    else:
        _, label = np.unique(keys, axis=0, return_inverse=True)
    label = label.reshape(-1)
    return label, int(label.max()) + 1 if len(label) else 0


def decimate_points(
    positions: np.ndarray, colours: Optional[np.ndarray] = None, cap: Optional[int] = None,
) -> Tuple[np.ndarray, Optional[np.ndarray]]:
    """(positions, colours) with at most `cap` points, on a voxel grid. Pure.

    Every point in a cube becomes one at their mean, with the mean of their colours.
    The cube starts at the size that would leave about `cap` on the bounding box's
    walls and grows from the count each round gives, so a room takes two or three.
    """
    cap = MAX_DISPLAY_POINTS if cap is None else cap
    positions = np.asarray(positions, dtype=np.float64).reshape(-1, 3)
    finite = np.isfinite(positions).all(axis=1)
    positions = positions[finite]
    if colours is not None:
        colours = np.asarray(colours, dtype=np.float32).reshape(-1, 3)[finite]
    if len(positions) <= cap:
        return positions, colours

    extent = np.maximum(positions.max(axis=0) - positions.min(axis=0), 1e-6)
    walls = 2.0 * float(extent[0] * extent[1] + extent[0] * extent[2] + extent[1] * extent[2])
    cell = max(np.sqrt(walls / cap), float(extent.max()) * 1e-6)
    for _ in range(_MAX_ROUNDS):
        label, n = _voxel_labels(positions, cell)
        if n <= cap:
            counts = np.bincount(label, minlength=n).astype(np.float64)

            def mean(values: np.ndarray) -> np.ndarray:
                return np.stack([np.bincount(label, weights=values[:, i], minlength=n) for i in range(3)], axis=1) / counts[:, None]

            return mean(positions), mean(colours).astype(np.float32) if colours is not None else None
        # A surface's count goes with 1 / cube^2: grow by that, and by a little more so it does not stall.
        cell *= max(float(np.sqrt(n / cap)), 1.0) * 1.05
    # Not reached for any scan of a room; thinned by lot so the cap always holds.
    keep = np.sort(np.random.default_rng(0).choice(len(positions), cap, replace=False))
    return positions[keep], colours[keep] if colours is not None else None


# ---------------------------------------------------------------------------
# The texture
# ---------------------------------------------------------------------------

def _pil():
    """Pillow's Image module, or None where Pillow is not installed. Its own function, so tests can take it away."""
    try:
        from PIL import Image
    except ImportError:
        return None
    return Image


def fit_texture(data: bytes, mime: str) -> Tuple[Optional[bytes], Optional[str], Optional[Tuple[int, int]], str]:
    """(image, MIME type, (width, height) where known, a note) with the image no larger than MAX_TEXTURE_PX."""
    image_module = _pil()
    if image_module is None:
        if len(data) > MAX_TEXTURE_BYTES:
            return None, None, None, "The texture is too large to keep without Pillow; the room is drawn without it."
        return data, mime, None, ""
    try:
        image = image_module.open(io.BytesIO(data))
        image.load()
    except Exception:  # noqa: BLE001 - any image Pillow cannot read is left out, never the room
        return None, None, None, "The texture could not be read; the room is drawn without it."
    size = image.size
    if max(size) <= MAX_TEXTURE_PX:
        return data, mime, (int(size[0]), int(size[1])), ""
    image.thumbnail((MAX_TEXTURE_PX, MAX_TEXTURE_PX))
    out = io.BytesIO()
    if image.mode in ("RGBA", "LA", "P") and mime == "image/png":
        image.save(out, format="PNG", optimize=True)
        mime = "image/png"
    else:
        image.convert("RGB").save(out, format="JPEG", quality=85)
        mime = "image/jpeg"
    return out.getvalue(), mime, (int(image.size[0]), int(image.size[1])), (
        f"The texture was made {image.size[0]} x {image.size[1]} px from {size[0]} x {size[1]}."
    )


# ---------------------------------------------------------------------------
# GLB
# ---------------------------------------------------------------------------

def _pad(data: bytes, fill: bytes = b"\x00") -> bytes:
    return data + fill * ((4 - len(data) % 4) % 4)


def write_glb(
    positions: np.ndarray, faces: Optional[np.ndarray], colours: Optional[np.ndarray] = None,
    uvs: Optional[np.ndarray] = None, texture: Optional[bytes] = None, texture_mime: Optional[str] = None,
) -> bytes:
    """One mesh, one primitive, one unlit material: a GLB any glTF reader opens.

    `faces` None writes the points alone: the primitive is mode 0 (POINTS) with no indices.
    """
    blobs = []
    views = []
    accessors = []

    def add(data: bytes, target: Optional[int] = None) -> int:
        offset = sum(len(b) for b in blobs)
        view: Dict[str, Any] = {"buffer": 0, "byteOffset": offset, "byteLength": len(data)}
        if target is not None:
            view["target"] = target
        blobs.append(_pad(data))
        views.append(view)
        return len(views) - 1

    def accessor(array: np.ndarray, kind: str, component: int, target: int, bounds: bool = False) -> int:
        entry: Dict[str, Any] = {
            "bufferView": add(array.tobytes(), target), "componentType": component,
            "count": int(len(array)), "type": kind,
        }
        if bounds:
            entry["min"] = [float(v) for v in array.min(axis=0)]
            entry["max"] = [float(v) for v in array.max(axis=0)]
        accessors.append(entry)
        return len(accessors) - 1

    attributes = {"POSITION": accessor(positions.astype("<f4"), "VEC3", 5126, 34962, bounds=True)}
    if colours is not None:
        attributes["COLOR_0"] = accessor(np.clip(colours, 0, 1).astype("<f4"), "VEC3", 5126, 34962)
    pbr: Dict[str, Any] = {"metallicFactor": 0.0, "roughnessFactor": 1.0}
    doc: Dict[str, Any] = {"asset": {"version": "2.0", "generator": "Intelligent Lighting System room scan"}}
    if uvs is not None and texture is not None:
        attributes["TEXCOORD_0"] = accessor(uvs.astype("<f4"), "VEC2", 5126, 34962)
        doc["images"] = [{"bufferView": add(texture), "mimeType": texture_mime or "image/png"}]
        doc["samplers"] = [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}]
        doc["textures"] = [{"sampler": 0, "source": 0}]
        pbr["baseColorTexture"] = {"index": 0}
    if faces is None:
        primitive: Dict[str, Any] = {"attributes": attributes, "material": 0, "mode": 0}
    else:
        indices = accessor(faces.reshape(-1).astype("<u4"), "SCALAR", 5125, 34963)
        primitive = {"attributes": attributes, "indices": indices, "material": 0}

    doc.update({
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": "scanned-room"}],
        "meshes": [{"name": "scanned-room", "primitives": [primitive]}],
        "materials": [{
            "name": "scanned-room", "pbrMetallicRoughness": pbr, "doubleSided": True,
            "extensions": {"KHR_materials_unlit": {}},
        }],
        "extensionsUsed": ["KHR_materials_unlit"],
        "accessors": accessors,
        "bufferViews": views,
    })
    binary = b"".join(blobs)
    doc["buffers"] = [{"byteLength": len(binary)}]
    text = _pad(json.dumps(doc, separators=(",", ":")).encode("utf-8"), b" ")
    total = 12 + 8 + len(text) + 8 + len(binary)
    return b"".join([
        struct.pack("<4sII", b"glTF", 2, total),
        struct.pack("<II", len(text), 0x4E4F534A), text,
        struct.pack("<II", len(binary), 0x004E4942), binary,
    ])


# ---------------------------------------------------------------------------
# The whole of it
# ---------------------------------------------------------------------------

def build_display_points(mesh: ScanMesh, frame: RoomFrame, cap: Optional[int] = None) -> Optional[DisplayMesh]:
    """A point cloud's display copy: its points in the room's frame, at most `cap` of them (slice 39)."""
    cap = MAX_DISPLAY_POINTS if cap is None else cap
    positions, colours = decimate_points(frame.apply(mesh.vertices), mesh.colors, cap)
    if not len(positions):
        return None
    source_points = int(len(mesh.vertices))
    glb = write_glb(positions, None, colours)
    info = {
        "stamp": hashlib.sha1(glb).hexdigest()[:12],
        "kind": KIND_POINTS,
        "triangles": 0,
        "points": int(len(positions)),
        "vertices": int(len(positions)),
        "source_points": source_points,
        "decimated": int(len(positions)) < source_points,
        "colours": colours is not None,
        "textured": False,
        "texture_px": None,
        "bytes": len(glb),
        "file": mesh.source_file,
        "format": mesh.format,
        "notes": [],
    }
    return DisplayMesh(glb=glb, info=info)


def build_display_mesh(
    mesh: ScanMesh, frame: Optional[RoomFrame], cap: Optional[int] = None, point_cap: Optional[int] = None,
) -> Optional[DisplayMesh]:
    """The display copy of a scan read into a room with this frame, or None (no frame, nothing left).

    A point cloud's copy is points (build_display_points). `cap` defaults to
    MAX_DISPLAY_TRIANGLES and `point_cap` to MAX_DISPLAY_POINTS as they stand when called.
    """
    if frame is None:
        return None
    if mesh.is_point_cloud:
        return build_display_points(mesh, frame, point_cap)
    cap = MAX_DISPLAY_TRIANGLES if cap is None else cap
    positions = frame.apply(mesh.vertices)
    source_triangles = int(len(mesh.faces))
    colours = mesh.colors
    textured = mesh.texture is not None and mesh.uvs is not None
    uvs = mesh.uvs if textured else None
    positions, faces, colours, uvs = decimate(positions, mesh.faces, colours, uvs, cap)
    if not len(faces):
        return None

    notes = []
    texture = mime = None
    texture_px = None
    if uvs is not None:
        texture, mime, texture_px, note = fit_texture(mesh.texture, mesh.texture_mime or "image/png")
        if note:
            notes.append(note)
        if texture is None:
            uvs = None
    glb = write_glb(positions, faces, colours, uvs, texture, mime)
    info = {
        "stamp": hashlib.sha1(glb).hexdigest()[:12],
        "triangles": int(len(faces)),
        "vertices": int(len(positions)),
        "source_triangles": source_triangles,
        "decimated": int(len(faces)) < source_triangles,
        "colours": colours is not None,
        "textured": texture is not None,
        "texture_px": list(texture_px) if texture_px else None,
        "bytes": len(glb),
        "file": mesh.source_file,
        "format": mesh.format,
        "notes": notes,
    }
    return DisplayMesh(glb=glb, info=info)
