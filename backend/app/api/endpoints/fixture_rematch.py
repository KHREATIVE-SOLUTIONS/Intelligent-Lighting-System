"""
Re-match stand-in fixtures to an imported profile
=================================================

GET  /api/fixtures/rematch/preview?profile_id=N   reads only
POST /api/fixtures/rematch/apply                  {"profile_id": N, "moves": [{"rig_fixture_id": 1, "mode_id": 2}]}

Preview lists the rig fixtures (any rig) on a stand-in profile whose type
name matches profile N, with the mode whose channel count equals their
patched footprint, or the candidates when none or several fit. Apply moves
only the listed fixtures: it writes `fixture_id`, `mode_id` and drops the
`unmatched_type` tag. A batch where any new footprint would overlap another
fixture or run past 512 is refused with a 400 naming the clash, and nothing
is written. Stand-in profiles are kept. See services/rig/rematch.py.
"""

from typing import List

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.database import get_db
from app.models.fixture import Fixture
from app.models.rig import RigFixture
from app.services.rig import rematch

router = APIRouter()


class RematchMove(BaseModel):
    rig_fixture_id: int
    mode_id: int


class RematchApply(BaseModel):
    profile_id: int
    moves: List[RematchMove]


async def _profile(db: AsyncSession, profile_id: int) -> Fixture:
    result = await db.execute(select(Fixture).where(Fixture.id == profile_id).options(selectinload(Fixture.modes)))
    profile = result.scalars().first()
    if profile is None:
        raise HTTPException(status_code=404, detail=f"Fixture profile {profile_id} not found.")
    return profile


async def _rig_fixtures(db: AsyncSession, rig_ids=None) -> List[RigFixture]:
    query = select(RigFixture).options(
        selectinload(RigFixture.fixture), selectinload(RigFixture.mode), selectinload(RigFixture.rig),
    ).order_by(RigFixture.rig_id, RigFixture.id)
    if rig_ids is not None:
        query = query.where(RigFixture.rig_id.in_(rig_ids))
    return list((await db.execute(query)).scalars().all())


@router.get("/rematch/preview")
async def rematch_preview(
    profile_id: int = Query(..., description="The library profile just imported."),
    db: AsyncSession = Depends(get_db),
):
    profile = await _profile(db, profile_id)
    return rematch.preview(profile, list(profile.modes or []), await _rig_fixtures(db))


@router.post("/rematch/apply")
async def rematch_apply(body: RematchApply, db: AsyncSession = Depends(get_db)):
    profile = await _profile(db, body.profile_id)
    moves = {m.rig_fixture_id: m.mode_id for m in body.moves}
    if len(moves) != len(body.moves):
        raise HTTPException(status_code=400, detail="A fixture is listed more than once.")
    chosen = (await db.execute(select(RigFixture.rig_id).where(RigFixture.id.in_(list(moves) or [-1])))).scalars().all()
    rows = await _rig_fixtures(db, sorted(set(chosen)))
    try:
        planned = rematch.check_apply(profile, list(profile.modes or []), rows, moves)
    except rematch.RematchError as err:
        raise HTTPException(status_code=400, detail=str(err))
    moved = rematch.apply(profile, planned)
    await db.flush()
    for rf, _ in planned:
        db.expire(rf, ["fixture", "mode"])
    n = len(moved)
    return {
        "profile_id": profile.id,
        "moved": moved,
        "moved_count": n,
        "message": f"Moved {n} fixture{'s' if n != 1 else ''} to {profile.manufacturer} {profile.model}.",
    }
