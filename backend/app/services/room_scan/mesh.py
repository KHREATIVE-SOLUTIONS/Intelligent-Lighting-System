"""
Scan Meshes
===========

Reads what a phone scanning app exports into one shape: points, the triangles
between them where the file has any, and whatever the file itself says about
its axes and units.

    OBJ    text; `v` and `f` lines. Polygons are cut into triangles. From a
           zip, or sent loose with its .mtl and image (slice 41), its .mtl's
           one texture (with the `vt` coordinates) or Kd colours are kept for
           the display copy (slice 40).
    PLY    ASCII, binary little-endian and binary big-endian. A PLY with no
           faces is a point cloud and is read as one.

USD and RoomPlan are in usd.py, binary USD in usdc.py. Everything is numpy and the standard library:
no mesh library is needed for the little that is read here.

Nothing is turned, scaled or moved in this module. The file's own axes and
units are kept, and extract.py decides what they are.
"""

import posixpath
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

# A phone scan of a large room is a few million points. Past this the file is
# not a room scan, and the arrays would not fit beside a running show.
MAX_VERTICES = 20_000_000
MAX_FACES = 40_000_000

# The largest file the upload route takes. A zip may not unpack to more than
# this either (bundle.py): what is in it is held to the limit a file sent on
# its own would be.
MAX_UPLOAD_BYTES = 200 * 1024 * 1024


class RoomScanError(ValueError):
    """The file cannot be read as a room scan. The message is for the operator."""


class AmbiguousFile(RoomScanError):
    """A file a scan names is not where it points, and more than one file elsewhere has its name (slice 43).

    Nothing is guessed: the file is taken as missing. `ambiguity` is the clause
    that says so ("2 files in the zip are named 'wall.png' ..."), for a note.
    """

    def __init__(self, message: str, ambiguity: str):
        super().__init__(message)
        self.ambiguity = ambiguity


@dataclass
class ScanMesh:
    """A scan as read: the file's own axes and units."""

    vertices: np.ndarray                       # (N, 3) float64
    faces: Optional[np.ndarray] = None         # (M, 3) int64 triangles, or None for a point cloud
    normals: Optional[np.ndarray] = None       # (N, 3) per-vertex, where a point cloud carries them
    format: str = ""
    source_file: str = ""
    # What the file declares, where it declares anything. OBJ and PLY do not.
    up_axis: Optional[str] = None              # "y" or "z"
    metres_per_unit: Optional[float] = None
    notes: List[str] = field(default_factory=list)
    # Things the file names outright (RoomPlan's objects), for the report.
    objects: List[Dict[str, Any]] = field(default_factory=list)
    # How the scan looks, kept only for its display copy (display_mesh.py); the room is read without them.
    colors: Optional[np.ndarray] = None        # (N, 3) float32 linear 0..1, per vertex (PLY colours, glTF COLOR_0)
    uvs: Optional[np.ndarray] = None           # (N, 2) float32 glTF TEXCOORD_0, as the file has them
    texture: Optional[bytes] = None            # the one base-colour image those UVs go with (PNG or JPEG)
    texture_mime: Optional[str] = None

    @property
    def is_point_cloud(self) -> bool:
        return self.faces is None or len(self.faces) == 0


def _checked(mesh: ScanMesh) -> ScanMesh:
    """The mesh with unusable rows dropped, or an error if nothing is left."""
    vertices = np.asarray(mesh.vertices, dtype=np.float64).reshape(-1, 3)
    if len(vertices) > MAX_VERTICES:
        raise RoomScanError(
            f"The scan has {len(vertices):,} points; the most this reads is {MAX_VERTICES:,}. "
            "Export it at a lower detail."
        )
    finite = np.isfinite(vertices).all(axis=1)
    faces = mesh.faces
    if faces is not None and len(faces):
        faces = np.asarray(faces, dtype=np.int64).reshape(-1, 3)
        if len(faces) > MAX_FACES:
            raise RoomScanError(
                f"The scan has {len(faces):,} triangles; the most this reads is {MAX_FACES:,}. "
                "Export it at a lower detail."
            )
        in_range = ((faces >= 0) & (faces < len(vertices))).all(axis=1)
        usable = in_range.copy()
        usable[in_range] = finite[faces[in_range]].all(axis=1)
        dropped = int(len(faces) - usable.sum())
        if dropped:
            mesh.notes.append(f"{dropped} triangles pointed at missing or unreadable points and were left out.")
        faces = faces[usable]
        if not len(faces):
            faces = None
    else:
        faces = None

    # Colours and UVs are kept only where there is one for every point.
    if mesh.colors is not None and len(mesh.colors) != len(vertices):
        mesh.colors = None
    if mesh.uvs is not None and len(mesh.uvs) != len(vertices):
        mesh.uvs = None
    if mesh.uvs is None:
        mesh.texture = mesh.texture_mime = None

    if faces is None:
        # A point cloud: only the readable points count.
        if mesh.normals is not None and len(mesh.normals) == len(vertices):
            mesh.normals = np.asarray(mesh.normals, dtype=np.float64)[finite]
        else:
            mesh.normals = None
        if mesh.colors is not None:
            mesh.colors = mesh.colors[finite]
        if mesh.uvs is not None:
            mesh.uvs = mesh.uvs[finite]
        vertices = vertices[finite]
    elif mesh.normals is not None and len(mesh.normals) != len(vertices):
        mesh.normals = None

    if len(vertices) < 3:
        raise RoomScanError("The file holds no usable points: there is no room in it to read.")
    mesh.vertices = vertices
    mesh.faces = faces
    return mesh


def fan(indices: List[int]) -> List[Tuple[int, int, int]]:
    """A polygon as triangles round its first corner."""
    return [(indices[0], indices[i], indices[i + 1]) for i in range(1, len(indices) - 1)]


# ---------------------------------------------------------------------------
# OBJ
# ---------------------------------------------------------------------------

def _keyword(line: bytes, word: bytes) -> Optional[str]:
    """The rest of an OBJ or MTL line that starts with `word`, or None. Names may hold spaces."""
    if not line.startswith(word) or line[len(word):len(word) + 1] not in (b" ", b"\t"):
        return None
    return line[len(word):].strip().decode("utf-8", errors="replace")


# map_Kd options and how many values each takes at most (-imfchan's is a letter, the rest numbers or on/off).
_MAP_OPTIONS = {"-blendu": 1, "-blendv": 1, "-bm": 1, "-boost": 1, "-cc": 1, "-clamp": 1, "-imfchan": 1,
                "-mm": 2, "-o": 3, "-s": 3, "-t": 3, "-texres": 1, "-type": 1}


def _map_file(rest: str) -> str:
    """The file a `map_Kd` line names, its options left off."""
    words = rest.split()
    while words and words[0].lower() in _MAP_OPTIONS:
        most = _MAP_OPTIONS[words.pop(0).lower()]
        taken = 0
        while words and taken < most and len(words) > 1:
            word = words[0]
            try:
                float(word)
            except ValueError:
                if word.lower() not in ("on", "off") and not (taken == 0 and len(word) == 1):
                    break
            words.pop(0)
            taken += 1
    return " ".join(words)


@dataclass
class _Material:
    kd: Optional[Tuple[float, float, float]] = None
    map_kd: Optional[str] = None                  # as the .mtl writes it


def parse_mtl(text: str) -> Dict[str, _Material]:
    """A .mtl's materials by name: their Kd colour and map_Kd file, where they have them."""
    materials: Dict[str, _Material] = {}
    current: Optional[_Material] = None
    for raw in text.splitlines():
        line = raw.strip().encode("utf-8")
        name = _keyword(line, b"newmtl")
        if name is not None:
            current = materials.setdefault(name, _Material())
            continue
        if current is None:
            continue
        kd = _keyword(line, b"Kd")
        if kd is not None:
            try:
                values = [float(v) for v in kd.split()[:3]]
            except ValueError:
                continue
            if len(values) == 1:
                values *= 3
            if len(values) == 3:
                current.kd = (values[0], values[1], values[2])
            continue
        texture = _keyword(line, b"map_Kd")
        if texture is not None and _map_file(texture):
            current.map_kd = _map_file(texture)
    return materials


def image_mime(data: bytes) -> Optional[str]:
    """PNG or JPEG by its first bytes, the two a glTF may carry; None for anything else."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    return None


def _fetch(resolve: Callable[[str], bytes], path: str, folder: str = "") -> Optional[bytes]:
    """A file an OBJ or its .mtl names, or None: at that path from `folder`, then by its name alone there.

    A zip's resolver also has `nearby`, which looks only there. Where it does, both
    places are tried with it first, and only then is the zip asked for the name
    anywhere in it (slice 43), so a file beside the .mtl is never passed over for
    one elsewhere. A name held by several files there raises AmbiguousFile.
    """
    path = path.replace("\\", "/")
    tries = [posixpath.join(folder, path)]
    alone = posixpath.join(folder, posixpath.basename(path))
    if alone not in tries:
        tries.append(alone)
    nearby = getattr(resolve, "nearby", resolve)
    for attempt in tries:
        try:
            return nearby(attempt)
        except RoomScanError:
            continue
    if nearby is not resolve:
        try:
            return resolve(tries[0])
        except AmbiguousFile:
            raise
        except RoomScanError:
            return None
    return None


def _obj_looks(
    mesh: ScanMesh, resolve: Callable[[str], bytes], libraries: List[str], material_names: List[str],
    tri_materials: np.ndarray, tri_uvs: np.ndarray, texcoords: np.ndarray, inside: str = "in the zip",
) -> None:
    """The .mtl's texture (or flat Kd colours) onto the mesh read, for its display copy (slice 40).

    Never refuses the file: a .mtl or image that is missing or cannot be read is
    a note, and the mesh is as it would be without one. `inside` says where the
    files were looked for: "in the zip", or "among the files sent" (slice 41).
    """
    notes = mesh.notes
    materials: Dict[str, _Material] = {}
    homes: Dict[str, str] = {}                  # material name -> the folder its .mtl is in
    for library in libraries:
        try:
            data = _fetch(resolve, library)
        except AmbiguousFile as error:
            notes.append(
                f"The OBJ names '{library}', and {error.ambiguity}; the room is drawn without its colours."
            )
            continue
        if data is None:
            notes.append(f"The OBJ names '{library}', which is not {inside}; the room is drawn without its colours.")
            continue
        for name, material in parse_mtl(data.decode("utf-8", errors="replace")).items():
            materials.setdefault(name, material)
            homes.setdefault(name, posixpath.dirname(library.replace("\\", "/")))
    if not materials:
        return
    faces = mesh.faces
    if faces is None or not len(faces):
        return
    total = len(faces)

    # Triangles by the image they are drawn with: materials that share an image count together.
    def per_material(chosen: np.ndarray) -> np.ndarray:
        named = tri_materials[chosen]
        named = named[named >= 0]
        return np.bincount(named, minlength=len(material_names)) if len(named) \
            else np.zeros(len(material_names), dtype=np.int64)

    counts = per_material(np.ones(total, dtype=bool))
    # A triangle can show the image only where all three corners have a texture coordinate.
    mapped = per_material(((tri_uvs >= 0) & (tri_uvs < len(texcoords))).all(axis=1))
    by_image: Dict[Tuple[str, str], List[int]] = {}
    for index, name in enumerate(material_names):
        material = materials.get(name)
        if material is not None and material.map_kd and counts[index]:
            by_image.setdefault((homes[name], material.map_kd), []).append(index)

    if by_image:
        # A named texture that cannot be used leaves the plain mesh: no Kd tint stands in for it.
        ranked = sorted(by_image.items(), key=lambda item: (-int(mapped[item[1]].sum()), -int(counts[item[1]].sum())))
        (folder, file), chosen = ranked[0]
        covered = int(mapped[chosen].sum())
        if not covered:
            notes.append(
                f"The OBJ's triangles have no texture coordinates (`vt`) for '{file}'; the room is drawn without it."
            )
            return
        try:
            data = _fetch(resolve, file, folder)
        except AmbiguousFile as error:
            notes.append(f"The texture '{file}' the .mtl names is ambiguous: {error.ambiguity}; "
                         "the room is drawn without it.")
            return
        mime = image_mime(data) if data is not None else None
        if data is None:
            notes.append(f"The texture '{file}' the .mtl names is not {inside}; the room is drawn without it.")
            return
        if mime is None:
            notes.append(f"The texture '{file}' is not a PNG or JPEG image; the room is drawn without it.")
            return
        if len(ranked) > 1:
            notes.append(
                f"The OBJ has {len(ranked)} texture images; its display copy uses '{file}', "
                f"which covers {covered:,} of its {total:,} triangles. The others take one colour of it."
            )
        elif covered < total:
            notes.append(
                f"Only {covered:,} of the OBJ's {total:,} triangles are textured; "
                "the others take one colour of the texture."
            )
        _split_for_uvs(mesh, np.isin(tri_materials, chosen), tri_uvs, texcoords)
        mesh.texture, mesh.texture_mime = data, mime
        return

    # No texture to draw with: each material's Kd as a flat colour, where any is not plain white.
    tints = {}
    for index, name in enumerate(material_names):
        material = materials.get(name)
        if material is not None and material.kd is not None and counts[index]:
            tints[index] = np.clip(np.asarray(material.kd, dtype=np.float64), 0.0, 1.0)
    if not tints or all(np.allclose(colour, 1.0) for colour in tints.values()):
        return
    colours = np.ones((len(mesh.vertices), 3), dtype=np.float32)
    in_range = ((faces >= 0) & (faces < len(mesh.vertices))).all(axis=1)
    for index, colour in tints.items():
        corners = faces[in_range & (tri_materials == index)].reshape(-1)
        colours[corners] = srgb_to_linear(colour).astype(np.float32)
    mesh.colors = colours


def _split_for_uvs(mesh: ScanMesh, textured: np.ndarray, tri_uvs: np.ndarray, texcoords: np.ndarray) -> None:
    """One vertex for every (point, texture coordinate) a triangle corner uses, as glTF has them.

    OBJ numbers points and texture coordinates apart, so one point can have two
    coordinates where a seam of the image runs through it. Corners of triangles
    not drawn with the texture share one vertex per point, at (0, 0) of the image.
    A corner pointing at a missing point stays out of range, so _checked still drops its triangle.
    """
    faces = mesh.faces
    count = len(mesh.vertices)
    t = np.where(textured[:, None] & (tri_uvs >= 0) & (tri_uvs < len(texcoords)), tri_uvs, -1).reshape(-1)
    v = faces.reshape(-1)
    valid = (v >= 0) & (v < count)
    if not valid.any():
        return
    key =v[valid] * (len(texcoords) + 1) + (t[valid] + 1)
    unique, inverse = np.unique(key, return_inverse=True)
    points = unique // (len(texcoords) + 1)
    coord = unique % (len(texcoords) + 1) - 1
    new_faces = np.full(len(v), count + len(unique), dtype=np.int64)       # out of range of the new points too
    new_faces[valid] = inverse.reshape(-1)
    uvs = np.zeros((len(unique), 2), dtype=np.float32)
    has = coord >= 0
    # OBJ counts v up from the bottom of the image, glTF down from the top.
    uvs[has, 0] = texcoords[coord[has], 0]
    uvs[has, 1] = 1.0 - texcoords[coord[has], 1]
    mesh.vertices = np.asarray(mesh.vertices, dtype=np.float64)[points]
    mesh.faces = new_faces.reshape(-1, 3)
    mesh.uvs = uvs


def parse_obj(
    content: bytes, source_file: str = "", resolve: Optional[Callable[[str], bytes]] = None,
    inside: str = "in the zip",
) -> ScanMesh:
    """Wavefront OBJ: `v x y z` and `f a b c ...` (with or without /vt/vn).

    With `resolve` (how a zip, or the files sent with the OBJ, give the files
    beside it, bundle.py), the .mtl it names is read too, and its one texture or
    its Kd colours kept for the display copy (slice 40). Without it, or with no
    usable texture, the points and triangles are exactly as they are read
    without a .mtl. `inside` is where a missing file is said not to be.
    """
    vertices: List[Tuple[float, float, float]] = []
    texcoords: List[Tuple[float, float]] = []
    faces: List[Tuple[int, int, int]] = []
    tri_uvs: List[Tuple[int, int, int]] = []
    tri_materials: List[int] = []
    libraries: List[str] = []
    material_names: List[str] = []
    material_index: Dict[str, int] = {}
    current = -1
    bad_lines = 0
    # Texture coordinates and materials are gathered only where the .mtl beside the OBJ can be read.
    looks = resolve is not None
    for line in content.splitlines():
        if line.startswith(b"v "):
            parts = line.split()
            try:
                vertices.append((float(parts[1]), float(parts[2]), float(parts[3])))
            except (IndexError, ValueError):
                bad_lines += 1
        elif looks and line.startswith(b"vt "):
            parts = line.split()
            try:
                texcoords.append((float(parts[1]), float(parts[2]) if len(parts) > 2 else 0.0))
            except (IndexError, ValueError):
                texcoords.append((0.0, 0.0))     # kept, so the coordinates after it keep their numbers
        elif line.startswith(b"f "):
            parts = line.split()[1:]
            try:
                corners = []
                coords = []
                for part in parts:
                    pieces = part.split(b"/")
                    index = int(pieces[0])
                    # Counted from 1; a negative index counts back from the last point read.
                    corners.append(index - 1 if index > 0 else len(vertices) + index)
                    if not looks:
                        continue
                    if len(pieces) > 1 and pieces[1]:
                        tex = int(pieces[1])
                        coords.append(tex - 1 if tex > 0 else len(texcoords) + tex)
                    else:
                        coords.append(-1)
            except ValueError:
                bad_lines += 1
                continue
            if len(corners) >= 3:
                faces.extend(fan(corners))
                if looks:
                    tri_uvs.extend(fan(coords))
                    tri_materials.extend([current] * (len(corners) - 2))
        elif looks:
            name = _keyword(line, b"usemtl")
            if name is not None:
                current = material_index.setdefault(name, len(material_names))
                if current == len(material_names):
                    material_names.append(name)
                continue
            library = _keyword(line, b"mtllib")
            if library:
                libraries.append(library)

    if not vertices:
        raise RoomScanError("No `v` lines were found: this is not an OBJ mesh.")
    mesh = ScanMesh(
        vertices=np.array(vertices, dtype=np.float64),
        faces=np.array(faces, dtype=np.int64) if faces else None,
        format="obj",
        source_file=source_file,
    )
    if bad_lines:
        mesh.notes.append(f"{bad_lines} lines of the OBJ could not be read and were left out.")
    if resolve is not None and libraries and faces:
        _obj_looks(
            mesh, resolve, libraries, material_names,
            np.array(tri_materials, dtype=np.int64), np.array(tri_uvs, dtype=np.int64).reshape(-1, 3),
            np.array(texcoords, dtype=np.float64).reshape(-1, 2), inside,
        )
    return _checked(mesh)


# ---------------------------------------------------------------------------
# PLY
# ---------------------------------------------------------------------------

_PLY_TYPES = {
    "char": "i1", "int8": "i1", "uchar": "u1", "uint8": "u1",
    "short": "i2", "int16": "i2", "ushort": "u2", "uint16": "u2",
    "int": "i4", "int32": "i4", "uint": "u4", "uint32": "u4",
    "float": "f4", "float32": "f4", "double": "f8", "float64": "f8",
}


@dataclass
class _PlyProperty:
    name: str
    dtype: str                      # numpy code without byte order
    count_dtype: Optional[str] = None   # set for a list property


@dataclass
class _PlyElement:
    name: str
    count: int
    properties: List[_PlyProperty] = field(default_factory=list)

    @property
    def has_list(self) -> bool:
        return any(p.count_dtype for p in self.properties)


def _ply_header(content: bytes) -> Tuple[str, List[_PlyElement], int]:
    """(format, elements, offset of the first byte after the header)."""
    marker = content.find(b"end_header")
    if not content.startswith(b"ply") or marker < 0:
        raise RoomScanError("The PLY header is missing or cut short.")
    end = content.find(b"\n", marker)
    if end < 0:
        raise RoomScanError("The PLY ends at its header: it holds no points.")
    header = content[:marker].decode("ascii", errors="replace")

    fmt = ""
    elements: List[_PlyElement] = []
    for raw in header.splitlines()[1:]:
        words = raw.split()
        if not words or words[0] in ("comment", "obj_info"):
            continue
        if words[0] == "format" and len(words) >= 2:
            fmt = words[1]
        elif words[0] == "element" and len(words) >= 3:
            try:
                elements.append(_PlyElement(words[1], int(words[2])))
            except ValueError:
                raise RoomScanError(f"The PLY header has an element count that is not a number: '{raw.strip()}'.")
        elif words[0] == "property" and elements:
            try:
                if words[1] == "list":
                    elements[-1].properties.append(
                        _PlyProperty(words[4], _PLY_TYPES[words[3]], _PLY_TYPES[words[2]])
                    )
                else:
                    elements[-1].properties.append(_PlyProperty(words[2], _PLY_TYPES[words[1]]))
            except (IndexError, KeyError):
                raise RoomScanError(f"The PLY header has a property this cannot read: '{raw.strip()}'.")

    if fmt not in ("ascii", "binary_little_endian", "binary_big_endian"):
        raise RoomScanError(f"The PLY says its format is '{fmt or 'nothing'}', which this cannot read.")
    return fmt, elements, end + 1


def _vertex_columns(element: _PlyElement, table: np.ndarray) -> Tuple[np.ndarray, Optional[np.ndarray]]:
    """(positions, normals or None) out of a vertex table with named columns."""
    names = [p.name for p in element.properties]
    if not all(axis in names for axis in ("x", "y", "z")):
        raise RoomScanError("The PLY's vertices have no x, y and z properties.")
    positions = np.stack([np.asarray(table[axis], dtype=np.float64) for axis in ("x", "y", "z")], axis=1)
    normals = None
    if all(axis in names for axis in ("nx", "ny", "nz")):
        normals = np.stack([np.asarray(table[axis], dtype=np.float64) for axis in ("nx", "ny", "nz")], axis=1)
    return positions, normals


_PLY_COLOUR_NAMES = (("red", "green", "blue"), ("diffuse_red", "diffuse_green", "diffuse_blue"), ("r", "g", "b"))


def srgb_to_linear(values: np.ndarray) -> np.ndarray:
    """sRGB 0..1 to linear 0..1, as glTF's COLOR_0 is."""
    values = np.clip(values, 0.0, 1.0)
    return np.where(values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4)


def _vertex_colours(element: _PlyElement, table: Any) -> Optional[np.ndarray]:
    """(N, 3) linear 0..1 colours out of a PLY vertex table, or None where it has none.

    PLY colours are sRGB as a camera saw them: bytes 0..255, or now and then
    whole numbers to 65535 or floats 0..1.
    """
    by_name = {p.name: p for p in element.properties}
    for names in _PLY_COLOUR_NAMES:
        if all(n in by_name for n in names):
            kind = np.dtype(by_name[names[0]].dtype)
            rgb = np.stack([np.asarray(table[n], dtype=np.float64) for n in names], axis=1)
            if kind.kind == "f":
                top = 255.0 if np.nanmax(rgb, initial=0.0) > 1.0 else 1.0
            else:
                top = float(np.iinfo(kind).max) if kind.itemsize > 1 else 255.0
            rgb = np.nan_to_num(rgb / top)
            return srgb_to_linear(rgb).astype(np.float32)
    return None


def _ply_binary(content: bytes, offset: int, elements: List[_PlyElement], order: str):
    positions = normals = colours = None
    faces: Optional[np.ndarray] = None
    for element in elements:
        if not element.has_list:
            dtype = np.dtype([(p.name, order + p.dtype) for p in element.properties])
            size = dtype.itemsize * element.count
            if offset + size > len(content):
                raise RoomScanError(f"The PLY is cut short: its '{element.name}' data runs past the end of the file.")
            if element.name == "vertex":
                table = np.frombuffer(content, dtype=dtype, count=element.count, offset=offset)
                positions, normals = _vertex_columns(element, table)
                colours = _vertex_colours(element, table)
            offset += size
            continue

        triangles, offset = _ply_binary_lists(content, offset, element, order)
        if element.name == "face":
            faces = triangles
    return positions, normals, faces, colours


def _ply_binary_lists(content: bytes, offset: int, element: _PlyElement, order: str):
    """Read an element that holds a list (the faces). Returns (triangles, new offset).

    A scan's faces are nearly always all triangles, which is a fixed-size
    record numpy can read in one go. Anything else is walked a face at a time.
    """
    lists = [p for p in element.properties if p.count_dtype]
    if len(lists) == 1 and element.count:
        for corners in (3, 4):
            fields = []
            for p in element.properties:
                if p.count_dtype:
                    fields.append(("n", order + p.count_dtype))
                    fields.append(("v", order + p.dtype, (corners,)))
                else:
                    fields.append((p.name, order + p.dtype))
            dtype = np.dtype(fields)
            size = dtype.itemsize * element.count
            if offset + size > len(content):
                continue
            table = np.frombuffer(content, dtype=dtype, count=element.count, offset=offset)
            if (table["n"] == corners).all():
                found = np.asarray(table["v"], dtype=np.int64)
                if corners == 4:
                    found = np.concatenate([found[:, [0, 1, 2]], found[:, [0, 2, 3]]])
                return found, offset + size

    triangles: List[Tuple[int, int, int]] = []
    for _ in range(element.count):
        for p in element.properties:
            if not p.count_dtype:
                offset += np.dtype(p.dtype).itemsize
                continue
            count_type = np.dtype(order + p.count_dtype)
            if offset + count_type.itemsize > len(content):
                raise RoomScanError("The PLY is cut short in its face list.")
            n = int(np.frombuffer(content, dtype=count_type, count=1, offset=offset)[0])
            offset += count_type.itemsize
            item = np.dtype(order + p.dtype)
            if offset + item.itemsize * n > len(content):
                raise RoomScanError("The PLY is cut short in its face list.")
            corners = np.frombuffer(content, dtype=item, count=n, offset=offset)
            offset += item.itemsize * n
            if p is lists[0] and n >= 3:
                triangles.extend(fan([int(c) for c in corners]))
    return (np.array(triangles, dtype=np.int64) if triangles else None), offset


def _ply_ascii(content: bytes, offset: int, elements: List[_PlyElement]):
    lines = content[offset:].decode("ascii", errors="replace").splitlines()
    positions = normals = colours = None
    faces: List[Tuple[int, int, int]] = []
    at = 0
    for element in elements:
        rows = lines[at:at + element.count]
        at += element.count
        if len(rows) < element.count:
            raise RoomScanError(f"The PLY is cut short: its '{element.name}' data runs past the end of the file.")
        if element.name == "vertex":
            if element.has_list:
                raise RoomScanError("The PLY's vertices hold a list property, which this cannot read.")
            width = len(element.properties)
            try:
                flat = np.array(" ".join(rows).split(), dtype=np.float64)
                table_rows = flat.reshape(element.count, width)
            except ValueError:
                raise RoomScanError("The PLY's vertex rows do not match its header.")
            table = {p.name: table_rows[:, i] for i, p in enumerate(element.properties)}
            positions, normals = _vertex_columns(element, table)  # type: ignore[arg-type]
            colours = _vertex_colours(element, table)
        elif element.name == "face":
            # The first list on the row is the corners; that is how every exporter writes it.
            lead = 0
            for p in element.properties:
                if p.count_dtype:
                    break
                lead += 1
            for row in rows:
                words = row.split()
                try:
                    n = int(words[lead])
                    corners = [int(float(w)) for w in words[lead + 1:lead + 1 + n]]
                except (IndexError, ValueError):
                    continue
                if len(corners) >= 3:
                    faces.extend(fan(corners))
    return positions, normals, (np.array(faces, dtype=np.int64) if faces else None), colours


def parse_ply(content: bytes, source_file: str = "") -> ScanMesh:
    """Stanford PLY, ASCII or binary, with or without faces."""
    fmt, elements, offset = _ply_header(content)
    if not any(e.name == "vertex" for e in elements):
        raise RoomScanError("The PLY has no vertex element: it holds no points.")
    for element in elements:
        if element.count < 0 or element.count > max(MAX_VERTICES, MAX_FACES):
            raise RoomScanError(f"The PLY says it holds {element.count:,} '{element.name}' rows, which this cannot read.")

    if fmt == "ascii":
        positions, normals, faces, colours = _ply_ascii(content, offset, elements)
    else:
        order = "<" if fmt == "binary_little_endian" else ">"
        positions, normals, faces, colours = _ply_binary(content, offset, elements, order)

    if positions is None or not len(positions):
        raise RoomScanError("The PLY holds no points.")
    mesh = ScanMesh(
        vertices=positions, faces=faces, normals=normals,
        format="ply", source_file=source_file, colors=colours,
    )
    if faces is None:
        mesh.notes.append("The PLY has no faces: it was read as a point cloud.")
    return _checked(mesh)
