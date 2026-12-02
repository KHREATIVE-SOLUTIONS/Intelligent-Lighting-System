"""
Fixtures API Endpoints
======================

CRUD operations for the fixture library.
"""

from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile, File
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload

from app.db.database import get_db
from app.models.fixture import Fixture, FixtureMode, FixtureChannel, FixtureType, ChannelType
from app.schemas.fixture import (
    FixtureCreate, FixtureUpdate, FixtureResponse, FixtureListResponse,
    FixtureModeCreate, FixtureModeResponse, FixtureRealismUpdate,
)
from app.services.dmx.fixture_realism import (
    CURVES, LAMPS, apply_realism, normalise_curve, normalise_lamp, realism_options, resolve_realism,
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
            # D12c: a profile imported before gobo tables gets the file's table
            # now; one it already has (or someone entered) is left alone.
            if not existing.gobo_wheel and fixture_data.get("gobo_wheel"):
                existing.gobo_wheel = fixture_data["gobo_wheel"]
                await db.flush()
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
        # D12c: the gobo wheel slot table read from the file's wheels.
        gobo_wheel=fixture_data.get("gobo_wheel"),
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


# ---------------------------------------------------------------------------
# D9: fixture realism (dimmer curve and lamp response)
# ---------------------------------------------------------------------------

def _realism_payload(fixture: Fixture, live_fixtures: int = 0) -> dict:
    fixture_type = fixture.fixture_type
    return {
        "fixture_id": fixture.id,
        "manufacturer": fixture.manufacturer,
        "model": fixture.model,
        "fixture_type": getattr(fixture_type, "value", fixture_type),
        # What the profile itself sets (None: the lamp's default) ...
        "set": {
            "dimmer_curve": fixture.dimmer_curve,
            "lamp_type": fixture.lamp_type,
            "rise_ms": fixture.rise_ms,
            "fall_ms": fixture.fall_ms,
        },
        # ... and what is in force.
        "realism": resolve_realism(fixture),
        "live_fixtures_updated": live_fixtures,
        "options": realism_options(),
    }


def _apply_live(request: Request, fixture: Fixture) -> int:
    """Put a profile's new realism on the running show's fixtures built from it.

    The engine re-patches the output stage on its next frame, because the
    curve is part of its patch key. No rig reload, so running effects carry on.
    """
    engine = getattr(request.app.state, "effects_engine", None)
    manager = getattr(engine, "fixtures", None)
    count = 0
    for live in list((getattr(manager, "fixtures", None) or {}).values()):
        if getattr(live, "profile_id", None) == fixture.id:
            apply_realism(live, fixture)
            count += 1
    return count


async def _profile_or_404(db: AsyncSession, fixture_id: int) -> Fixture:
    fixture = (await db.execute(select(Fixture).where(Fixture.id == fixture_id))).scalar_one_or_none()
    if not fixture:
        raise HTTPException(status_code=404, detail="Fixture not found")
    return fixture


@router.get("/realism/options")
async def get_realism_options():
    """The dimmer curves and lamps a profile can take, with each lamp's defaults."""
    return realism_options()


@router.get("/{fixture_id}/realism")
async def get_fixture_realism(fixture_id: int, db: AsyncSession = Depends(get_db)):
    """A profile's dimmer curve and lamp response: what it sets and what is in force."""
    return _realism_payload(await _profile_or_404(db, fixture_id))


@router.post("/{fixture_id}/realism")
async def set_fixture_realism(
    fixture_id: int,
    body: FixtureRealismUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Set a profile's dimmer curve and lamp response.

    Only the fields sent change; null resets one to the lamp's default. A
    curve or lamp that is not one of the options is refused (422) and nothing
    changes. The running show takes it on its next frame.
    """
    fixture = await _profile_or_404(db, fixture_id)
    sent = body.model_dump(exclude_unset=True)
    updates = {}
    if "dimmer_curve" in sent:
        value = sent["dimmer_curve"]
        curve = normalise_curve(value) if value is not None else None
        if value is not None and curve is None:
            raise HTTPException(
                status_code=422,
                detail=f"unknown dimmer curve '{value}'; expected one of: {', '.join(CURVES)}")
        updates["dimmer_curve"] = curve
    if "lamp_type" in sent:
        value = sent["lamp_type"]
        lamp = normalise_lamp(value) if value is not None else None
        if value is not None and lamp is None:
            raise HTTPException(
                status_code=422,
                detail=f"unknown lamp type '{value}'; expected one of: {', '.join(LAMPS)}")
        updates["lamp_type"] = lamp
    for key in ("rise_ms", "fall_ms"):
        if key in sent:
            updates[key] = None if sent[key] is None else float(sent[key])
    for key, value in updates.items():
        setattr(fixture, key, value)
    await db.flush()
    return _realism_payload(fixture, _apply_live(request, fixture))
