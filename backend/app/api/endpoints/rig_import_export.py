"""
Rig Import/Export Endpoints
============================

API endpoints for importing rigs from MVR, GDTF, and console patch files,
and exporting rigs to various formats.
"""

import csv
import io
import json
import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Request, UploadFile, File, Query
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.endpoints import console_export
from app.db.database import get_db
from app.models.rig import Rig, RigFixture
from app.services.console_export.model import ExportRig, from_rig
from app.services.focus_presets.table import build_table as build_focus_table
from app.models.fixture import Fixture, FixtureMode, FixtureChannel, FixtureType, ChannelType
from app.services.fixture_library.gdtf_parser import parse_gdtf
from app.services.fixture_library.mvr_parser import parse_mvr
from app.services.fixture_library.console_parsers import detect_and_parse
from app.services.rig.live_rig import new_rig_is_active
from app.services.rig import venue_file, venue_settings

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/rigs/import/mvr")
async def import_mvr(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
):
    """Import a rig from an MVR file."""
    if not file.filename or not file.filename.lower().endswith(".mvr"):
        raise HTTPException(status_code=400, detail="File must be an MVR file (.mvr)")

    content = await file.read()

    try:
        mvr_data = parse_mvr(content)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # Create or match GDTF fixtures
    fixture_map = {}  # gdtf_spec -> fixture_id
    for parsed in mvr_data.get("gdtf_parsed", []):
        modes_data = parsed.pop("modes", [])
        parsed.pop("_gdtf_filename", None)

        # Check if already exists
        existing = None
        if parsed.get("gdtf_id"):
            result = await db.execute(
                select(Fixture).where(Fixture.gdtf_id == parsed["gdtf_id"]).limit(1)
            )
            existing = result.scalars().first()

        if not existing:
            fixture = Fixture(
                manufacturer=parsed.get("manufacturer", "Unknown"),
                model=parsed.get("model", "Unknown"),
                fixture_type=FixtureType(parsed.get("fixture_type", "other")),
                gdtf_id=parsed.get("gdtf_id"),
                weight=parsed.get("weight"),
                power=parsed.get("power"),
                beam_angle=parsed.get("beam_angle"),
                has_rgb=parsed.get("has_rgb", False),
                has_cmy=parsed.get("has_cmy", False),
                has_color_wheel=parsed.get("has_color_wheel", False),
                source="gdtf",
                # Travel the GDTF did not declare leaves the column default.
                **{
                    key: parsed[key]
                    for key in ("pan_range", "tilt_range")
                    if parsed.get(key) is not None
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
                    ch = FixtureChannel(
                        mode_id=mode.id,
                        channel_number=ch_data["channel_number"],
                        channel_type=ChannelType(ch_data.get("channel_type", "other")),
                        name=ch_data.get("name", f"Ch {ch_data['channel_number']}"),
                        default_value=ch_data.get("default_value", 0),
                        min_value=ch_data.get("min_value", 0),
                        max_value=ch_data.get("max_value", 255),
                        is_fine=ch_data.get("is_fine", False),
                        coarse_channel=ch_data.get("coarse_channel"),
                        value_ranges=ch_data.get("value_ranges"),
                    )
                    db.add(ch)

            fixture_map[parsed.get("model", "")] = fixture.id
        else:
            fixture_map[parsed.get("model", "")] = existing.id

    # Create rig
    stage = mvr_data.get("stage", {})
    rig = Rig(
        name=f"MVR Import - {file.filename}",
        stage_width=stage.get("width", 10.0),
        stage_depth=stage.get("depth", 8.0),
        stage_height=stage.get("height", 6.0),
        source_format="mvr",
        source_file=file.filename,
        is_active=await new_rig_is_active(db),
    )
    db.add(rig)
    await db.flush()

    # Create fixtures
    for i, fix_data in enumerate(mvr_data.get("fixtures", [])):
        gdtf_spec = fix_data.get("gdtf_spec", "")
        fixture_id = fixture_map.get(gdtf_spec)

        if not fixture_id:
            # Try to find by model name
            fixture_id = next(
                (fid for name, fid in fixture_map.items() if name in gdtf_spec),
                None
            )

        if not fixture_id:
            continue

        rf = RigFixture(
            rig_id=rig.id,
            fixture_id=fixture_id,
            name=fix_data.get("name", f"Fixture {i + 1}"),
            fixture_number=i + 1,
            universe=fix_data.get("universe", 0),
            dmx_address=fix_data.get("dmx_address", 1),
            position_x=fix_data.get("position_x", 0.0),
            position_y=fix_data.get("position_y", 0.0),
            position_z=fix_data.get("position_z", 0.0),
            is_active=True,
        )
        db.add(rf)

    await db.flush()

    return {
        "rig_id": rig.id,
        "rig_name": rig.name,
        "fixtures_imported": len(mvr_data.get("fixtures", [])),
        "gdtf_fixtures_parsed": len(mvr_data.get("gdtf_parsed", [])),
    }


@router.post("/rigs/import/console-patch")
async def import_console_patch(
    file: UploadFile = File(...),
    format: str = Query(default="auto"),
    rig_name: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """Import a rig from a console patch export file (grandMA, Hog, Eos)."""
    content = (await file.read()).decode("utf-8", errors="replace")
    format_hint = None if format == "auto" else format

    fixtures_data = detect_and_parse(content, format_hint)
    if not fixtures_data:
        raise HTTPException(status_code=400, detail="No fixtures found in patch file")

    # Create rig
    rig = Rig(
        name=rig_name or f"Console Import - {file.filename}",
        source_format="console",
        source_file=file.filename,
        is_active=await new_rig_is_active(db),
    )
    db.add(rig)
    await db.flush()

    # Create generic fixtures and rig placements
    for i, fix_data in enumerate(fixtures_data):
        # Try to find matching fixture in library
        matched = None
        if fix_data.get("manufacturer") and fix_data.get("model"):
            result = await db.execute(
                select(Fixture).where(
                    Fixture.manufacturer.ilike(f"%{fix_data['manufacturer']}%"),
                    Fixture.model.ilike(f"%{fix_data['model']}%"),
                ).limit(1)
            )
            matched = result.scalars().first()

        if not matched:
            # Create generic fixture
            matched = Fixture(
                manufacturer=fix_data.get("manufacturer") or "Generic",
                model=fix_data.get("model") or f"Fixture Type {i + 1}",
                fixture_type=FixtureType.OTHER,
                source="console",
            )
            db.add(matched)
            await db.flush()

        rf = RigFixture(
            rig_id=rig.id,
            fixture_id=matched.id,
            name=fix_data.get("name", f"Fixture {i + 1}"),
            fixture_number=i + 1,
            universe=fix_data.get("universe", 0),
            dmx_address=fix_data.get("dmx_address", 1),
            is_active=True,
        )
        db.add(rf)

    await db.flush()

    return {
        "rig_id": rig.id,
        "rig_name": rig.name,
        "fixtures_imported": len(fixtures_data),
    }


@router.get("/rigs/{rig_id}/export/json")
async def export_rig_json(rig_id: int, db: AsyncSession = Depends(get_db)):
    """Export rig as JSON."""
    result = await db.execute(select(Rig).where(Rig.id == rig_id))
    rig = result.scalar_one_or_none()
    if not rig:
        raise HTTPException(status_code=404, detail="Rig not found")

    result = await db.execute(
        select(RigFixture)
        .where(RigFixture.rig_id == rig_id)
        .options(
            selectinload(RigFixture.fixture),
            selectinload(RigFixture.mode).selectinload(FixtureMode.channels),
        )
    )
    fixtures = result.scalars().all()

    export_data = {
        "name": rig.name,
        "venue": rig.venue,
        "stage_width": rig.stage_width,
        "stage_depth": rig.stage_depth,
        "stage_height": rig.stage_height,
        "fixtures": [
            {
                "name": rf.name,
                "manufacturer": rf.fixture.manufacturer if rf.fixture else None,
                "model": rf.fixture.model if rf.fixture else None,
                "fixture_type": rf.fixture.fixture_type.value if rf.fixture and rf.fixture.fixture_type else None,
                "universe": rf.universe,
                "dmx_address": rf.dmx_address,
                "mode": rf.mode.name if rf.mode else None,
                "channel_count": rf.mode.channel_count if rf.mode else None,
                "position": {"x": rf.position_x, "y": rf.position_y, "z": rf.position_z},
                "rotation": {"x": rf.rotation_x, "y": rf.rotation_y, "z": rf.rotation_z},
                "group": rf.group_name,
            }
            for rf in fixtures
        ],
    }

    return export_data


# ---------------------------------------------------------------------------
# Venue file: one rig and everything stored with it. See docs/VENUE_FILE.md.
# ---------------------------------------------------------------------------

@router.get("/rigs/{rig_id}/export/venue-file")
async def export_rig_venue_file(rig_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    """Save the rig, its fixtures, room, focus points and stage plot as one .ilsvenue file,
    with this PC's output target and audio input as optional settings."""
    settings = venue_settings.current_settings(request.app.state)
    exported = await venue_file.export_venue_file(db, rig_id, settings)
    if exported is None:
        raise HTTPException(status_code=404, detail="Rig not found")
    content, filename = exported
    return Response(
        content=content,
        media_type=venue_file.MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/rigs/import/venue-file")
async def import_rig_venue_file(
    request: Request,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
):
    """Load a .ilsvenue file as a new rig. Never writes to an existing rig or changes a library
    profile; adds the file's own profiles only where the library has no match. The file's
    output target and audio input come back as `suggested_settings`, not applied."""
    # One byte over the cap is enough to know the file is too large.
    content = await file.read(venue_file.MAX_VENUE_FILE_BYTES + 1)
    try:
        parsed = venue_file.read_venue_file(content)
        summary = await venue_file.import_venue_file(db, parsed)
    except venue_file.VenueFileError as e:
        raise HTTPException(status_code=400, detail=str(e))
    summary.suggested_settings = await venue_settings.suggested_settings(
        request.app.state, summary.settings_found,
    )
    return summary.as_dict()


@router.post("/rigs/import/venue-file/apply-settings")
async def apply_venue_file_settings(request: Request, body: Dict[str, Any] = Body(...)):
    """Apply the output target and audio input a loaded venue file suggested, on the
    operator's request. Sends nothing to any device: the target changes only while output
    is off, and the audio device is only remembered, never started, and only if this PC has it."""
    return await venue_settings.apply_settings(request.app.state, body)


@router.get("/rigs/{rig_id}/export/csv")
async def export_rig_csv(rig_id: int, db: AsyncSession = Depends(get_db)):
    """Export rig patch sheet as CSV."""
    result = await db.execute(select(Rig).where(Rig.id == rig_id))
    rig = result.scalar_one_or_none()
    if not rig:
        raise HTTPException(status_code=404, detail="Rig not found")

    result = await db.execute(
        select(RigFixture)
        .where(RigFixture.rig_id == rig_id)
        .options(selectinload(RigFixture.fixture), selectinload(RigFixture.mode))
        .order_by(RigFixture.universe, RigFixture.dmx_address)
    )
    fixtures = result.scalars().all()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Number", "Name", "Manufacturer", "Model", "Type",
        "Universe", "Address", "Mode", "Channels",
        "Position X", "Position Y", "Position Z", "Group",
    ])

    for rf in fixtures:
        writer.writerow([
            rf.fixture_number,
            rf.name or "",
            rf.fixture.manufacturer if rf.fixture else "",
            rf.fixture.model if rf.fixture else "",
            rf.fixture.fixture_type.value if rf.fixture and rf.fixture.fixture_type else "",
            rf.universe,
            rf.dmx_address,
            rf.mode.name if rf.mode else "",
            rf.mode.channel_count if rf.mode else "",
            rf.position_x,
            rf.position_y,
            rf.position_z,
            rf.group_name or "",
        ])

    csv_content = output.getvalue()
    return StreamingResponse(
        io.BytesIO(csv_content.encode()),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=rig_{rig_id}_patch.csv"},
    )


# ---------------------------------------------------------------------------
# Back to the console: grandMA2 and MVR. See docs/CONSOLE_EXPORT.md.
# ---------------------------------------------------------------------------

async def _rig_rows(rig_id: int, db: AsyncSession):
    """The rig and its fixture rows as every console export reads them, or a 404.

    Loaded from the same rows the layout view edits and the 3D view and the
    engine read, at the moment of the request: nothing is cached. Channels are
    loaded too: the focus table reads pan, tilt and their fine channels.
    """
    result = await db.execute(select(Rig).where(Rig.id == rig_id))
    rig = result.scalar_one_or_none()
    if not rig:
        raise HTTPException(status_code=404, detail="Rig not found")

    result = await db.execute(
        select(RigFixture)
        .where(RigFixture.rig_id == rig_id)
        .options(selectinload(RigFixture.fixture), selectinload(RigFixture.mode).selectinload(FixtureMode.channels))
    )
    return rig, result.scalars().all()


async def _export_rig_and_focus(rig_id: int, db: AsyncSession):
    """The rig for the MA2 script, and its focus table. Only the script route builds the table."""
    rig, rows = await _rig_rows(rig_id, db)
    export = from_rig(rig, rows)
    return export, build_focus_table(rig, rows, export)


async def _export_rig(rig_id: int, db: AsyncSession) -> ExportRig:
    rig, rows = await _rig_rows(rig_id, db)
    return from_rig(rig, rows)


@router.get("/rigs/{rig_id}/export/console-summary")
async def export_rig_console_summary(rig_id: int, db: AsyncSession = Depends(get_db)):
    """What a console export of this rig holds, and what it had to leave out."""
    return console_export.summary(await _export_rig(rig_id, db))


@router.get("/rigs/{rig_id}/export/ma2-xml")
async def export_rig_ma2_xml(
    rig_id: int,
    mark_names: bool = console_export.MARK_NAMES,
    db: AsyncSession = Depends(get_db),
):
    """Export patch, positions and rotations as a grandMA2 fixture layer XML."""
    return console_export.ma2_xml_response(await _export_rig(rig_id, db), mark_names)


@router.get("/rigs/{rig_id}/export/ma2-macro")
async def export_rig_ma2_macro(
    rig_id: int,
    first_group: int = console_export.FIRST_GROUP,
    include: str = console_export.INCLUDE,
    notes: bool = console_export.NOTES,
    mark_names: bool = console_export.MARK_NAMES,
    first_preset: int = console_export.FIRST_PRESET,
    db: AsyncSession = Depends(get_db),
):
    """Export patch, labels, groups and focus position presets as grandMA2 command-line text."""
    export, focus = await _export_rig_and_focus(rig_id, db)
    return console_export.ma2_script_response(
        export, first_group, include, notes, mark_names, focus=focus, first_preset=first_preset
    )


@router.get("/rigs/{rig_id}/export/mvr")
async def export_rig_mvr(
    rig_id: int,
    mark_names: bool = console_export.MARK_NAMES,
    db: AsyncSession = Depends(get_db),
):
    """Export patch, positions, rotations and groups as an MVR for MA3D or Capture."""
    return console_export.mvr_response(await _export_rig(rig_id, db), mark_names)
