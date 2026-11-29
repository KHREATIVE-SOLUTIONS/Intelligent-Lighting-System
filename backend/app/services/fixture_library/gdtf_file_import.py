"""
GDTF File Import (library)
==========================

Adding GDTF fixture profiles to the fixture library from files the operator
has on hand, with the same contract as the OFL file import: every file is
checked before anything is written, duplicates are skipped (or replaced in
place, keeping the profile id), and channels this build cannot map are
reported as warnings.

The parsing is `gdtf_parser.parse_gdtf`, the one the rig import and the venue
import use; this module only adds the checks an upload needs (size, archive
integrity, a description with at least one DMX mode) and names the file in
every error. The writes reuse the OFL file import's create/replace path.
"""

import io
import zipfile
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.fixture import Fixture, FixtureMode
from app.services.fixture_library import ofl_file_import
from app.services.fixture_library.gdtf_parser import parse_gdtf

# GDTF archives carry 3D models and thumbnails, so they are far larger than an
# OFL definition; real ones run from a few hundred KB to a few tens of MB.
MAX_GDTF_FILE_BYTES = 50 * 1024 * 1024
# The description is the only member inflated; refuse one that would not be a
# fixture description (and a zip bomb posing as one).
MAX_DESCRIPTION_BYTES = 16 * 1024 * 1024

UNKNOWN = "Unknown"


class GDTFFileError(ValueError):
    """An uploaded file is not a usable GDTF fixture."""

    def __init__(self, filename: str, reason: str):
        super().__init__(f"{filename}: {reason}")
        self.filename = filename
        self.reason = reason


@dataclass
class ParsedGDTFFile:
    filename: str
    fixture_data: Dict[str, Any]
    warnings: List[str] = field(default_factory=list)

    @property
    def manufacturer(self) -> str:
        return self.fixture_data["manufacturer"]

    @property
    def model(self) -> str:
        return self.fixture_data["model"]

    @property
    def gdtf_id(self) -> Optional[str]:
        return self.fixture_data.get("gdtf_id")


def _check_archive(filename: str, content: bytes) -> None:
    """Refuse what `parse_gdtf` would only half-diagnose, naming the file."""
    if len(content) > MAX_GDTF_FILE_BYTES:
        raise GDTFFileError(filename, f"file is larger than {MAX_GDTF_FILE_BYTES // (1024 * 1024)} MB")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            members = [
                info for info in zf.infolist()
                if info.filename.lower().rsplit("/", 1)[-1] == "description.xml"
            ]
            if not members:
                raise GDTFFileError(filename, "no description.xml in the archive; is it a GDTF file?")
            # parse_gdtf reads the first match; check that one.
            if members[0].file_size > MAX_DESCRIPTION_BYTES:
                raise GDTFFileError(
                    filename,
                    f"description.xml is larger than {MAX_DESCRIPTION_BYTES // (1024 * 1024)} MB",
                )
    except zipfile.BadZipFile:
        raise GDTFFileError(filename, "not a valid GDTF file (a GDTF is a zip archive)")


def _unmapped_warnings(modes: List[Dict[str, Any]]) -> List[str]:
    """One warning per attribute this build has no meaning for, naming its modes."""
    unknown: Dict[str, List[str]] = {}
    for mode in modes:
        for channel in mode.get("channels") or []:
            if channel.get("is_fine") or channel.get("attribute_known", True):
                continue
            attribute = channel.get("attribute") or channel.get("name") or ""
            names = unknown.setdefault(attribute or f"channel {channel.get('channel_number')}", [])
            if mode["name"] not in names:
                names.append(mode["name"])
    return [
        f"'{attribute}' (mode {', '.join(repr(m) for m in mode_names)}) could not be mapped to a "
        "channel type; it is kept as a generic channel and never driven"
        for attribute, mode_names in unknown.items()
    ]


def parse_gdtf_file(filename: str, content: bytes) -> ParsedGDTFFile:
    """Parse one uploaded GDTF for the library. Raises GDTFFileError on unusable input."""
    _check_archive(filename, content)
    try:
        data = parse_gdtf(content)
    except ValueError as e:
        raise GDTFFileError(filename, str(e))
    except (zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError, RuntimeError,
            EOFError, OSError) as e:
        # A corrupt member, an encrypted entry, an unsupported compression.
        raise GDTFFileError(filename, f"the archive could not be read ({type(e).__name__}: {e})")
    except (AttributeError, KeyError, TypeError) as e:
        raise GDTFFileError(filename, f"not a valid GDTF description ({type(e).__name__}: {e})")

    if not data.get("modes"):
        raise GDTFFileError(filename, "no DMX mode with any channel; nothing to patch")

    warnings: List[str] = []
    data["manufacturer"] = (data.get("manufacturer") or "").strip() or UNKNOWN
    data["model"] = (data.get("model") or "").strip() or UNKNOWN
    if data["manufacturer"] == UNKNOWN:
        warnings.append("The file does not name its manufacturer; imported under 'Unknown'.")
    if data["model"] == UNKNOWN:
        warnings.append("The file does not name its fixture; imported as 'Unknown'.")
    data["gdtf_file"] = filename
    warnings.extend(_unmapped_warnings(data["modes"]))
    return ParsedGDTFFile(filename=filename, fixture_data=data, warnings=warnings)


async def find_duplicate(db: AsyncSession, parsed: ParsedGDTFFile) -> Optional[Fixture]:
    """A library profile with the same GDTF id, or the same manufacturer and name.

    A GDTF id match wins: the column is unique, so writing this file's id onto
    any other row would fail.
    """
    by_name = (
        (func.lower(Fixture.manufacturer) == parsed.manufacturer.lower())
        & (func.lower(Fixture.model) == parsed.model.lower())
    )
    match = or_(by_name, Fixture.gdtf_id == parsed.gdtf_id) if parsed.gdtf_id else by_name
    order = [Fixture.id]
    if parsed.gdtf_id:
        order.insert(0, (Fixture.gdtf_id == parsed.gdtf_id).desc())
    result = await db.execute(
        select(Fixture)
        .where(match)
        .options(selectinload(Fixture.modes).selectinload(FixtureMode.channels))
        .order_by(*order)
        .limit(1)
    )
    return result.scalars().first()


async def _gdtf_id_owner(db: AsyncSession, gdtf_id: Optional[str]) -> Optional[int]:
    if not gdtf_id:
        return None
    result = await db.execute(select(Fixture.id).where(Fixture.gdtf_id == gdtf_id).limit(1))
    return result.scalar_one_or_none()


def _stamp(fixture: Fixture, parsed: ParsedGDTFFile, gdtf_id: Optional[str]) -> None:
    fixture.gdtf_id = gdtf_id
    fixture.gdtf_file = parsed.filename
    fixture.source = "gdtf"
    fixture.source_id = None


async def create_profile(db: AsyncSession, parsed: ParsedGDTFFile) -> Fixture:
    fixture = await ofl_file_import.create_profile(db, parsed)  # duck-typed on fixture_data
    _stamp(fixture, parsed, parsed.gdtf_id)
    await db.flush()
    return fixture


async def replace_blocker(db: AsyncSession, existing: Fixture, parsed: ParsedGDTFFile) -> Optional[str]:
    return await ofl_file_import.replace_blocker(db, existing, parsed)


async def replace_profile(db: AsyncSession, existing: Fixture, parsed: ParsedGDTFFile) -> Fixture:
    """Rewrite a profile in place, keeping its id; call `replace_blocker` first."""
    owner = await _gdtf_id_owner(db, parsed.gdtf_id)
    gdtf_id = parsed.gdtf_id if owner in (None, existing.id) else None
    if parsed.gdtf_id and gdtf_id is None:
        parsed.warnings.append(
            f"GDTF id {parsed.gdtf_id} already belongs to library profile {owner}; "
            "this profile was replaced without it."
        )
    fixture = await ofl_file_import.replace_profile(db, existing, parsed)
    _stamp(fixture, parsed, gdtf_id)
    await db.flush()
    return fixture
