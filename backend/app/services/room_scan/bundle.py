"""
A scan in a zip
===============

Phone scan apps often share a scan as a ZIP: a .gltf with its .bin and its
textures, or an .obj with its .mtl and its textures. This reads one, in memory:
nothing is ever written to disk, so no name in the archive is ever a path.

What is in it is not trusted. Before a byte is unpacked:

    names       an absolute name, or one that climbs out with `..`, refuses the
                whole zip. Nothing would be written there, but such a zip is
                not a scan export, and saying so beats reading round it.
    how many    more than MAX_ZIP_ENTRIES files is refused. The directory's own
                size is checked first, from the end of the file, so a zip that
                lists a million files is refused before the list is read.
    passwords   an encrypted file refuses the whole zip.
    how big     the sizes the zip gives for its files, added up over all of
                them, may not pass the upload limit (mesh.MAX_UPLOAD_BYTES): a
                zip is held to what a file sent on its own would be. A file
                that then unpacks to another size than it gave is refused.

Only the scan and the files it names are unpacked: a glTF's buffers, and an
OBJ's .mtl and the one texture the display copy is drawn with (slice 40).
Whatever else is there is never read.

Which file is the scan: the one model in the zip. Left out of the search are
folders, macOS's `__MACOSX` copies and anything in or named with a leading dot.
A .json counts only when it looks like a RoomPlan room or a glTF, so an app's
own notes about the scan are not taken for it. Where there are several models
they are tried in the order of PREFERENCE (the whole scan in one file first),
then the one nearest the top of the zip, then the first in the archive. The
first that can be read is the scan, and the report says which it was, which
were left alone, and which were tried and could not be read.

A .gltf's buffers are fetched from the zip by their `uri`: relative to the
.gltf's own folder, percent-decoded, and never from outside the zip.

Files sent together (slice 41)
------------------------------
Polycam and Scaniverse also share a textured OBJ as its three files, loose.
`parse_files` puts what was sent into a bundle of the same kind (_Files) and
reads it with the zip's own loop: the same model order, the same .mtl and
texture lookup, the same 200 MB and MAX_ZIP_ENTRIES limits. A file is known
by its name alone. Only LOOSE_ENDINGS are kept; anything else is left alone
and named in the notes.

A .gltf sent with its .bin and textures (slice 42) is read the same way. Its
uris are matched among the files sent by their last part alone, capitals let
off and percent-decoded; a web address, an absolute path or any `..` is never
looked for. A missing .bin refuses that model, naming the file; a missing
texture is a note naming it, and the room is drawn without it.

Found by name, and a zip among files sent (slice 43)
----------------------------------------------------
In a zip, a uri (a glTF's buffer or image, an OBJ's .mtl or map_Kd) is looked
for from the model's folder exactly as before. Where nothing is there, its file
name alone is looked for anywhere in the zip (_Resolver): one file of that name
is the file, several are ambiguous and none is used (mesh.AmbiguousFile), and
the note says so. A web address, an absolute path or any `..` is never looked
for that way.

A zip sent among other files is unpacked into the same bundle (_Mixed): its
files keep their folders, the loose ones sit at the top, and the limits count
what the zip unpacks to. A zip inside it is not read, and is named.

Standard library only.
"""

import io
import posixpath
import re
import struct
import zipfile
import zlib
from pathlib import PurePosixPath
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote

from .gltf import looks_like_gltf, parse_glb, parse_gltf
from .mesh import MAX_UPLOAD_BYTES, AmbiguousFile, RoomScanError, ScanMesh, parse_obj, parse_ply
from .usd import USDC_MAGIC, parse_roomplan_bytes, parse_usda, parse_usdz
from .usdc import parse_usdc

# A scan export is a model, a buffer or two and its textures. A tiled
# photogrammetry export can run to some hundreds of files.
MAX_ZIP_ENTRIES = 2000
# What one file's line in the zip's directory may come to on average. A real
# one is its name and about fifty bytes.
_DIRECTORY_BYTES_PER_ENTRY = 4096

# The order models are tried in, and each one's ending.
PREFERENCE = ("glb", "gltf", "usdz", "usdc", "usda", "obj", "ply", "json")
MODEL_ENDINGS = ", ".join(f".{kind}" for kind in PREFERENCE[:-1]) + " or RoomPlan .json"

ZIP_AGAIN = "Zip the scan's own files again (the model, its .bin or .mtl, its textures) and send that."

_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")
_DRIVE = re.compile(r"^[A-Za-z]:")
_END_OF_DIRECTORY = b"PK\x05\x06"
_ZIP64_LOCATOR = b"PK\x06\x07"
_ZIP64_END = b"PK\x06\x06"

# Everything zipfile and zlib raise for an archive that does not hold together.
_UNREADABLE = (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, OSError, ValueError, struct.error)


def _shown(name: str) -> str:
    return name if len(name) <= 60 else name[:57] + "..."


def _listed(names: List[str], most: int = 5) -> str:
    """'a', 'b' and 'c', or the first few and how many more."""
    quoted = [f"'{_shown(name)}'" for name in names[:most]]
    if len(names) > most:
        return ", ".join(quoted) + f" and {len(names) - most} more"
    if len(quoted) == 1:
        return quoted[0]
    return ", ".join(quoted[:-1]) + " and " + quoted[-1]


def _megabytes(most: int) -> str:
    size = most / (1024 * 1024)
    return f"{size:.0f} MB" if size >= 1 else f"{most:,} bytes"


def _too_many(most: int) -> RoomScanError:
    return RoomScanError(
        f"The zip holds more than {most:,} files, which is not a scan export. {ZIP_AGAIN}"
    )


def _directory(content: bytes) -> Optional[Tuple[int, int]]:
    """(files, bytes) of the zip's directory as its last record gives them, or None if that cannot be found.

    Found the way zipfile finds it, so the two agree about which record counts.
    """
    tail_start = max(0, len(content) - (22 + 0xFFFF))
    at = content.rfind(_END_OF_DIRECTORY, tail_start)
    if at < 0 or at + 22 > len(content):
        return None
    files, size = struct.unpack_from("<HI", content, at + 10)
    if files != 0xFFFF and size != 0xFFFFFFFF:
        return files, size
    # Zip64: the numbers are in a longer record, which a locator just before this one points at.
    locator = at - 20
    if locator < 0 or content[locator:locator + 4] != _ZIP64_LOCATOR:
        return None
    (record,) = struct.unpack_from("<Q", content, locator + 8)
    if record + 56 > len(content) or content[record:record + 4] != _ZIP64_END:
        return None
    files, size = struct.unpack_from("<QQ", content, record + 32)
    return files, size


def _unsafe(name: str) -> bool:
    """Whether a name in the zip is absolute, or climbs out of it."""
    plain = name.replace("\\", "/")
    return plain.startswith("/") or bool(_DRIVE.match(plain)) or ".." in plain.split("/")


def _junk(path: str) -> bool:
    """macOS's resource copies, and anything hidden: never the scan and never part of it."""
    return any(part == "__MACOSX" or part.startswith(".") for part in path.split("/"))


class _Bundle:
    """The files a scan came with, by path: a zip (_Zip), or files sent together (_Files, slice 41).

    `files` is (path, handle) for each file that may be the scan or part of it;
    `find` gives a path's handle and `read` its bytes. `where` and `inside` are
    how the notes name the bundle.
    """

    where = "the zip"
    inside = "in the zip"
    # What to do when a .gltf's .bin is not at hand.
    send_buffer = "Zip the .gltf together with its .bin and send that, or export the scan as .glb"
    files: List[Tuple[str, Any]]

    def find(self, path: str) -> Any:
        raise NotImplementedError

    def read(self, handle: Any) -> bytes:
        raise NotImplementedError

    def nothing_to_read(self) -> RoomScanError:
        raise NotImplementedError

    def not_read(self, others: List[str]) -> str:
        raise NotImplementedError

    # Files by path, for a bundle that has folders (a zip, or files sent with a zip among them).
    def _start_index(self) -> None:
        self.files = []
        self._by_path: Dict[str, Any] = {}
        self._by_lower: Dict[str, Any] = {}
        self._by_name: Dict[str, Dict[str, Tuple[str, Any]]] = {}    # name -> {path: (path, handle)}

    def _add(self, path: str, handle: Any) -> None:
        self.files.append((path, handle))
        self._by_path.setdefault(path, handle)
        self._by_lower.setdefault(path.lower(), handle)
        self._by_name.setdefault(posixpath.basename(path).lower(), {}).setdefault(path.lower(), (path, handle))

    def find(self, path: str) -> Any:
        """The file at a path. Capitals are let off when no name matches exactly."""
        found = self._by_path.get(path)
        return found if found is not None else self._by_lower.get(path.lower())

    def named(self, name: str) -> List[Tuple[str, Any]]:
        """Every file of the bundle with this name, in any folder, capitals let off (slice 43)."""
        return list(self._by_name.get(name.lower(), {}).values())

    def resolver(self, model_path: str) -> "_Resolver":
        """How a glTF (or an OBJ) at `model_path` gets the file one of its buffers names."""
        return _Resolver(self, model_path)


class _Resolver:
    """A file a model in a bundle with folders names, by its uri.

    `nearby` is how it always was: relative to the model's own folder,
    percent-decoded or as written, capitals let off, never outside the bundle.
    Called, it does that and then, where nothing is there, looks for the uri's
    file name anywhere in the bundle (slice 43): a flat zip whose .gltf says
    `textures/wall.png` while wall.png is at the top. Only a plain relative uri
    is looked for so: a web address, an absolute path or any `..` never is. One
    file of that name is the file; several are not guessed between
    (AmbiguousFile), and none is as missing as ever.
    """

    def __init__(self, bundle: _Bundle, model_path: str):
        self.bundle = bundle
        self.folder = posixpath.dirname(model_path)

    def _near(self, uri: str) -> Any:
        """The handle of the file at the uri from the model's folder, None where there is none, or refused."""
        bundle = self.bundle
        if _SCHEME.match(uri) or uri.startswith(("/", "\\")):
            raise RoomScanError(
                f"It keeps its mesh at '{_shown(uri)}', which is not a file {bundle.inside}. "
                "Export the scan as .glb, which is the whole scan in one file, or export OBJ."
            )
        outside = False
        # As a URI is meant to be read, then as it is written: some apps do not encode a name.
        for spelling in (unquote(uri), uri):
            path = posixpath.normpath(posixpath.join(self.folder, spelling.replace("\\", "/")))
            if path == ".." or path.startswith(("../", "/")):
                outside = True
                continue
            handle = bundle.find(path)
            if handle is not None:
                return handle
        if outside:
            raise RoomScanError(
                f"It keeps its mesh at '{_shown(uri)}', which is outside {bundle.where}. {bundle.send_buffer}."
            )
        return None

    def _missing(self, uri: str) -> RoomScanError:
        return RoomScanError(
            f"It needs '{_shown(unquote(uri))}', and that file is not {self.bundle.inside}. "
            f"{self.bundle.send_buffer}, which is the whole scan in one file."
        )

    def _anywhere(self, uri: str) -> Any:
        """The one file in the bundle with the uri's name, None, or AmbiguousFile. Never for an unsafe uri."""
        spellings = [spelling.replace("\\", "/").strip() for spelling in (unquote(uri), uri)]
        for plain in spellings:
            if _SCHEME.match(plain) or _DRIVE.match(plain) or plain.startswith("/") or ".." in plain.split("/"):
                return None
        for plain in spellings:
            name = posixpath.basename(plain)
            if not name:
                continue
            found = self.bundle.named(name)
            if len(found) == 1:
                return found[0][1]
            if len(found) > 1:
                paths = sorted(path for path, _ in found)
                ambiguity = (
                    f"{len(paths)} files {self.bundle.inside} are named '{_shown(name)}' ({_listed(paths)}), "
                    "none of them where it points, so which is meant is ambiguous and none was used"
                )
                raise AmbiguousFile(
                    f"It needs '{_shown(unquote(uri))}', and {ambiguity}. {self.bundle.send_buffer}, "
                    "which is the whole scan in one file.",
                    ambiguity,
                )
        return None

    def nearby(self, uri: str) -> bytes:
        """The file at the uri from the model's folder, as it always was."""
        handle = self._near(uri)
        if handle is None:
            raise self._missing(uri)
        return self.bundle.read(handle)

    def __call__(self, uri: str) -> bytes:
        """The file at the uri from the model's folder, or else the one file of its name in the bundle."""
        handle = self._near(uri)
        if handle is None:
            handle = self._anywhere(uri)
        if handle is None:
            raise self._missing(uri)
        return self.bundle.read(handle)


class _Zip(_Bundle):
    """An archive that has passed the checks, and the little of it that is unpacked."""

    def __init__(self, content: bytes, max_bytes: int, max_entries: int):
        declared = _directory(content)
        if declared is not None and (
            declared[0] > max_entries or declared[1] > max_entries * _DIRECTORY_BYTES_PER_ENTRY
        ):
            raise _too_many(max_entries)
        try:
            self.archive = zipfile.ZipFile(io.BytesIO(content))
            infos = self.archive.infolist()
        except NotImplementedError:
            raise RoomScanError(f"The zip is of a kind this cannot open (it may be in several parts). {ZIP_AGAIN}")
        except _UNREADABLE:
            raise RoomScanError(
                "The zip is damaged or cut short: it cannot be opened. Send it again, or zip the scan's files again."
            )
        if len(infos) > max_entries:
            raise _too_many(max_entries)

        self.max_bytes = max_bytes
        self.left = max_bytes
        self._start_index()                                      # (path, entry), junk and folders left out
        self._read: Dict[int, bytes] = {}

        total = 0
        count = 0
        for info in infos:
            for name in {info.filename, info.orig_filename}:
                if _unsafe(name):
                    raise RoomScanError(
                        f"The zip holds a file named '{_shown(name)}', which points outside the zip. "
                        f"A scan app does not write that, so nothing in it was read. {ZIP_AGAIN}"
                    )
            if info.is_dir():
                continue
            if info.flag_bits & 0x1:
                raise RoomScanError(
                    f"The zip is locked with a password ('{_shown(info.filename)}' is encrypted). "
                    "Zip the scan again without a password and send that."
                )
            total += info.file_size
            count += 1
            if total > max_bytes:
                raise RoomScanError(
                    f"The zip unpacks to more than {self._megabytes()}, the most that is read. "
                    "Export the scan at a lower detail, or zip the model without its textures."
                )
            path = posixpath.normpath(info.filename.replace("\\", "/"))
            if _junk(path):
                continue
            self._add(path, info)
        # What the zip says it unpacks to, and how many files: what it counts for among files sent (slice 43).
        self.unpacked = total
        self.count = count

    def _megabytes(self) -> str:
        return _megabytes(self.max_bytes)

    def read(self, info: zipfile.ZipInfo) -> bytes:
        """One file unpacked, once, and never more of it than the zip said it holds."""
        key = info.header_offset
        if key in self._read:
            return self._read[key]
        name = _shown(info.filename)
        if info.file_size > self.left:
            raise RoomScanError(f"The zip unpacks to more than {self._megabytes()}, the most that is read.")
        try:
            with self.archive.open(info) as handle:
                data = handle.read(info.file_size + 1)
        except NotImplementedError:
            raise RoomScanError(
                f"'{name}' is packed in the zip in a way this cannot unpack. "
                "Zip the scan again with ordinary (deflate) compression and send that."
            )
        except MemoryError:
            raise RoomScanError(f"'{name}' is too large to unpack. Export the scan at a lower detail.")
        except _UNREADABLE:
            raise RoomScanError(
                f"The zip is damaged: '{name}' could not be unpacked. Send it again, or zip the scan's files again."
            )
        if len(data) != info.file_size:
            raise RoomScanError(
                f"The zip is damaged: '{name}' does not unpack to the size the zip gives for it. "
                "Send it again, or zip the scan's files again."
            )
        self.left -= len(data)
        self._read[key] = data
        return data

    def nothing_to_read(self) -> RoomScanError:
        if not self.files:
            return RoomScanError("The zip is empty: there is no scan in it.")
        return RoomScanError(
            f"The zip holds no scan this can read: no {MODEL_ENDINGS} was found in it "
            f"(it holds {_listed([path for path, _ in self.files], most=3)}). "
            "Zip the model the app exported, with its .bin or .mtl, and send that."
        )

    def not_read(self, others: List[str]) -> str:
        return (
            f"The zip also holds {_listed(others)}, which {'was' if len(others) == 1 else 'were'} "
            "not read: one scan is read from a zip. Check the room against the venue."
        )


# What may be sent beside a scan as separate files: an OBJ's .mtl and its images (slice 41),
# a .gltf's .bin buffers (slice 42), and the models.
LOOSE_ENDINGS = frozenset(("obj", "mtl", "png", "jpg", "jpeg", "bin", "usd") + PREFERENCE)
LOOSE_SHOWN = ".obj, .mtl, .png, .jpg, .jpeg, .bin and the scan files (.ply, .glb, .gltf, .usdz, .usdc, .usda, .json)"
SEND_AGAIN = (
    "Send the .obj with its .mtl and texture image, or the .gltf with its .bin and textures, "
    "or one scan file, or a zip of the scan's files."
)


class _Files(_Bundle):
    """Files sent together in one upload (slice 41): the .obj, its .mtl and its image, not zipped.

    Held to what a zip is held to: no more than `max_entries` files, and no more
    than `max_bytes` in all. Each is known by its name alone (a browser sends no
    folder, and a name is never a path here), so a `map_Kd textures/wall.png`
    is found as 'wall.png' (mesh._fetch tries the name alone). A file whose
    ending is not in LOOSE_ENDINGS, one with a hidden name and a second file of
    the same name are left alone, and named in the notes.
    """

    where = "the files sent"
    inside = "among the files sent"
    send_buffer = "Send the .gltf together with its .bin (choose them all at once), or export the scan as .glb"

    def __init__(self, sent: List[Tuple[str, bytes]], max_bytes: int, max_entries: int):
        if len(sent) > max_entries:
            raise RoomScanError(
                f"More than {max_entries:,} files were sent, which is not a scan export. {SEND_AGAIN}"
            )
        if sum(len(data) for _, data in sent) > max_bytes:
            raise RoomScanError(
                f"The files sent come to more than {_megabytes(max_bytes)}, the most that is read. "
                "Export the scan at a lower detail, or send the model without its textures."
            )
        self.files = []
        self._data: Dict[str, bytes] = {}
        self._by_lower: Dict[str, str] = {}
        self.ignored: List[str] = []
        self.twice: List[str] = []
        for raw, data in sent:
            name = posixpath.basename((raw or "").replace("\\", "/")).strip()
            if not name or _junk(name) or _ending(name) not in LOOSE_ENDINGS:
                self.ignored.append(name or "(a file with no name)")
                continue
            if name.lower() in self._by_lower:
                self.twice.append(name)
                continue
            self.files.append((name, name))
            self._data[name] = data
            self._by_lower[name.lower()] = name

    def find(self, path: str) -> Optional[str]:
        """A file sent, by its name. Capitals are let off when no name matches exactly."""
        if path in self._data:
            return path
        return self._by_lower.get(path.lower())

    def read(self, handle: str) -> bytes:
        return self._data[handle]

    def resolver(self, model_path: str) -> Callable[[str], bytes]:
        """A file a .gltf (or an OBJ) names, among the files sent, by its name alone (slice 42).

        The files sent have no folders, so a uri is matched on its last part
        ('buffers/Scene%20Mesh.bin' finds 'scene mesh.bin'). Never a web
        address, never an absolute path, and never a uri with `..` in it,
        however spelled: there is no folder here for it to climb out of.
        """

        def resolve(uri: str) -> bytes:
            spellings = [unquote(uri), uri]
            for spelling in spellings:
                plain = spelling.replace("\\", "/").strip()
                if _SCHEME.match(plain) or plain.startswith("/") or _DRIVE.match(plain):
                    raise RoomScanError(
                        f"It keeps its mesh at '{_shown(uri)}', which is not a file among the files sent "
                        "(a web address or a path on another computer is never read). "
                        "Export the scan as .glb, which is the whole scan in one file, or send its .bin with it."
                    )
                if ".." in plain.split("/"):
                    raise RoomScanError(
                        f"It keeps its mesh at '{_shown(uri)}', which is outside the files sent. "
                        f"{self.send_buffer}."
                    )
            for spelling in spellings:
                handle = self.find(posixpath.basename(spelling.replace("\\", "/")))
                if handle is not None:
                    return self.read(handle)
            raise RoomScanError(
                f"It needs '{_shown(unquote(uri))}', and that file is not among the files sent. "
                f"{self.send_buffer}, which is the whole scan in one file."
            )

        return resolve

    def notes(self) -> List[str]:
        """What was left alone of what was sent, for the report."""
        said = []
        if self.ignored:
            said.append(
                f"{_listed(self.ignored)} {'was' if len(self.ignored) == 1 else 'were'} sent with the scan "
                f"and left alone: only {LOOSE_SHOWN} are read."
            )
        if self.twice:
            said.append(f"{_listed(self.twice)} {'was' if len(self.twice) == 1 else 'were'} sent twice; the first was read.")
        return said

    def nothing_to_read(self) -> RoomScanError:
        # What was left alone is named too. (A zip among the files is unpacked with them: _Mixed, slice 43.)
        alone = (
            f" {_listed(self.ignored, most=3)} {'was' if len(self.ignored) == 1 else 'were'} left alone."
            if self.ignored else ""
        )
        if not self.files:
            return RoomScanError(f"None of the files sent is a scan or part of one.{alone} {SEND_AGAIN}")
        return RoomScanError(
            f"None of the files sent is a scan this can read: no {MODEL_ENDINGS} was among them "
            f"(they are {_listed([path for path, _ in self.files], most=3)}).{alone} {SEND_AGAIN}"
        )

    def not_read(self, others: List[str]) -> str:
        return (
            f"{_listed(others)} {'was' if len(others) == 1 else 'were'} also sent and not read: "
            "one scan is read at a time. Check the room against the venue."
        )


def _sent_name(raw: Optional[str]) -> str:
    """A file sent, by its name alone: a browser sends no folder, and a name is never a path here."""
    return posixpath.basename((raw or "").replace("\\", "/")).strip()


def _a_zip_sent(raw: Optional[str]) -> bool:
    """Whether a file sent is a zip to unpack with the others: named .zip, and not hidden (`._scan.zip`)."""
    name = _sent_name(raw)
    return _ending(name) == "zip" and not _junk(name)


class _Mixed(_Files):
    """Files sent together with a zip among them (slice 43): the zip unpacked into the same bundle.

    What is in the zip keeps its folders, as it would sent alone; a loose file
    sits at the top by its name. So files sent with a zip are found as they
    would be in one zip of them all: from the model's folder first, then by
    name anywhere (slice 43), and the model nearest the top is preferred.

    Each zip is opened with _Zip, so it passes every check a zip sent alone
    does. The limits count what it unpacks to: its files and their sizes, as
    it gives them, with the loose files, may not pass `max_entries` and
    `max_bytes`. A zip inside the zip is not read, and is named in the notes.
    A second file at a path already held (capitals let off) is left alone and
    said, as a name sent twice is.
    """

    def __init__(self, sent: List[Tuple[str, bytes]], max_bytes: int, max_entries: int):
        self.ignored, self.twice = [], []
        self.unpacked: List[str] = []
        self.nested: List[str] = []
        self.zips: List[_Zip] = []
        self._data: Dict[str, bytes] = {}
        self._start_index()
        opened: Dict[int, _Zip] = {}
        try:
            count = total = 0
            for place, (raw, data) in enumerate(sent):
                name = _sent_name(raw)
                if not _a_zip_sent(raw):
                    count += 1
                    total += len(data)
                    continue
                try:
                    archive = _Zip(data, max_bytes, max_entries)
                except RoomScanError as error:
                    raise RoomScanError(f"'{_shown(name)}', sent with the other files, could not be read. {error}")
                self.zips.append(archive)
                opened[place] = archive
                count += archive.count
                total += archive.unpacked
            if count > max_entries:
                raise RoomScanError(
                    f"More than {max_entries:,} files were sent, counting what is in the zip, "
                    f"which is not a scan export. {SEND_AGAIN}"
                )
            if total > max_bytes:
                raise RoomScanError(
                    f"The files sent come to more than {_megabytes(max_bytes)} with the zip unpacked, the most "
                    "that is read. Export the scan at a lower detail, or send the model without its textures."
                )
        except RoomScanError:
            self.close()
            raise

        for place, (raw, data) in enumerate(sent):
            name = _sent_name(raw)
            archive = opened.get(place)
            if archive is not None:
                self.unpacked.append(name)
                for path, info in archive.files:
                    if _ending(path) == "zip":
                        self.nested.append(f"{name}/{path}")
                        continue
                    self._put(path, (archive, info))
                continue
            if not name or _junk(name) or _ending(name) not in LOOSE_ENDINGS:
                self.ignored.append(name or "(a file with no name)")
                continue
            if self._put(name, (None, name)):
                self._data[name] = data

    def _put(self, path: str, handle: Tuple[Optional[_Zip], Any]) -> bool:
        if path.lower() in self._by_lower:
            self.twice.append(path)
            return False
        self._add(path, handle)
        return True

    find = _Bundle.find
    resolver = _Bundle.resolver

    def read(self, handle: Tuple[Optional[_Zip], Any]) -> bytes:
        archive, key = handle
        return self._data[key] if archive is None else archive.read(key)

    def close(self) -> None:
        for archive in self.zips:
            archive.archive.close()

    def notes(self) -> List[str]:
        said = [
            f"{_listed(self.unpacked)} {'was' if len(self.unpacked) == 1 else 'were'} unpacked "
            "and read together with the other files sent."
        ]
        if self.nested:
            said.append(
                f"{_listed(self.nested)} {'is a zip' if len(self.nested) == 1 else 'are zips'} inside a zip, "
                "which is not read. Unzip it and send what is in it."
            )
        return said + super().notes()


def _ending(path: str) -> str:
    return PurePosixPath(path).suffix.lower().lstrip(".")


def _kind(path: str) -> str:
    """Which of PREFERENCE a file is by its ending, or '' for anything else."""
    ending = _ending(path)
    if ending == "usd":
        # USD lets a layer of either form be called .usd; most are binary. _parse goes by its first bytes.
        return "usdc"
    return ending if ending in PREFERENCE else ""


def _is_a_model(data: bytes) -> bool:
    """Whether a .json is a scan (RoomPlan's room, or a glTF under another name) and not an app's notes."""
    return b'"walls"' in data or looks_like_gltf(data)


def _parse(
    kind: str, data: bytes, source_file: str, resolve: Callable[[str], bytes], inside: str = "in the zip",
) -> ScanMesh:
    """One file of the zip (or of the files sent) through its own reader. Never back through the zip reader."""
    if not data:
        raise RoomScanError("The file is empty.")
    if kind == "glb":
        return parse_glb(data, source_file, resolve, inside)
    if kind == "gltf" or (kind == "json" and looks_like_gltf(data)):
        return parse_gltf(data, source_file, resolve, inside)
    if kind == "usdz":
        return parse_usdz(data, source_file)
    if kind in ("usdc", "usda"):
        # A layer is binary or text by its first bytes, whatever it is called.
        if data[:len(USDC_MAGIC)] == USDC_MAGIC:
            return parse_usdc(data, source_file)
        return parse_usda(data.decode("utf-8", errors="replace"), source_file)
    if kind == "obj":
        return parse_obj(data, source_file, resolve, inside)
    if kind == "ply":
        return parse_ply(data, source_file)
    return parse_roomplan_bytes(data, source_file)


def parse_zip(
    content: bytes,
    source_file: str = "",
    max_bytes: int = MAX_UPLOAD_BYTES,
    max_entries: int = MAX_ZIP_ENTRIES,
) -> ScanMesh:
    """The scan inside a zip, read like the same file sent on its own."""
    bundle = _Zip(content, max_bytes, max_entries)
    with bundle.archive:
        return _read_bundle(bundle, source_file)


def parse_files(
    sent: List[Tuple[str, bytes]],
    max_bytes: int = MAX_UPLOAD_BYTES,
    max_entries: int = MAX_ZIP_ENTRIES,
) -> ScanMesh:
    """The scan among files sent together, (name, bytes) each, read as a zip of them would be (slice 41).

    The same model is chosen, by the same order, and an OBJ's .mtl and image are
    found among the others as they would be in a zip. The scan is named by its own
    file, there being no zip to name it by.

    A zip among them is unpacked into the same bundle (_Mixed, slice 43).
    """
    if any(_a_zip_sent(name) for name, _ in sent):
        mixed = _Mixed(sent, max_bytes, max_entries)
        try:
            mesh = _read_bundle(mixed, None)
        finally:
            mixed.close()
        mesh.notes[1:1] = mixed.notes()
        return mesh
    bundle = _Files(sent, max_bytes, max_entries)
    mesh = _read_bundle(bundle, None)
    mesh.notes[1:1] = bundle.notes()
    return mesh


def _read_bundle(bundle: _Bundle, source_file: Optional[str]) -> ScanMesh:
    """The one scan in a bundle: its models tried in PREFERENCE order, the first that reads is the scan.

    `source_file` names the scan in the room read; None names it by the model's own path.
    """
    where, inside = bundle.where, bundle.inside
    models: List[Tuple[int, int, int, str, str, Any]] = []
    for place, (path, info) in enumerate(bundle.files):
        kind = _kind(path)
        if not kind:
            continue
        if kind == "json":
            try:
                if not _is_a_model(bundle.read(info)):
                    continue
            except RoomScanError:
                continue            # a .json that cannot be unpacked is not the scan
        models.append((PREFERENCE.index(kind), path.count("/"), place, kind, path, info))
    if not models:
        raise bundle.nothing_to_read()
    models.sort(key=lambda model: model[:3])

    failed: List[Tuple[str, RoomScanError]] = []
    for number, (_, _, _, kind, path, info) in enumerate(models):
        named = path if source_file is None else source_file
        try:
            mesh = _parse(kind, bundle.read(info), named, bundle.resolver(path), inside)
        except RoomScanError as error:
            failed.append((path, error))
            continue

        notes = [f"Read '{_shown(path)}' from {where}."]
        for name, error in failed:
            notes.append(f"'{_shown(name)}' {inside} was tried first and could not be read. {error}")
        others = [other[4] for other in models[number + 1:]]
        if others:
            notes.append(bundle.not_read(others))
        mesh.notes[:0] = notes
        return mesh

    name, error = failed[0]
    raise RoomScanError(f"'{_shown(name)}' {inside} could not be read. {error}")
