"""
OFL File Import
===============

Importing Open Fixture Library definitions from files the operator has on hand,
for a venue patch that names a fixture the library lacks when no GDTF exists.
Nothing here touches the network: the definition is the uploaded file, and the
bundled offline snapshot is consulted only to put a manufacturer name to it.

The conversion itself is the same one catalog imports use
(`convert_ofl_to_internal`), so a fixture imported from a file and the same
fixture patched from the catalog end up with identical profiles.
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.fixture import Fixture, FixtureMode
from app.models.rig import RigFixture
from app.services.fixture_library.importer import library_channel, library_fixture
from app.services.fixture_library.ofl_client import (
    _humanise_key,
    convert_ofl_to_internal,
    ofl_conversion_warnings,
)
from app.services.fixture_library.ofl_snapshot import OFLSnapshot

# The same ceiling the online client puts on one definition.
MAX_OFL_FILE_BYTES = 4 * 1024 * 1024

UNKNOWN_MANUFACTURER = "Unknown"

_KEY_RE = re.compile(r"[a-z0-9][a-z0-9._-]*")

# Profile columns a replace rewrites; the row id and everything else stay.
_REPLACED_COLUMNS = (
    "manufacturer", "model", "fixture_type", "weight", "power", "beam_angle",
    "has_rgb", "has_cmy", "has_color_wheel", "source", "source_id", "categories",
)


class OFLFileError(ValueError):
    """An uploaded file is not a usable OFL fixture definition."""

    def __init__(self, filename: str, reason: str):
        super().__init__(f"{filename}: {reason}")
        self.filename = filename
        self.reason = reason


@dataclass
class ParsedOFLFile:
    filename: str
    fixture_data: Dict[str, Any]
    warnings: List[str] = field(default_factory=list)

    @property
    def manufacturer(self) -> str:
        return self.fixture_data["manufacturer"]

    @property
    def model(self) -> str:
        return self.fixture_data["model"]


def _as_key(text: Any) -> Optional[str]:
    candidate = str(text or "").strip().lower()
    return candidate if _KEY_RE.fullmatch(candidate) else None


def _load_definition(filename: str, content: bytes) -> Dict[str, Any]:
    if len(content) > MAX_OFL_FILE_BYTES:
        raise OFLFileError(filename, f"file is larger than {MAX_OFL_FILE_BYTES // (1024 * 1024)} MB")
    try:
        data = json.loads(content.decode("utf-8-sig"))
    except UnicodeDecodeError:
        raise OFLFileError(filename, "file is not UTF-8 text")
    except json.JSONDecodeError as e:
        raise OFLFileError(filename, f"invalid JSON ({e.msg} at line {e.lineno} column {e.colno})")

    if not isinstance(data, dict):
        raise OFLFileError(filename, "expected one OFL fixture definition (a JSON object)")
    if not isinstance(data.get("name"), str) or not data["name"].strip():
        raise OFLFileError(filename, "missing the fixture 'name'")

    modes = data.get("modes")
    if not isinstance(modes, list) or not modes:
        raise OFLFileError(filename, "missing 'modes': an OFL fixture must list at least one mode")
    for index, mode in enumerate(modes, start=1):
        if not isinstance(mode, dict) or not isinstance(mode.get("channels"), list):
            raise OFLFileError(filename, f"mode {index} has no 'channels' list")
    if not isinstance(data.get("availableChannels") or {}, dict):
        raise OFLFileError(filename, "'availableChannels' must be an object")
    return data


def _manufacturer(
    data: Dict[str, Any],
    fixture_key: Optional[str],
    fallback: Optional[str],
    snapshot: Optional[OFLSnapshot],
    warnings: List[str],
) -> Tuple[str, Optional[str]]:
    """(manufacturer name, manufacturer key if one is actually known)."""
    named = data.get("manufacturer")
    if isinstance(named, dict):
        named = named.get("name")
    named = named.strip() if isinstance(named, str) else ""

    mfr_key = _as_key(data.get("manufacturerKey"))
    if mfr_key:
        resolved = snapshot.manufacturer_name(mfr_key) if snapshot else None
        return named or resolved or _humanise_key(mfr_key), mfr_key
    if named:
        return named, None
    if fallback and fallback.strip():
        return fallback.strip(), None

    if snapshot is not None and fixture_key:
        # A generic file name ("led-par-56") may belong to another maker's
        # fixture; only an owner whose definition carries this file's name is
        # the same fixture. Claiming the wrong one would also claim its key,
        # and with replace, overwrite that maker's profile.
        name = str(data.get("name") or "").strip().lower()
        owners = [
            key for key in snapshot.manufacturers_of(fixture_key)
            if str((snapshot.get(key, fixture_key) or {}).get("name") or "").strip().lower() == name
        ]
        if len(owners) == 1:
            key = owners[0]
            return snapshot.manufacturer_name(key) or _humanise_key(key), key
        if len(owners) > 1:
            warnings.append(
                f"The file does not name its manufacturer and '{fixture_key}' exists for "
                f"several in the offline library ({', '.join(owners)}); imported under "
                "'Unknown'. Enter the manufacturer and import again with replace."
            )
            return UNKNOWN_MANUFACTURER, None

    warnings.append(
        "The file does not name its manufacturer; imported under 'Unknown'. Enter the "
        "manufacturer and import again with replace."
    )
    return UNKNOWN_MANUFACTURER, None


def parse_ofl_file(
    filename: str,
    content: bytes,
    manufacturer: Optional[str] = None,
    snapshot: Optional[OFLSnapshot] = None,
) -> ParsedOFLFile:
    """Convert one uploaded OFL definition. Raises OFLFileError on unusable input.

    `manufacturer` is used only when the file does not name one itself.
    """
    data = _load_definition(filename, content)
    warnings: List[str] = []

    fixture_key = _as_key(data.get("fixtureKey")) or _as_key(PurePath(filename).stem)
    mfr_name, mfr_key = _manufacturer(data, fixture_key, manufacturer, snapshot, warnings)

    try:
        converted = convert_ofl_to_internal(
            data, mfr_key or "", fixture_key or "", manufacturer_name=mfr_name
        )
        conversion_warnings = ofl_conversion_warnings(data)
    except (AttributeError, KeyError, TypeError, ValueError) as e:
        # Valid JSON shaped unlike the OFL schema (a list where an object
        # belongs): the operator needs the file named, not a server error.
        raise OFLFileError(filename, f"not a valid OFL fixture definition ({type(e).__name__}: {e})")
    converted["model"] = data["name"].strip()
    # A catalog key is only claimed when both halves are real, so catalog
    # imports (which dedupe on it) are never matched to a guess.
    converted["source_id"] = f"{mfr_key}/{fixture_key}" if mfr_key and fixture_key else None

    if not any(mode["channels"] for mode in converted["modes"]):
        raise OFLFileError(filename, "no mode lists any channel")

    warnings.extend(conversion_warnings)
    return ParsedOFLFile(filename=filename, fixture_data=converted, warnings=warnings)


async def find_duplicate(db: AsyncSession, parsed: ParsedOFLFile) -> Optional[Fixture]:
    """A library profile with the same manufacturer and name (or OFL key)."""
    match = (
        (func.lower(Fixture.manufacturer) == parsed.manufacturer.lower())
        & (func.lower(Fixture.model) == parsed.model.lower())
    )
    source_id = parsed.fixture_data.get("source_id")
    if source_id:
        match = or_(match, Fixture.source_id == source_id)
    if parsed.manufacturer.lower() != UNKNOWN_MANUFACTURER.lower():
        # The recovery for a file imported without a manufacturer is to import
        # it again naming one: that must find the "Unknown" row, not add a twin.
        match = or_(match, (
            (func.lower(Fixture.manufacturer) == UNKNOWN_MANUFACTURER.lower())
            & (func.lower(Fixture.model) == parsed.model.lower())
            & (Fixture.source == "ofl")
        ))
    result = await db.execute(
        select(Fixture)
        .where(match)
        # Channels too: a replace cascades their delete, and an async session
        # cannot lazy-load them mid-flush.
        .options(selectinload(Fixture.modes).selectinload(FixtureMode.channels))
        # A profile under this very manufacturer outranks an "Unknown" one.
        .order_by(
            (func.lower(Fixture.manufacturer) == parsed.manufacturer.lower()).desc(),
            Fixture.id,
        )
        .limit(1)
    )
    return result.scalars().first()


async def _add_modes(db: AsyncSession, fixture_id: int, modes_data: List[Dict[str, Any]]) -> List[FixtureMode]:
    modes = []
    for mode_data in modes_data:
        mode = FixtureMode(
            fixture_id=fixture_id,
            name=mode_data["name"],
            channel_count=mode_data["channel_count"],
        )
        db.add(mode)
        await db.flush()
        for ch_data in mode_data.get("channels", []):
            db.add(library_channel(mode.id, ch_data))
        modes.append(mode)
    await db.flush()
    return modes


async def create_profile(db: AsyncSession, parsed: ParsedOFLFile) -> Fixture:
    data = dict(parsed.fixture_data)
    modes_data = data.pop("modes", [])
    fixture = library_fixture(data)
    db.add(fixture)
    await db.flush()
    await _add_modes(db, fixture.id, modes_data)
    return fixture


async def replace_blocker(db: AsyncSession, existing: Fixture, parsed: ParsedOFLFile) -> Optional[str]:
    """Why replacing `existing` would break a patched rig fixture, or None."""
    old_names = {mode.id: mode.name for mode in existing.modes}
    if not old_names:
        return None
    result = await db.execute(
        select(RigFixture.mode_id).where(RigFixture.mode_id.in_(list(old_names))).distinct()
    )
    patched = {old_names[mode_id] for (mode_id,) in result.all()}
    new_names = {mode["name"] for mode in parsed.fixture_data["modes"]}
    missing = sorted(patched - new_names)
    if missing:
        return (
            f"not replaced: rig fixtures are patched in mode(s) {', '.join(repr(m) for m in missing)}, "
            "which the new file does not have"
        )
    return None


async def replace_profile(db: AsyncSession, existing: Fixture, parsed: ParsedOFLFile) -> Fixture:
    """Rewrite a profile in place, keeping its id so patched rig fixtures follow.

    Call `replace_blocker` first. Rig fixtures move to the new mode of the same
    name before the old modes go, so no patch is left pointing at a deleted mode.
    """
    data = dict(parsed.fixture_data)
    modes_data = data.pop("modes", [])
    fresh = library_fixture(data)
    for column in _REPLACED_COLUMNS:
        setattr(existing, column, getattr(fresh, column))
    for column in ("pan_range", "tilt_range"):
        if data.get(column) is not None:
            setattr(existing, column, data[column])
    # The content no longer comes from a GDTF; a stale GDTF id would block one.
    existing.gdtf_id = None
    existing.gdtf_file = None

    old_modes = list(existing.modes)
    new_modes = await _add_modes(db, existing.id, modes_data)
    new_by_name = {mode.name: mode.id for mode in new_modes}

    for old in old_modes:
        result = await db.execute(select(RigFixture).where(RigFixture.mode_id == old.id))
        for rig_fixture in result.scalars().all():
            rig_fixture.mode_id = new_by_name[old.name]
    await db.flush()

    for old in old_modes:
        existing.modes.remove(old)
        await db.delete(old)
    await db.flush()
    # The new modes were added by fixture_id, so the loaded collection does not
    # hold them; drop it so the next load in this session reads the table.
    db.expire(existing, ["modes"])
    return existing
