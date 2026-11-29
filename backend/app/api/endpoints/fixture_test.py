"""
Fixture Test Endpoints
=======================

API endpoints for live fixture testing: identify, color cycle,
movement test, and manual channel control.
"""

import logging
from typing import Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.db.database import get_db
from app.models.rig import Rig, RigFixture
from app.models.fixture import FixtureMode, FixtureChannel
from app.services.fixture_test import setup_check
from app.services.fixture_test import walk_address_find
from app.services.fixture_test.fixture_test_service import FixtureTestService
from app.services.fixture_test.function_walk import walk_runner
from app.services.fixture_test.setup_check import setup_hold

logger = logging.getLogger(__name__)
router = APIRouter()

# Shared service instance (initialized lazily with DMX controller)
_test_service: Optional[FixtureTestService] = None


def get_test_service(request: Request) -> FixtureTestService:
    global _test_service
    if _test_service is None:
        dmx = getattr(request.app.state, "dmx_controller", None)
        if dmx is None:
            raise HTTPException(
                status_code=503,
                detail="DMX controller not available",
            )
        _test_service = FixtureTestService(dmx)
    return _test_service


def output_holder_reason() -> Optional[str]:
    """Which other test path has the output right now, in words, or None.

    Process-wide, as those holds are: each parks the show on the universes it
    uses. A fixture test does not take the wire from them, as they take it from
    each other; it is a quick look, and must not end a setup step someone is in
    the middle of. Check DMX mode is not here: it writes the patch and holds no
    output (it refuses while the walk it depends on is not stopped).
    """
    # Here, not at the top: rig_identify imports this module.
    from app.api.endpoints import rig_identify

    if walk_runner.holding():
        return ("A function walk has the output. Stop the walk first, then try again.")
    find = walk_address_find.address_finder.current
    if find is not None and find.status == walk_address_find.STATUS_RUNNING:
        return ("Find address has a light lit. Stop Find address first, then try again.")
    if setup_hold.active() is not None:
        return ("A setup check is holding a light. Let it go first, then try again.")
    if any(not s.released for s in rig_identify._sessions.values()):
        return ("Identify Lights is running. Finish or end it first, then try again.")
    return None


def refuse_unless_output_free(request: Request, universe: Optional[int] = None,
                              dmx_address: int = 1, channel_count: int = 0) -> None:
    """409 when a test light would not be seen or another test path holds the output.

    The walk's guard (setup_check.output_block_reason: blackout, grand master
    at zero, the watchdog's fade, a strobe held off) and then the holders.
    """
    dmx = getattr(request.app.state, "dmx_controller", None)
    reason = setup_check.output_block_reason(dmx, universe, dmx_address, channel_count) \
        or output_holder_reason()
    if reason:
        raise HTTPException(status_code=409, detail=reason)


def test_level(request: Request) -> int:
    """The brightest a fixture test may light a fixture: the function walk's level.

    The venue intensity limit as a byte, worked out as the walk does
    (function_walk.start_walk). 409 when it is zero: the test would show nothing.
    """
    from app.api.endpoints import rig_identify

    level = int(round(255 * rig_identify._venue_intensity_cap(request.app.state)))
    if level <= 0:
        raise HTTPException(status_code=409, detail=(
            "The venue intensity limit is set to zero, so the light would not be seen. "
            "Raise it first."))
    return level


async def _get_fixture_test_context(rig_id: int, fixture_id: int, db: AsyncSession):
    """Load a rig fixture with its mode channels for testing."""
    result = await db.execute(select(Rig).where(Rig.id == rig_id))
    rig = result.scalar_one_or_none()
    if not rig:
        raise HTTPException(status_code=404, detail="Rig not found")

    result = await db.execute(
        select(RigFixture)
        .where(RigFixture.rig_id == rig_id, RigFixture.id == fixture_id)
        .options(selectinload(RigFixture.mode).selectinload(FixtureMode.channels))
        .limit(1)
    )
    rf = result.scalars().first()
    if not rf:
        raise HTTPException(status_code=404, detail="Rig fixture not found")

    if not rf.mode:
        raise HTTPException(
            status_code=400,
            detail="Fixture has no mode assigned - cannot determine channel layout",
        )

    return rf


@router.post("/rigs/{rig_id}/fixtures/{fixture_id}/test")
async def test_fixture(
    rig_id: int,
    fixture_id: int,
    test_type: str = Query(default="identify", regex="^(identify|color_cycle|movement|full)$"),
    request: Request = None,
    db: AsyncSession = Depends(get_db),
):
    """Run a test on a single fixture.

    Refused (409) as the function walk is: during a blackout, with the grand
    master at zero, while the watchdog has faded the rig, for a strobe held
    off, and while a walk, Find address, a setup check or Identify Lights holds
    the output, and while the venue intensity limit is zero. Lit no brighter
    than that limit, as the walk is. A second test on the same fixture
    replaces the first. However the test ends (done, /test/stop, a blackout
    during it, an error) the fixture goes back to what the show was sending,
    as a walk's fixture does (function_walk.ShowOverlay).
    """
    service = get_test_service(request)
    rf = await _get_fixture_test_context(rig_id, fixture_id, db)

    ch_map = service._build_channel_map(rf.mode.channels)
    channel_count = rf.mode.channel_count
    refuse_unless_output_free(request, rf.universe or 0, rf.dmx_address, channel_count)
    level = test_level(request)

    await service.run_test(
        rig_fixture_id=rf.id,
        universe=rf.universe or 0,
        base_address=rf.dmx_address,
        ch_map=ch_map,
        channel_count=channel_count,
        test_type=test_type,
        open_values=service._build_open_values(rf.mode.channels),
        level=level,
        app_state=request.app.state,
    )

    return {
        "message": f"Started {test_type} test",
        "fixture_id": rf.id,
        "fixture_name": rf.name or f"Fixture @ {rf.dmx_address}",
        "test_type": test_type,
    }


@router.post("/rigs/{rig_id}/fixtures/{fixture_id}/test/stop")
async def stop_fixture_test(
    rig_id: int,
    fixture_id: int,
    request: Request = None,
    db: AsyncSession = Depends(get_db),
):
    """Stop an active test on a fixture."""
    service = get_test_service(request)

    # Validate fixture exists
    result = await db.execute(
        select(RigFixture)
        .where(RigFixture.rig_id == rig_id, RigFixture.id == fixture_id)
        .limit(1)
    )
    rf = result.scalars().first()
    if not rf:
        raise HTTPException(status_code=404, detail="Rig fixture not found")

    await service.stop_test(rf.id)
    return {"message": "Test stopped", "fixture_id": rf.id}


@router.post("/rigs/{rig_id}/fixtures/{fixture_id}/set-channels")
async def set_fixture_channels(
    rig_id: int,
    fixture_id: int,
    channel_values: Dict[str, int],
    request: Request = None,
    db: AsyncSession = Depends(get_db),
):
    """Set specific DMX channel values on a fixture (live fader control).

    Body: {"0": 255, "5": 128} where keys are 0-indexed channel offsets.
    """
    service = get_test_service(request)

    result = await db.execute(
        select(RigFixture)
        .where(RigFixture.rig_id == rig_id, RigFixture.id == fixture_id)
        .limit(1)
    )
    rf = result.scalars().first()
    if not rf:
        raise HTTPException(status_code=404, detail="Rig fixture not found")

    # Convert string keys to int
    int_values = {int(k): max(0, min(255, v)) for k, v in channel_values.items()}

    await service.set_channels(
        universe=rf.universe or 0,
        base_address=rf.dmx_address,
        channel_values=int_values,
    )

    return {"message": "Channels set", "fixture_id": rf.id, "values": int_values}


@router.post("/rigs/{rig_id}/test-all")
async def test_all_fixtures(
    rig_id: int,
    request: Request = None,
    db: AsyncSession = Depends(get_db),
):
    """Run sequential identify test on all fixtures in a rig."""
    service = get_test_service(request)

    result = await db.execute(select(Rig).where(Rig.id == rig_id))
    rig = result.scalar_one_or_none()
    if not rig:
        raise HTTPException(status_code=404, detail="Rig not found")

    result = await db.execute(
        select(RigFixture)
        .where(RigFixture.rig_id == rig_id, RigFixture.is_active == True)
        .options(selectinload(RigFixture.mode).selectinload(FixtureMode.channels))
    )
    rig_fixtures = result.scalars().all()

    if not rig_fixtures:
        return {"message": "No active fixtures to test", "tested": 0}
    # Rig-wide first: a blackout or another holder refuses the lot.
    refuse_unless_output_free(request)
    level = test_level(request)

    tested = 0
    for rf in rig_fixtures:
        if not rf.mode:
            continue
        ch_map = service._build_channel_map(rf.mode.channels)
        await service.run_test(
            rig_fixture_id=rf.id,
            universe=rf.universe or 0,
            base_address=rf.dmx_address,
            ch_map=ch_map,
            channel_count=rf.mode.channel_count,
            test_type="identify",
            open_values=service._build_open_values(rf.mode.channels),
            level=level,
            app_state=request.app.state,
        )
        tested += 1

    return {
        "message": f"Started identify test on {tested} fixtures",
        "rig_id": rig_id,
        "tested": tested,
    }


@router.post("/rigs/{rig_id}/test-all/stop")
async def stop_all_tests(
    rig_id: int,
    request: Request = None,
    db: AsyncSession = Depends(get_db),
):
    """Stop all active fixture tests in a rig."""
    service = get_test_service(request)

    result = await db.execute(
        select(RigFixture).where(RigFixture.rig_id == rig_id)
    )
    rig_fixtures = result.scalars().all()

    stopped = 0
    for rf in rig_fixtures:
        if rf.id in service.active_tests:
            await service.stop_test(rf.id)
            stopped += 1

    return {"message": f"Stopped {stopped} tests", "stopped": stopped}
