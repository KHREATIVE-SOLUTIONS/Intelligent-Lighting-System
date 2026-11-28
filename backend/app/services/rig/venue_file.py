"""
Venue file
==========

One rig and everything stored with it, as one file (`.ilsvenue`), so a venue
can be prepared on one PC and loaded on another, or restored after a
reinstall. docs/VENUE_FILE.md.

The file is a zip holding `venue.json` and, where the rig has one, the stage
plot image. Not to be confused with the venue import (`/api/import/venue`),
which reads MVR and grandMA2 files from other software.

Which columns travel is worked out from the tables themselves, minus a short
list of exclusions below, so a column added to `rigs` or `rig_fixtures` later
goes into the file without anyone remembering to add it here.

The file also carries every fixture profile the rig uses (`profiles`, with
their modes and channels), so a venue loads fully on a PC whose library lacks
them. Loading a file only ever creates a new rig: it never writes to an
existing rig and never changes a profile already in the fixture library. A
profile the library lacks is added from the file, marked `source` venue_file;
a fixture whose profile is neither in the library nor usable from the file is
left out and listed, with the reason. Nothing reaches a device.

An optional `settings` section carries this PC's output target and audio
input (venue_settings). They are settings of the PC, not the rig, so loading
only offers them back (`suggested_settings`); it never applies them.
"""

from __future__ import annotations

import io
import json
import logging
import math
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import Boolean, Enum, Float, Integer, JSON, String, Text, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.fixture import Fixture, FixtureChannel, FixtureMode
from app.models.rig import Rig, RigFixture
from app.models.stage_plot import RigStagePlot
from app.services import stage_plot as plot
from app.services.rig import venue_settings
from app.services.rig.live_rig import new_rig_is_active

logger = logging.getLogger(__name__)

FORMAT_NAME = "ils-venue"
FORMAT_VERSION = 1
EXTENSION = ".ilsvenue"
MEDIA_TYPE = "application/zip"
VENUE_JSON = "venue.json"

# Upload cap, and caps on what the zip may unpack to (a small zip can claim to
# hold gigabytes).
MAX_VENUE_FILE_BYTES = 50 * 1024 * 1024
MAX_VENUE_JSON_BYTES = 20 * 1024 * 1024
MAX_ZIP_ENTRIES = 64
MAX_FIXTURES = 10000

# Caps on the fixture profiles a file carries. A DMX universe is 512 channels,
# so no mode is longer; real profiles have a handful of modes.
MAX_PROFILES = 1000
MAX_MODES_PER_PROFILE = 64
MAX_DMX_CHANNELS = 512
# Each JSON value in a profile (value ranges, categories, colour temperature).
MAX_PROFILE_JSON_CHARS = 64 * 1024
# What a profile added from a venue file says it is.
VENUE_FILE_SOURCE = "venue_file"

# The one image member a file may hold, by type. Fixed names: a file cannot
# point the reader at any other member.
PLOT_MEMBERS = {plot.PNG: "stage_plot.png", plot.JPEG: "stage_plot.jpg", plot.WEBP: "stage_plot.webp"}

# Columns that do not travel.
# - ids and timestamps belong to the database the rig is in;
# - `is_active` says which rig is live on this PC: loading a file must never
#   change that, so the new rig takes the same rule as every other import;
# - the three undo histories hold rig-fixture ids of the old database and
#   describe edits made there; an undo on another PC would be meaningless.
RIG_EXCLUDED = frozenset({
    "id", "created_at", "updated_at", "is_active",
    "room_scan_undo", "room_shell_undo", "readiness_undo",
})
# fixture_id and mode_id are written as a profile reference instead.
FIXTURE_EXCLUDED = frozenset({"id", "rig_id", "fixture_id", "mode_id"})
# The image itself goes in the zip; its type, size and pixel size are read
# from the image again on load, never trusted from the file.
PLOT_INCLUDED = ("filename", "calibration")
# Profile tables: ids, links between them and timestamps stay behind; the
# nesting in the file (profile > modes > channels) says what belongs to what.
PROFILE_EXCLUDED = frozenset({"id", "created_at", "updated_at"})
MODE_EXCLUDED = frozenset({"id", "fixture_id"})
CHANNEL_EXCLUDED = frozenset({"id", "mode_id"})


class VenueFileError(ValueError):
    """The file cannot be read, said in a sentence for the operator."""


def rig_columns() -> List[str]:
    return [c.name for c in Rig.__table__.columns if c.name not in RIG_EXCLUDED]


def fixture_columns() -> List[str]:
    return [c.name for c in RigFixture.__table__.columns if c.name not in FIXTURE_EXCLUDED]


def profile_columns() -> List[str]:
    return [c.name for c in Fixture.__table__.columns if c.name not in PROFILE_EXCLUDED]


def mode_columns() -> List[str]:
    return [c.name for c in FixtureMode.__table__.columns if c.name not in MODE_EXCLUDED]


def channel_columns() -> List[str]:
    return [c.name for c in FixtureChannel.__table__.columns if c.name not in CHANNEL_EXCLUDED]


def app_version() -> Optional[str]:
    try:
        from app import __version__
        return str(__version__)
    except Exception:  # pragma: no cover - the package always has one today
        return None


def file_stem(name: str, rig_id: int) -> str:
    """A download name: letters, digits, dash and underscore."""
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", name or "").strip("_")
    return stem[:60] or f"rig_{rig_id}"


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

def _json_value(value: Any) -> Any:
    """Enum values as their value; everything else stored in these columns is JSON already."""
    return getattr(value, "value", value)


def profile_ref(fixture: Optional[Fixture], key: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """How a fixture names its profile. `key` points at the profile's full
    definition in the file's `profiles` list."""
    if fixture is None:
        return None
    ref = {
        "manufacturer": fixture.manufacturer,
        "model": fixture.model,
        "fixture_type": _json_value(fixture.fixture_type),
        "gdtf_id": fixture.gdtf_id,
        "source": fixture.source,
        "source_id": fixture.source_id,
    }
    if key is not None:
        ref["key"] = key
    return ref


def _columns_of(row: Any, names: List[str]) -> Dict[str, Any]:
    return {name: _json_value(getattr(row, name)) for name in names}


def profile_definition(fixture: Fixture, key: str) -> Dict[str, Any]:
    """A library profile in full: its columns, its modes, each mode's channels."""
    entry = {"key": key, **_columns_of(fixture, profile_columns())}
    entry["modes"] = [
        {
            **_columns_of(mode, mode_columns()),
            "channels": [
                _columns_of(channel, channel_columns())
                for channel in sorted(mode.channels, key=lambda c: (c.channel_number, c.id))
            ],
        }
        for mode in sorted(fixture.modes, key=lambda m: m.id)
    ]
    return entry


def mode_ref(mode: Optional[FixtureMode]) -> Optional[Dict[str, Any]]:
    if mode is None:
        return None
    return {"name": mode.name, "channel_count": mode.channel_count}


async def load_rig(db: AsyncSession, rig_id: int) -> Tuple[Optional[Rig], List[RigFixture], Optional[RigStagePlot]]:
    rig = (await db.execute(select(Rig).where(Rig.id == rig_id))).scalar_one_or_none()
    if rig is None:
        return None, [], None
    rows = (await db.execute(
        select(RigFixture)
        .where(RigFixture.rig_id == rig_id)
        .options(
            selectinload(RigFixture.fixture).selectinload(Fixture.modes).selectinload(FixtureMode.channels),
            selectinload(RigFixture.mode),
        )
        .order_by(RigFixture.id)
    )).scalars().all()
    stage = (await db.execute(select(RigStagePlot).where(RigStagePlot.rig_id == rig_id))).scalar_one_or_none()
    return rig, list(rows), stage


def venue_document(
    rig: Rig,
    rows: List[RigFixture],
    stage: Optional[RigStagePlot],
    settings: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """What goes in venue.json. `settings` are this PC's output target and
    audio input (venue_settings.current_settings), carried where there are any."""
    # Each distinct profile once, keyed in order of first use. The key is
    # only a reference inside this file.
    keys: Dict[int, str] = {}
    profiles: List[Dict[str, Any]] = []
    fixtures = []
    for rf in rows:
        key = None
        if rf.fixture is not None:
            if rf.fixture.id not in keys:
                keys[rf.fixture.id] = f"profile-{len(keys) + 1}"
                profiles.append(profile_definition(rf.fixture, keys[rf.fixture.id]))
            key = keys[rf.fixture.id]
        entry = _columns_of(rf, fixture_columns())
        entry["profile"] = profile_ref(rf.fixture, key)
        entry["mode"] = mode_ref(rf.mode)
        fixtures.append(entry)

    groups: Dict[str, int] = {}
    for rf in rows:
        if rf.group_name:
            groups[rf.group_name] = groups.get(rf.group_name, 0) + 1

    stage_entry = None
    if stage is not None and stage.content_type in PLOT_MEMBERS:
        stage_entry = {name: getattr(stage, name) for name in PLOT_INCLUDED}
        stage_entry["file"] = PLOT_MEMBERS[stage.content_type]

    document = {
        "format": FORMAT_NAME,
        "format_version": FORMAT_VERSION,
        "app_version": app_version(),
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "rig": {name: _json_value(getattr(rig, name)) for name in rig_columns()},
        "fixtures": fixtures,
        # For a reader: groups are each fixture's group_name, and that is what
        # loading reads. This list is a summary only.
        "groups": [{"name": name, "fixture_count": count} for name, count in sorted(groups.items())],
        "stage_plot": stage_entry,
        # Optional, so a file stays format version 1: a reader that does not
        # know it reads the rest exactly as before.
        "profiles": profiles,
    }
    # Optional too, and only offered on load, never applied by it.
    carried = {name: value for name, value in (settings or {}).items() if value is not None}
    if carried:
        document["settings"] = carried
    return document


def venue_zip(document: Dict[str, Any], stage: Optional[RigStagePlot]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(VENUE_JSON, json.dumps(document, indent=2, ensure_ascii=False))
        if document.get("stage_plot") and stage is not None:
            zf.writestr(document["stage_plot"]["file"], stage.data)
    return buffer.getvalue()


async def export_venue_file(
    db: AsyncSession, rig_id: int, settings: Optional[Dict[str, Any]] = None,
) -> Optional[Tuple[bytes, str]]:
    """The zip and its download name, or None when there is no such rig."""
    rig, rows, stage = await load_rig(db, rig_id)
    if rig is None:
        return None
    content = venue_zip(venue_document(rig, rows, stage, settings), stage)
    return content, f"{file_stem(rig.name, rig.id)}{EXTENSION}"


# ---------------------------------------------------------------------------
# Reading the file
# ---------------------------------------------------------------------------

def _unsafe_member(name: str) -> bool:
    if not name or name.startswith(("/", "\\")) or "\\" in name or ":" in name:
        return True
    return any(part == ".." for part in name.split("/"))


def _read_member(zf: zipfile.ZipFile, name: str, limit: int, what: str) -> bytes:
    info = zf.getinfo(name)
    if info.file_size > limit:
        raise VenueFileError(f"The {what} in this venue file is too large to load.")
    with zf.open(info) as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise VenueFileError(f"The {what} in this venue file is too large to load.")
    return data


@dataclass
class ParsedVenue:
    document: Dict[str, Any]
    plot_image: Optional[bytes] = None


def read_venue_file(content: bytes) -> ParsedVenue:
    """The file's document and image, checked. VenueFileError says what is wrong."""
    if len(content) > MAX_VENUE_FILE_BYTES:
        raise VenueFileError(
            f"This venue file is larger than {MAX_VENUE_FILE_BYTES // (1024 * 1024)} MB, the most that can be loaded."
        )
    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except (zipfile.BadZipFile, ValueError, OSError):
        raise VenueFileError("This is not a venue file: it is not a readable zip.")

    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise VenueFileError("This venue file holds more entries than a venue file ever has.")
        for info in infos:
            if _unsafe_member(info.filename):
                raise VenueFileError(
                    f"This venue file has an entry with an unsafe path ({info.filename!r}); it was not loaded."
                )
        names = {info.filename for info in infos}
        if VENUE_JSON not in names:
            raise VenueFileError(f"This is not a venue file: it has no {VENUE_JSON}.")

        try:
            raw = _read_member(zf, VENUE_JSON, MAX_VENUE_JSON_BYTES, VENUE_JSON)
            document = json.loads(raw.decode("utf-8"))
        except VenueFileError:
            raise
        except (zipfile.BadZipFile, RuntimeError, OSError, EOFError):
            raise VenueFileError("This venue file is damaged: venue.json could not be unpacked.")
        except (UnicodeDecodeError, ValueError):
            raise VenueFileError("This venue file is damaged: venue.json is not valid JSON.")

        check_header(document)

        image = None
        stage_entry = document.get("stage_plot")
        if stage_entry is not None:
            if not isinstance(stage_entry, dict):
                raise VenueFileError("This venue file is damaged: stage_plot is not an object.")
            member = stage_entry.get("file")
            if member not in PLOT_MEMBERS.values():
                raise VenueFileError("This venue file is damaged: the stage plot names an image it may not hold.")
            if member not in names:
                raise VenueFileError(f"This venue file is damaged: {member} is missing.")
            try:
                image = _read_member(zf, member, plot.MAX_STAGE_PLOT_BYTES, "stage plot image")
            except VenueFileError:
                raise
            except (zipfile.BadZipFile, RuntimeError, OSError, EOFError):
                raise VenueFileError("This venue file is damaged: the stage plot image could not be unpacked.")

    return ParsedVenue(document=document, plot_image=image)


def check_header(document: Any) -> None:
    if not isinstance(document, dict):
        raise VenueFileError("This venue file is damaged: venue.json is not an object.")
    if document.get("format") != FORMAT_NAME:
        raise VenueFileError(
            f"This is not a venue file this app writes (format {document.get('format')!r}, expected {FORMAT_NAME!r})."
        )
    version = document.get("format_version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise VenueFileError("This venue file is damaged: its format_version is not a version number.")
    if version > FORMAT_VERSION:
        raise VenueFileError(
            f"This venue file was written by a newer version of the app (format version {version}; "
            f"this app reads up to {FORMAT_VERSION}). Update the app to load it."
        )
    if not isinstance(document.get("rig"), dict):
        raise VenueFileError("This venue file is damaged: it has no rig.")
    if not isinstance(document.get("fixtures", []), list):
        raise VenueFileError("This venue file is damaged: fixtures is not a list.")
    if len(document.get("fixtures", [])) > MAX_FIXTURES:
        raise VenueFileError(f"This venue file holds more than {MAX_FIXTURES} fixtures, the most that can be loaded.")
    profiles = document.get("profiles", [])
    if profiles is not None and not isinstance(profiles, list):
        raise VenueFileError("This venue file is damaged: profiles is not a list.")
    if len(profiles or []) > MAX_PROFILES:
        raise VenueFileError(
            f"This venue file holds more than {MAX_PROFILES} fixture profiles, the most that can be loaded."
        )


# ---------------------------------------------------------------------------
# Values, checked against the column they go into
# ---------------------------------------------------------------------------

class _BadValue(ValueError):
    pass


def column_value(column, value: Any) -> Any:
    """A value from the file as the column takes it. _BadValue where it cannot be."""
    if value is None:
        if not column.nullable and not column.primary_key:
            raise _BadValue(f"{column.name} is missing")
        return None
    kind = column.type
    if isinstance(kind, Boolean):
        if not isinstance(value, bool):
            raise _BadValue(f"{column.name} is not true or false")
        return value
    if isinstance(kind, Integer):
        if isinstance(value, bool) or not isinstance(value, int):
            raise _BadValue(f"{column.name} is not a whole number")
        return value
    if isinstance(kind, Float):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise _BadValue(f"{column.name} is not a number")
        return float(value)
    # Before String: an Enum column is a String column too. The file holds
    # the enum's value (export writes .value); the column takes the member.
    if isinstance(kind, Enum) and kind.enum_class is not None:
        try:
            return kind.enum_class(value)
        except (ValueError, TypeError):
            raise _BadValue(f"{column.name} {value!r} is not a value this app knows")
    if isinstance(kind, (String, Text)):
        if not isinstance(value, str):
            raise _BadValue(f"{column.name} is not text")
        length = getattr(kind, "length", None)
        if length and len(value) > length:
            raise _BadValue(f"{column.name} is longer than {length} characters")
        return value
    if isinstance(kind, JSON):
        return value
    raise _BadValue(f"{column.name} has a type the venue file does not carry")  # pragma: no cover


def _row_values(model, document: Dict[str, Any], names: List[str]) -> Dict[str, Any]:
    """Every column the file holds, set explicitly (nulls too). A column the
    file does not hold (an older file) takes the column's default; one with no
    default that may not be null makes the row unreadable."""
    columns = model.__table__.columns
    out: Dict[str, Any] = {}
    for name in names:
        column = columns[name]
        if name in document:
            out[name] = column_value(column, document[name])
        elif column.default is None and not column.nullable:
            raise _BadValue(f"{name} is missing")
    return out


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------

@dataclass
class ImportSummary:
    rig_id: int
    rig_name: str
    name_in_file: str
    fixtures_in_file: int
    fixtures_imported: int = 0
    skipped: List[Dict[str, Any]] = field(default_factory=list)
    warnings: List[Dict[str, Any]] = field(default_factory=list)
    # Library profiles fixtures were patched to; profiles added from the file
    # are not counted here but in profiles_added.
    profiles_matched: int = 0
    profiles_added_names: List[str] = field(default_factory=list)
    groups: int = 0
    focus_targets: int = 0
    room_shell: bool = False
    stage_plot: bool = False
    stage_plot_calibrated: bool = False
    format_version: int = FORMAT_VERSION
    app_version: Optional[str] = None
    exported_at: Optional[str] = None
    # The file's settings section, checked; never applied by the load.
    # The endpoint turns `settings_found` into `suggested_settings`.
    settings_found: Dict[str, Any] = field(default_factory=dict)
    settings_ignored: List[Dict[str, str]] = field(default_factory=list)
    suggested_settings: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "rig_id": self.rig_id,
            "rig_name": self.rig_name,
            "name_in_file": self.name_in_file,
            "renamed": self.rig_name != self.name_in_file,
            "fixtures_in_file": self.fixtures_in_file,
            "fixtures_imported": self.fixtures_imported,
            "fixtures_skipped": len(self.skipped),
            "profiles_matched": self.profiles_matched,
            "profiles_added": len(self.profiles_added_names),
            "profiles_added_names": self.profiles_added_names,
            "groups": self.groups,
            "focus_targets": self.focus_targets,
            "room_shell": self.room_shell,
            "stage_plot": self.stage_plot,
            "stage_plot_calibrated": self.stage_plot_calibrated,
            "skipped": self.skipped,
            "warnings": self.warnings,
            "format_version": self.format_version,
            "app_version": self.app_version,
            "exported_at": self.exported_at,
            "suggested_settings": self.suggested_settings,
            "settings_ignored": self.settings_ignored,
        }


async def unused_name(db: AsyncSession, wanted: str) -> str:
    """The name, or the name with "(imported)" and then a number, whichever no rig has yet."""
    limit = Rig.__table__.columns["name"].type.length or 255
    wanted = (wanted or "").strip() or "Imported venue"
    taken = set((await db.execute(select(Rig.name))).scalars().all())
    if wanted not in taken:
        return wanted
    n = 1
    while True:
        suffix = " (imported)" if n == 1 else f" (imported {n})"
        candidate = wanted[: limit - len(suffix)] + suffix
        if candidate not in taken:
            return candidate
        n += 1


def _text(ref: Dict[str, Any], key: str) -> Optional[str]:
    value = ref.get(key)
    return value.strip() if isinstance(value, str) and value.strip() else None


async def match_profile(db: AsyncSession, ref: Any) -> Tuple[Optional[Fixture], str]:
    """The library profile a reference names, and how it was found or why it was not.

    Exact matches only, in this order: GDTF id, library source and source id,
    then manufacturer and model ignoring case. Ties go to the lowest id. A
    near match is not a match: the wrong profile means the wrong channels.
    """
    if not isinstance(ref, dict):
        return None, "the file names no fixture profile for it"
    gdtf_id = _text(ref, "gdtf_id")
    if gdtf_id:
        found = (await db.execute(
            select(Fixture).where(Fixture.gdtf_id == gdtf_id).order_by(Fixture.id).limit(1)
        )).scalars().first()
        if found:
            return found, "gdtf_id"
    source, source_id = _text(ref, "source"), _text(ref, "source_id")
    if source and source_id:
        found = (await db.execute(
            select(Fixture).where(Fixture.source == source, Fixture.source_id == source_id)
            .order_by(Fixture.id).limit(1)
        )).scalars().first()
        if found:
            return found, "source_id"
    manufacturer, model = _text(ref, "manufacturer"), _text(ref, "model")
    if manufacturer and model:
        found = (await db.execute(
            select(Fixture).where(
                func.lower(Fixture.manufacturer) == manufacturer.lower(),
                func.lower(Fixture.model) == model.lower(),
            ).order_by(Fixture.id).limit(1)
        )).scalars().first()
        if found:
            return found, "manufacturer_model"
        return None, f"no fixture profile {manufacturer} {model} in this fixture library"
    return None, "the file names no manufacturer and model for its profile"


async def match_mode(db: AsyncSession, profile: Fixture, ref: Any) -> Tuple[Optional[FixtureMode], Optional[str]]:
    """The profile's mode of that name and channel count, or None and why."""
    if ref is None:
        return None, None
    if not isinstance(ref, dict) or not _text(ref, "name"):
        return None, "the file's mode for it has no name"
    name = _text(ref, "name")
    count = ref.get("channel_count")
    modes = (await db.execute(
        select(FixtureMode).where(FixtureMode.fixture_id == profile.id).order_by(FixtureMode.id)
    )).scalars().all()
    for exact in (True, False):
        for mode in modes:
            same = mode.name == name if exact else mode.name.lower() == name.lower()
            if same and (count is None or mode.channel_count == count):
                return mode, None
    return None, (
        f"mode {name!r} ({count} ch) is not on {profile.manufacturer} {profile.model} in this library; "
        "imported with no mode set, so check the patch"
    )


# ---------------------------------------------------------------------------
# Fixture profiles the file carries
# ---------------------------------------------------------------------------

@dataclass
class EmbeddedProfile:
    """A profile from the file, every value checked, nothing written yet."""
    values: Dict[str, Any]
    modes: List[Tuple[Dict[str, Any], List[Dict[str, Any]]]]


_INT_LIMIT = 2 ** 31


def _storable(model, values: Dict[str, Any], where: str = "") -> None:
    """Values the database can hold: small JSON, whole numbers that fit, text
    that encodes (JSON can spell a lone surrogate, which no database stores)."""
    for name, value in values.items():
        if value is None:
            continue
        kind = model.__table__.columns[name].type
        if isinstance(kind, JSON):
            try:
                size = len(json.dumps(value, default=str).encode("utf-8"))
            except UnicodeEncodeError:
                raise _BadValue(f"{where}{name} holds text that cannot be stored")
            if size > MAX_PROFILE_JSON_CHARS:
                raise _BadValue(f"{where}{name} is too large")
        elif isinstance(value, int) and not isinstance(value, bool) and not -_INT_LIMIT <= value < _INT_LIMIT:
            raise _BadValue(f"{where}{name} is too large a number")
        elif isinstance(value, str):
            try:
                value.encode("utf-8")
            except UnicodeEncodeError:
                raise _BadValue(f"{where}{name} holds text that cannot be stored")


def _in_range(values: Dict[str, Any], name: str, low: int, high: int, where: str) -> None:
    value = values.get(name)
    if value is not None and not low <= value <= high:
        raise _BadValue(f"{where}{name} {value} is outside {low} to {high}")


def embedded_profile(doc: Any) -> EmbeddedProfile:
    """The profile, its modes and their channels as the tables take them.

    _BadValue says what is wrong. Everything is checked here, before anything
    is written, so a bad profile cannot leave half a profile in the library.
    """
    if not isinstance(doc, dict):
        raise _BadValue("it is not an object")
    values = _row_values(Fixture, doc, profile_columns())
    for name in ("manufacturer", "model"):
        if not (values.get(name) or "").strip():
            raise _BadValue(f"it has no {name}")
    _storable(Fixture, values)

    modes_doc = doc.get("modes", [])
    if not isinstance(modes_doc, list):
        raise _BadValue("modes is not a list")
    if len(modes_doc) > MAX_MODES_PER_PROFILE:
        raise _BadValue(f"it has more than {MAX_MODES_PER_PROFILE} modes")

    modes = []
    for m, mode_doc in enumerate(modes_doc, start=1):
        where = f"mode {m}: "
        if not isinstance(mode_doc, dict):
            raise _BadValue(f"mode {m} is not an object")
        try:
            mode_values = _row_values(FixtureMode, mode_doc, mode_columns())
        except _BadValue as e:
            raise _BadValue(f"{where}{e}")
        if not (mode_values.get("name") or "").strip():
            raise _BadValue(f"mode {m} has no name")
        _storable(FixtureMode, mode_values, f"mode {m}: ")
        where = f"mode {mode_values['name']!r}: "
        count = mode_values["channel_count"]
        if not 1 <= count <= MAX_DMX_CHANNELS:
            raise _BadValue(f"{where}channel_count {count} is outside 1 to {MAX_DMX_CHANNELS}")

        channels_doc = mode_doc.get("channels", [])
        if not isinstance(channels_doc, list):
            raise _BadValue(f"{where}channels is not a list")
        if len(channels_doc) > count:
            raise _BadValue(f"{where}it lists {len(channels_doc)} channels for a {count} channel mode")
        channels = []
        numbers = set()
        for c, channel_doc in enumerate(channels_doc, start=1):
            if not isinstance(channel_doc, dict):
                raise _BadValue(f"{where}channel {c} is not an object")
            try:
                channel_values = _row_values(FixtureChannel, channel_doc, channel_columns())
            except _BadValue as e:
                raise _BadValue(f"{where}channel {c}: {e}")
            number = channel_values["channel_number"]
            if not 1 <= number <= count:
                raise _BadValue(f"{where}channel_number {number} is outside 1 to {count}")
            if number in numbers:
                raise _BadValue(f"{where}channel {number} is listed twice")
            numbers.add(number)
            at = f"{where}channel {number}: "
            for name in ("default_value", "min_value", "max_value"):
                _in_range(channel_values, name, 0, 255, at)
            low, high = channel_values.get("min_value"), channel_values.get("max_value")
            if low is not None and high is not None and low > high:
                raise _BadValue(f"{at}min_value is above max_value")
            _in_range(channel_values, "coarse_channel", 1, count, at)
            _storable(FixtureChannel, channel_values, at)
            channels.append(channel_values)
        modes.append((mode_values, channels))
    return EmbeddedProfile(values=values, modes=modes)


def embedded_profiles_by_key(profiles: Any) -> Dict[str, Any]:
    """The file's profiles by their in-file key. A key used twice names no
    single profile, so it maps to None and its fixtures are left out."""
    out: Dict[str, Any] = {}
    for doc in profiles or []:
        key = doc.get("key") if isinstance(doc, dict) else None
        if not isinstance(key, str) or not key:
            continue
        out[key] = None if key in out else doc
    return out


def _provenance(values: Dict[str, Any]) -> Optional[str]:
    """Where the profile came from on the PC that saved the file, kept as text.

    Not the original source and source id: those name a library (OFL, the
    bundled set) this row did not come from, and other code looks rows up by
    them.
    """
    source, source_id = values.get("source"), values.get("source_id")
    if source == VENUE_FILE_SOURCE:
        return source_id  # already where it first came from; do not chain on re-export
    if not source and not source_id:
        return None
    limit = Fixture.__table__.columns["source_id"].type.length or 255
    return f"{source or ''}:{source_id or ''}"[:limit]


async def add_embedded_profile(db: AsyncSession, embedded: EmbeddedProfile) -> Fixture:
    """Write the profile, its modes and channels as a new library row."""
    values = dict(embedded.values)
    values.update(
        source=VENUE_FILE_SOURCE,
        source_id=_provenance(embedded.values),
        # The bundled set is seeded and backfilled by source id; this row is not part of it.
        is_bundled=False,
    )
    async with db.begin_nested():
        profile = Fixture(**values)
        db.add(profile)
        await db.flush()
        for mode_values, channels in embedded.modes:
            mode = FixtureMode(fixture_id=profile.id, **mode_values)
            db.add(mode)
            await db.flush()
            for channel_values in channels:
                db.add(FixtureChannel(mode_id=mode.id, **channel_values))
        await db.flush()
    return profile


async def profile_from_file(db: AsyncSession, doc: Any) -> Tuple[Optional[Fixture], str, bool]:
    """(profile, reason, added) for a profile the library did not match by the
    fixture's reference: the library's profile if the file's own definition
    names one exactly, else a new one from the file, else None and why."""
    try:
        embedded = embedded_profile(doc)
    except _BadValue as e:
        return None, f"its fixture profile in the file cannot be used: {e}", False
    found, how = await match_profile(db, embedded.values)
    if found is not None:
        return found, how, False
    try:
        profile = await add_embedded_profile(db, embedded)
    except Exception:
        # A backstop: everything is checked first. The savepoint has undone
        # this profile's rows; the rest of the load goes on.
        logger.exception("venue file: a checked fixture profile could not be written")
        return None, "its fixture profile in the file could not be added to this fixture library", False
    return profile, "added", True


def _fixture_label(entry: Any, index: int) -> str:
    if isinstance(entry, dict) and isinstance(entry.get("name"), str) and entry["name"]:
        return entry["name"]
    return f"Fixture {index + 1} in the file"


async def import_venue_file(db: AsyncSession, parsed: ParsedVenue) -> ImportSummary:
    """Write the file as a new rig. Flushes; the request's session commits."""
    document = parsed.document
    rig_doc = document["rig"]

    try:
        rig_values = _row_values(Rig, rig_doc, [n for n in rig_columns() if n != "name"])
    except _BadValue as e:
        raise VenueFileError(f"This venue file is damaged: the rig's {e}.")
    name_in_file = rig_doc.get("name") if isinstance(rig_doc.get("name"), str) else ""

    plot_type = None
    stage_entry = document.get("stage_plot")
    if parsed.plot_image is not None:
        plot_type = plot.sniff(parsed.plot_image)
        if plot_type not in plot.IMAGE_TYPES:
            raise VenueFileError("This venue file is damaged: the stage plot is not a PNG, JPEG or WebP image.")
        try:
            width, height = plot.image_size(parsed.plot_image, plot_type)
        except plot.StagePlotError as e:
            raise VenueFileError(f"The stage plot in this venue file cannot be read. {e}")
        calibration = stage_entry.get("calibration")
        if calibration is not None and not isinstance(calibration, dict):
            raise VenueFileError("This venue file is damaged: the stage plot calibration is not an object.")
        filename = stage_entry.get("filename")
        if filename is not None and not isinstance(filename, str):
            raise VenueFileError("This venue file is damaged: the stage plot filename is not text.")

    rig = Rig(
        name=await unused_name(db, name_in_file),
        is_active=await new_rig_is_active(db),
        **rig_values,
    )
    db.add(rig)
    await db.flush()

    fixtures = document.get("fixtures", [])
    summary = ImportSummary(
        rig_id=rig.id,
        rig_name=rig.name,
        name_in_file=name_in_file,
        fixtures_in_file=len(fixtures),
        format_version=document["format_version"],
        app_version=document.get("app_version") if isinstance(document.get("app_version"), str) else None,
        exported_at=document.get("exported_at") if isinstance(document.get("exported_at"), str) else None,
    )
    found, summary.settings_ignored = venue_settings.read_settings(document.get("settings"))
    summary.settings_found = {name: value for name, value in found.items() if value is not None}

    profiles: Dict[str, Tuple[Optional[Fixture], str]] = {}
    embedded = embedded_profiles_by_key(document.get("profiles"))
    # Per in-file key, so every fixture of one profile shares one new row.
    from_file: Dict[str, Tuple[Optional[Fixture], str, bool]] = {}
    added_profiles: List[Fixture] = []
    matched_profiles = set()
    groups = set()
    names = fixture_columns()
    for index, entry in enumerate(fixtures):
        label = _fixture_label(entry, index)
        if not isinstance(entry, dict):
            summary.skipped.append({"index": index, "name": label, "reason": "the entry is not an object"})
            continue
        try:
            values = _row_values(RigFixture, entry, names)
        except _BadValue as e:
            summary.skipped.append({"index": index, "name": label, "reason": str(e)})
            continue
        if not 1 <= values["dmx_address"] <= 512 or (values.get("universe") or 0) < 0:
            summary.skipped.append({"index": index, "name": label, "reason": "its DMX universe or address is out of range"})
            continue

        ref = entry.get("profile")
        key = json.dumps(ref, sort_keys=True, default=str)
        if key not in profiles:
            profiles[key] = await match_profile(db, ref)
        profile, how = profiles[key]
        # Only when the library has no such profile: the one the file carries.
        embedded_key = ref.get("key") if isinstance(ref, dict) else None
        if profile is None and isinstance(embedded_key, str) and embedded_key in embedded:
            if embedded_key not in from_file:
                doc = embedded[embedded_key]
                if doc is None:
                    from_file[embedded_key] = (None, "the file holds two fixture profiles under one key", False)
                else:
                    from_file[embedded_key] = await profile_from_file(db, doc)
                    added_profile, _, added = from_file[embedded_key]
                    if added:
                        added_profiles.append(added_profile)
            profile, how, _ = from_file[embedded_key]
        if profile is None:
            summary.skipped.append({"index": index, "name": label, "reason": how})
            continue
        if profile.id not in {p.id for p in added_profiles}:
            matched_profiles.add(profile.id)

        mode, mode_problem = await match_mode(db, profile, entry.get("mode"))
        if mode_problem:
            summary.warnings.append({"index": index, "name": label, "warning": mode_problem})

        db.add(RigFixture(rig_id=rig.id, fixture_id=profile.id, mode_id=mode.id if mode else None, **values))
        summary.fixtures_imported += 1
        if values.get("group_name"):
            groups.add(values["group_name"])

    if parsed.plot_image is not None:
        db.add(RigStagePlot(
            rig_id=rig.id,
            filename=stage_entry.get("filename"),
            content_type=plot_type,
            byte_size=len(parsed.plot_image),
            width_px=width,
            height_px=height,
            data=parsed.plot_image,
            calibration=stage_entry.get("calibration"),
        ))
        summary.stage_plot = True
        summary.stage_plot_calibrated = stage_entry.get("calibration") is not None

    await db.flush()
    summary.profiles_matched = len(matched_profiles)
    summary.profiles_added_names = [f"{p.manufacturer} {p.model}" for p in added_profiles]
    summary.groups = len(groups)
    summary.focus_targets = len(rig.focus_targets) if isinstance(rig.focus_targets, list) else 0
    summary.room_shell = bool(rig.room_shell)
    return summary
