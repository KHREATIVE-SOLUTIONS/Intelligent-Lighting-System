"""
Fixtures API Endpoints
======================

CRUD operations for the fixture library.
"""

import asyncio
from typing import List, Optional
from fastapi import APIRouter, Depends, Form, HTTPException, Query, UploadFile, File
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload

from app.db.database import get_db
from app.models.fixture import Fixture, FixtureMode, FixtureChannel, FixtureType, ChannelType
from app.schemas.fixture import (
    FixtureCreate, FixtureUpdate, FixtureResponse, FixtureListResponse,
    FixtureModeCreate, FixtureModeResponse,
)

router = APIRouter()


@router.get("/", response_model=FixtureListResponse)
async def list_fixtures(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    manufacturer: Optional[str] = None,
    fixture_type: Optional[FixtureType] = None,
    search: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """List all fixtures in the library with pagination."""
    query = select(Fixture).options(
        selectinload(Fixture.modes).selectinload(FixtureMode.channels)
    )

    if manufacturer:
        query = query.where(Fixture.manufacturer.ilike(f"%{manufacturer}%"))
    if fixture_type:
        query = query.where(Fixture.fixture_type == fixture_type)
    if search:
        query = query.where(
            (Fixture.manufacturer.ilike(f"%{search}%")) |
            (Fixture.model.ilike(f"%{search}%"))
        )

    # Count total
    count_query = select(func.count()).select_from(Fixture)
    if manufacturer:
        count_query = count_query.where(Fixture.manufacturer.ilike(f"%{manufacturer}%"))
    if fixture_type:
        count_query = count_query.where(Fixture.fixture_type == fixture_type)
    if search:
        count_query = count_query.where(
            (Fixture.manufacturer.ilike(f"%{search}%")) |
            (Fixture.model.ilike(f"%{search}%"))
        )

    total_result = await db.execute(count_query)
    total = total_result.scalar()

    # Paginate
    query = query.offset((page - 1) * size).limit(size).order_by(
        Fixture.manufacturer, Fixture.model
    )
    result = await db.execute(query)
    fixtures = result.scalars().all()

    return FixtureListResponse(
        items=fixtures,
        total=total,
        page=page,
        size=size,
        pages=(total + size - 1) // size,
    )


@router.post("/", response_model=FixtureResponse, status_code=201)
async def create_fixture(
    fixture_data: FixtureCreate,
    db: AsyncSession = Depends(get_db),
):
    """Create a new fixture in the library."""
    fixture_dict = fixture_data.model_dump(exclude={'modes'})
    fixture = Fixture(**fixture_dict)
    db.add(fixture)
    await db.flush()

    # Create modes and channels
    for mode_data in fixture_data.modes:
        mode_dict = mode_data.model_dump(exclude={'channels'})
        mode = FixtureMode(fixture_id=fixture.id, **mode_dict)
        db.add(mode)
        await db.flush()

        for channel_data in mode_data.channels:
            channel_dict = channel_data.model_dump()
            # Convert value_ranges to dict if needed
            if channel_dict.get('value_ranges'):
                channel_dict['value_ranges'] = [
                    vr.model_dump() if hasattr(vr, 'model_dump') else vr
                    for vr in channel_dict['value_ranges']
                ]
            channel = FixtureChannel(mode_id=mode.id, **channel_dict)
            db.add(channel)

    await db.flush()

    result = await db.execute(
        select(Fixture).where(Fixture.id == fixture.id).options(
            selectinload(Fixture.modes).selectinload(FixtureMode.channels)
        )
    )
    return result.scalar_one()


@router.get("/{fixture_id}", response_model=FixtureResponse)
async def get_fixture(
    fixture_id: int,
    db: AsyncSession = Depends(get_db),
):
    """Get a specific fixture by ID."""
    query = select(Fixture).where(Fixture.id == fixture_id).options(
        selectinload(Fixture.modes).selectinload(FixtureMode.channels)
    )
    result = await db.execute(query)
    fixture = result.scalar_one_or_none()

    if not fixture:
        raise HTTPException(status_code=404, detail="Fixture not found")

    return fixture


@router.put("/{fixture_id}", response_model=FixtureResponse)
async def update_fixture(
    fixture_id: int,
    fixture_data: FixtureUpdate,
    db: AsyncSession = Depends(get_db),
):
    """Update a fixture."""
    query = select(Fixture).where(Fixture.id == fixture_id)
    result = await db.execute(query)
    fixture = result.scalar_one_or_none()

    if not fixture:
        raise HTTPException(status_code=404, detail="Fixture not found")

    update_data = fixture_data.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(fixture, field, value)

    await db.flush()

    result = await db.execute(
        select(Fixture).where(Fixture.id == fixture.id).options(
            selectinload(Fixture.modes).selectinload(FixtureMode.channels)
        )
    )
    return result.scalar_one()


@router.delete("/{fixture_id}", status_code=204)
async def delete_fixture(
    fixture_id: int,
    db: AsyncSession = Depends(get_db),
):
    """Delete a fixture from the library."""
    query = select(Fixture).where(Fixture.id == fixture_id)
    result = await db.execute(query)
    fixture = result.scalar_one_or_none()

    if not fixture:
        raise HTTPException(status_code=404, detail="Fixture not found")

    await db.delete(fixture)


@router.get("/manufacturers/list", response_model=List[str])
async def list_manufacturers(
    db: AsyncSession = Depends(get_db),
):
    """List all unique manufacturers."""
    query = select(Fixture.manufacturer).distinct().order_by(Fixture.manufacturer)
    result = await db.execute(query)
    return [row[0] for row in result.all()]


@router.get("/types/list", response_model=List[str])
async def list_fixture_types():
    """List all available fixture types."""
    return [ft.value for ft in FixtureType]


# Mode endpoints
@router.post("/{fixture_id}/modes", response_model=FixtureModeResponse, status_code=201)
async def add_mode(
    fixture_id: int,
    mode_data: FixtureModeCreate,
    db: AsyncSession = Depends(get_db),
):
    """Add a mode to a fixture."""
    # Verify fixture exists
    fixture_query = select(Fixture).where(Fixture.id == fixture_id)
    fixture_result = await db.execute(fixture_query)
    if not fixture_result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Fixture not found")

    mode_dict = mode_data.model_dump(exclude={'channels'})
    mode = FixtureMode(fixture_id=fixture_id, **mode_dict)
    db.add(mode)
    await db.flush()

    for channel_data in mode_data.channels:
        channel_dict = channel_data.model_dump()
        if channel_dict.get('value_ranges'):
            channel_dict['value_ranges'] = [
                vr.model_dump() if hasattr(vr, 'model_dump') else vr
                for vr in channel_dict['value_ranges']
            ]
        channel = FixtureChannel(mode_id=mode.id, **channel_dict)
        db.add(channel)

    await db.flush()

    result = await db.execute(
        select(FixtureMode).where(FixtureMode.id == mode.id).options(
            selectinload(FixtureMode.channels)
        )
    )
    return result.scalar_one()


@router.delete("/{fixture_id}/modes/{mode_id}", status_code=204)
async def delete_mode(
    fixture_id: int,
    mode_id: int,
    db: AsyncSession = Depends(get_db),
):
    """Delete a mode from a fixture."""
    query = select(FixtureMode).where(
        FixtureMode.id == mode_id,
        FixtureMode.fixture_id == fixture_id
    )
    result = await db.execute(query)
    mode = result.scalar_one_or_none()

    if not mode:
        raise HTTPException(status_code=404, detail="Mode not found")

    await db.delete(mode)


@router.get("/channel-templates/{fixture_type}")
async def get_channel_templates(fixture_type: str):
    """Get suggested channel layout templates for a fixture type."""
    templates = {
        "moving_head": [
            {"channel_number": 1, "channel_type": "pan", "name": "Pan"},
            {"channel_number": 2, "channel_type": "pan_fine", "name": "Pan Fine"},
            {"channel_number": 3, "channel_type": "tilt", "name": "Tilt"},
            {"channel_number": 4, "channel_type": "tilt_fine", "name": "Tilt Fine"},
            {"channel_number": 5, "channel_type": "speed", "name": "Speed"},
            {"channel_number": 6, "channel_type": "dimmer", "name": "Dimmer"},
            {"channel_number": 7, "channel_type": "shutter", "name": "Shutter"},
            {"channel_number": 8, "channel_type": "red", "name": "Red"},
            {"channel_number": 9, "channel_type": "green", "name": "Green"},
            {"channel_number": 10, "channel_type": "blue", "name": "Blue"},
            {"channel_number": 11, "channel_type": "white", "name": "White"},
            {"channel_number": 12, "channel_type": "zoom", "name": "Zoom"},
        ],
        "led_par": [
            {"channel_number": 1, "channel_type": "dimmer", "name": "Dimmer"},
            {"channel_number": 2, "channel_type": "red", "name": "Red"},
            {"channel_number": 3, "channel_type": "green", "name": "Green"},
            {"channel_number": 4, "channel_type": "blue", "name": "Blue"},
            {"channel_number": 5, "channel_type": "white", "name": "White"},
            {"channel_number": 6, "channel_type": "strobe", "name": "Strobe"},
        ],
        "led_bar": [
            {"channel_number": 1, "channel_type": "dimmer", "name": "Dimmer"},
            {"channel_number": 2, "channel_type": "strobe", "name": "Strobe"},
            {"channel_number": 3, "channel_type": "red", "name": "Red"},
            {"channel_number": 4, "channel_type": "green", "name": "Green"},
            {"channel_number": 5, "channel_type": "blue", "name": "Blue"},
        ],
        "wash": [
            {"channel_number": 1, "channel_type": "dimmer", "name": "Dimmer"},
            {"channel_number": 2, "channel_type": "red", "name": "Red"},
            {"channel_number": 3, "channel_type": "green", "name": "Green"},
            {"channel_number": 4, "channel_type": "blue", "name": "Blue"},
            {"channel_number": 5, "channel_type": "white", "name": "White"},
            {"channel_number": 6, "channel_type": "zoom", "name": "Zoom"},
        ],
    }

    if fixture_type not in templates:
        return {"fixture_type": fixture_type, "channels": [], "message": "No template available"}

    return {"fixture_type": fixture_type, "channels": templates[fixture_type]}


def _channel_type(value) -> ChannelType:
    """Coerce a parsed channel type, tolerating types this build does not know."""
    try:
        return ChannelType(value or "other")
    except ValueError:
        return ChannelType.OTHER


async def _parse_gdtf_upload(file: UploadFile) -> dict:
    """Read and parse an uploaded GDTF, raising the API's error shape on bad input."""
    if not file.filename or not file.filename.lower().endswith(".gdtf"):
        raise HTTPException(status_code=400, detail="File must be a GDTF file (.gdtf)")

    content = await file.read()

    try:
        from app.services.fixture_library.gdtf_parser import parse_gdtf
        return parse_gdtf(content)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/import/gdtf/preview")
async def preview_gdtf(file: UploadFile = File(...)):
    """Parse a GDTF and report what it contains, without adding it to the library.

    Lets an operator see how a profile was understood before committing it, so a
    misparsed file does not have to be found and removed after the fact.
    """
    fixture_data = await _parse_gdtf_upload(file)
    modes = fixture_data.get("modes", [])

    return {
        "manufacturer": fixture_data.get("manufacturer"),
        "model": fixture_data.get("model"),
        "fixture_type": fixture_data.get("fixture_type"),
        "gdtf_id": fixture_data.get("gdtf_id"),
        "pan_range": fixture_data.get("pan_range"),
        "tilt_range": fixture_data.get("tilt_range"),
        "has_rgb": fixture_data.get("has_rgb", False),
        "has_cmy": fixture_data.get("has_cmy", False),
        "modes": [
            {
                "name": mode.get("name"),
                "channel_count": mode.get("channel_count"),
                # The DMX slots actually claimed, which differs from the row count
                # whenever the mode carries 16-bit channels.
                "dmx_footprint": max(
                    (ch.get("channel_number", 0) for ch in mode.get("channels", [])),
                    default=0,
                ),
                "channels": [
                    {
                        "channel_number": ch.get("channel_number"),
                        "channel_type": ch.get("channel_type"),
                        "name": ch.get("name"),
                        "is_fine": ch.get("is_fine", False),
                        "coarse_channel": ch.get("coarse_channel"),
                    }
                    for ch in mode.get("channels", [])
                ],
            }
            for mode in modes
        ],
    }


MAX_OFL_FILES_PER_UPLOAD = 100


def _ofl_profile_summary(fixture: Fixture, modes_data: List[dict]) -> dict:
    return {
        "fixture_id": fixture.id,
        "manufacturer": fixture.manufacturer,
        "model": fixture.model,
        "fixture_type": fixture.fixture_type.value if fixture.fixture_type else "other",
        "source_id": fixture.source_id,
        "modes": [
            {"name": mode["name"], "channel_count": mode["channel_count"]}
            for mode in modes_data
        ],
    }


@router.post("/import/ofl")
async def import_ofl_files(
    files: List[UploadFile] = File(...),
    replace: bool = Form(False),
    manufacturer: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db),
):
    """Import Open Fixture Library definitions from uploaded .json files.

    Works offline: the files are the definitions. Every file is checked before
    anything is written, so one unusable file rejects the upload (400, naming
    it) instead of leaving half a batch imported. A profile already in the
    library under the same manufacturer and name is skipped unless `replace`,
    which rewrites it in place so rigs patched with it keep their patch.
    `manufacturer` names the maker for files that do not say.
    """
    from app.services.fixture_library import ofl_file_import as ofl_files
    from app.services.fixture_library.ofl_snapshot import get_snapshot

    if len(files) > MAX_OFL_FILES_PER_UPLOAD:
        raise HTTPException(
            status_code=400,
            detail=f"At most {MAX_OFL_FILES_PER_UPLOAD} files per upload",
        )

    snapshot = get_snapshot()
    parsed_files = []
    for upload in files:
        filename = upload.filename or "upload"
        if not filename.lower().endswith(".json"):
            raise HTTPException(
                status_code=400,
                detail=f"{filename}: an OFL fixture file must be a .json file",
            )
        content = await upload.read(ofl_files.MAX_OFL_FILE_BYTES + 1)
        try:
            # Conversion and the snapshot's first load are CPU work; keep them
            # off the loop the show runs on.
            parsed = await asyncio.to_thread(
                ofl_files.parse_ofl_file, filename, content, manufacturer, snapshot
            )
        except ofl_files.OFLFileError as e:
            raise HTTPException(status_code=400, detail=str(e))
        parsed_files.append(parsed)

    created, skipped = [], []
    seen = {}
    for parsed in parsed_files:
        identity = (parsed.manufacturer.lower(), parsed.model.lower())
        if identity in seen:
            skipped.append({
                "file": parsed.filename,
                "manufacturer": parsed.manufacturer,
                "model": parsed.model,
                "fixture_id": None,
                "reason": f"same fixture as {seen[identity]} earlier in this upload",
                "warnings": parsed.warnings,
            })
            continue
        seen[identity] = parsed.filename

        existing = await ofl_files.find_duplicate(db, parsed)
        if existing is not None and not replace:
            skipped.append({
                "file": parsed.filename,
                "manufacturer": existing.manufacturer,
                "model": existing.model,
                "fixture_id": existing.id,
                "reason": "already in the library; import with replace to overwrite it",
                "warnings": parsed.warnings,
            })
            continue

        if existing is not None:
            blocker = await ofl_files.replace_blocker(db, existing, parsed)
            if blocker:
                skipped.append({
                    "file": parsed.filename,
                    "manufacturer": existing.manufacturer,
                    "model": existing.model,
                    "fixture_id": existing.id,
                    "reason": blocker,
                    "warnings": parsed.warnings,
                })
                continue
            fixture = await ofl_files.replace_profile(db, existing, parsed)
        else:
            fixture = await ofl_files.create_profile(db, parsed)

        created.append({
            "file": parsed.filename,
            **_ofl_profile_summary(fixture, parsed.fixture_data["modes"]),
            "replaced": existing is not None,
            "warnings": parsed.warnings,
        })

    return {
        "created": created,
        "skipped": skipped,
        "total_created": len(created),
        "total_skipped": len(skipped),
    }


# GDTF archives are large (3D models, thumbnails); cap a batch so one upload
# cannot hold gigabytes in memory.
MAX_GDTF_FILES_PER_UPLOAD = 20


@router.post("/import/gdtf/files")
async def import_gdtf_files(
    files: List[UploadFile] = File(...),
    replace: bool = Form(False),
    db: AsyncSession = Depends(get_db),
):
    """Add the fixture profiles of uploaded .gdtf files to the library (no rig change).

    The same contract as `/import/ofl`: every file is checked before anything
    is written, so one unusable file rejects the upload (400, naming it). A
    profile already in the library with the same GDTF id, or the same
    manufacturer and name, is skipped unless `replace`, which rewrites it in
    place (same id) and is refused when a patched mode would disappear.
    Channels whose GDTF attribute this build cannot map come back as warnings.
    """
    from app.services.fixture_library import gdtf_file_import as gdtf_files

    if len(files) > MAX_GDTF_FILES_PER_UPLOAD:
        raise HTTPException(
            status_code=400,
            detail=f"At most {MAX_GDTF_FILES_PER_UPLOAD} files per upload",
        )

    parsed_files = []
    for upload in files:
        filename = upload.filename or "upload"
        if not filename.lower().endswith(".gdtf"):
            raise HTTPException(
                status_code=400,
                detail=f"{filename}: a GDTF fixture file must be a .gdtf file",
            )
        content = await upload.read(gdtf_files.MAX_GDTF_FILE_BYTES + 1)
        try:
            parsed = await asyncio.to_thread(gdtf_files.parse_gdtf_file, filename, content)
        except gdtf_files.GDTFFileError as e:
            raise HTTPException(status_code=400, detail=str(e))
        parsed_files.append(parsed)

    created, skipped = [], []
    seen = {}
    for parsed in parsed_files:
        identities = [("name", parsed.manufacturer.lower(), parsed.model.lower())]
        if parsed.gdtf_id:
            identities.append(("gdtf", parsed.gdtf_id.lower(), ""))
        earlier = next((seen[i] for i in identities if i in seen), None)
        if earlier is not None:
            skipped.append({
                "file": parsed.filename,
                "manufacturer": parsed.manufacturer,
                "model": parsed.model,
                "fixture_id": None,
                "reason": f"same fixture as {earlier} earlier in this upload",
                "warnings": parsed.warnings,
            })
            continue
        for identity in identities:
            seen[identity] = parsed.filename

        existing = await gdtf_files.find_duplicate(db, parsed)
        if existing is not None and not replace:
            skipped.append({
                "file": parsed.filename,
                "manufacturer": existing.manufacturer,
                "model": existing.model,
                "fixture_id": existing.id,
                "reason": "already in the library; import with replace to overwrite it",
                "warnings": parsed.warnings,
            })
            continue

        if existing is not None:
            blocker = await gdtf_files.replace_blocker(db, existing, parsed)
            if blocker:
                skipped.append({
                    "file": parsed.filename,
                    "manufacturer": existing.manufacturer,
                    "model": existing.model,
                    "fixture_id": existing.id,
                    "reason": blocker,
                    "warnings": parsed.warnings,
                })
                continue
            fixture = await gdtf_files.replace_profile(db, existing, parsed)
        else:
            fixture = await gdtf_files.create_profile(db, parsed)

        created.append({
            "file": parsed.filename,
            **_ofl_profile_summary(fixture, parsed.fixture_data["modes"]),
            "gdtf_id": fixture.gdtf_id,
            "replaced": existing is not None,
            "warnings": parsed.warnings,
        })

    return {
        "created": created,
        "skipped": skipped,
        "total_created": len(created),
        "total_skipped": len(skipped),
    }


@router.post("/import/gdtf")
async def import_gdtf(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
):
    """Import a fixture from a GDTF file."""
    fixture_data = await _parse_gdtf_upload(file)

    # Check for duplicate by GDTF ID
    gdtf_id = fixture_data.get("gdtf_id")
    if gdtf_id:
        existing_query = select(Fixture).where(Fixture.gdtf_id == gdtf_id)
        existing_result = await db.execute(existing_query)
        existing = existing_result.scalar_one_or_none()
        if existing:
            return {
                "message": "Fixture already exists",
                "fixture_id": existing.id,
                "created": False,
            }

    modes_data = fixture_data.pop("modes", [])
    fixture = Fixture(
        manufacturer=fixture_data.get("manufacturer", "Unknown"),
        model=fixture_data.get("model", "Unknown"),
        fixture_type=FixtureType(fixture_data.get("fixture_type", "other")),
        gdtf_id=fixture_data.get("gdtf_id"),
        gdtf_file=file.filename,
        weight=fixture_data.get("weight"),
        power=fixture_data.get("power"),
        beam_angle=fixture_data.get("beam_angle"),
        has_rgb=fixture_data.get("has_rgb", False),
        has_cmy=fixture_data.get("has_cmy", False),
        has_color_wheel=fixture_data.get("has_color_wheel", False),
        source="gdtf",
        **{
            key: fixture_data[key]
            for key in ("pan_range", "tilt_range")
            if fixture_data.get(key) is not None
        },
    )
    db.add(fixture)
    await db.flush()

    for mode_data in modes_data:
        channels_data = mode_data.pop("channels", [])
        mode = FixtureMode(
            fixture_id=fixture.id,
            name=mode_data["name"],
            channel_count=mode_data["channel_count"],
        )
        db.add(mode)
        await db.flush()

        for ch_data in channels_data:
            channel = FixtureChannel(
                mode_id=mode.id,
                channel_number=ch_data["channel_number"],
                channel_type=_channel_type(ch_data.get("channel_type")),
                name=ch_data.get("name", f"Channel {ch_data['channel_number']}"),
                default_value=ch_data.get("default_value", 0),
                min_value=ch_data.get("min_value", 0),
                max_value=ch_data.get("max_value", 255),
                is_fine=ch_data.get("is_fine", False),
                coarse_channel=ch_data.get("coarse_channel"),
                value_ranges=ch_data.get("value_ranges"),
            )
            db.add(channel)

    await db.flush()
    await db.refresh(fixture)

    return {
        "message": "GDTF fixture imported successfully",
        "fixture_id": fixture.id,
        "manufacturer": fixture.manufacturer,
        "model": fixture.model,
        "modes": len(modes_data),
        "created": True,
    }
