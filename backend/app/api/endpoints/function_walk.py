"""
Fixture Function Walk Endpoints
===============================

POST /api/rigs/{rig_id}/function-walk/start   one fixture, a list, or a group
GET  /api/rigs/{rig_id}/function-walk         the current step (does not count as an answer)
POST /api/rigs/{rig_id}/function-walk/mark    pass, fail or skip (+ note), then the next step
POST /api/rigs/{rig_id}/function-walk/back    the step before
POST /api/rigs/{rig_id}/function-walk/next    the next step, unanswered
POST /api/rigs/{rig_id}/function-walk/stop    fixture back to the show (always safe)
WS   /ws/function-walk/{rig_id}?walk_id=...   liveness: closing it stops the walk
GET  /api/rigs/{rig_id}/function-walk/results each fixture's last saved walk

Answers are saved on the rig (`rigs.function_walks`) as they are given, with
the patch they were about, and readiness warns about fixtures with a failed
function. See docs/FUNCTION_WALK.md and services/fixture_test/function_walk.py.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.endpoints import rig_identify
from app.api.endpoints.fixture_test import get_test_service
from app.db.database import get_db
from app.models.fixture import FixtureMode
from app.models.rig import Rig, RigFixture
from app.services.fixture_test import function_walk as fw
from app.services.fixture_test import setup_check
from app.services.fixture_test.function_walk import walk_runner
from app.services.fixture_test.setup_check import setup_hold

logger = logging.getLogger(__name__)
router = APIRouter()
ws_router = APIRouter()


class StartWalk(BaseModel):
    fixture_id: Optional[int] = None
    fixture_ids: Optional[List[int]] = None
    group: Optional[str] = Field(default=None, max_length=100)
    # "dark": the rest of the room dark, show parked. "current": the show
    # carries on everywhere else.
    others: str = fw.OTHERS_DARK


class MarkStep(BaseModel):
    result: str
    note: Optional[str] = Field(default=None, max_length=fw.NOTE_MAX)
    walk_id: Optional[str] = None


class Move(BaseModel):
    walk_id: Optional[str] = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _require_rig(rig_id: int, db: AsyncSession) -> Rig:
    rig = (await db.execute(select(Rig).where(Rig.id == rig_id))).scalar_one_or_none()
    if not rig:
        raise HTTPException(status_code=404, detail="Rig not found")
    return rig


def _label(rf: RigFixture) -> str:
    return rf.name or f"Light at address {rf.dmx_address}"


def _in_group(rf: RigFixture, group: str) -> bool:
    wanted = group.strip().lower()
    if (rf.group_name or "").strip().lower() == wanted:
        return True
    return any(
        isinstance(t, str) and t.startswith("group:") and t[len("group:"):].strip().lower() == wanted
        for t in (rf.tags or [])
    )


def _flash_policy(dmx: Any) -> Dict[str, Any]:
    stage = getattr(dmx, "output_stage", None)
    if stage is None:
        return {"flash_limit_hz": 0.0, "strobe_allowed": False}
    return {"flash_limit_hz": float(getattr(stage, "flash_limit_hz", 0.0)),
            "strobe_allowed": bool(getattr(stage, "strobe_allowed", False))}


def walk_fixture(rf: RigFixture, service: Any, level: int, policy: Dict[str, Any]) -> fw.WalkFixture:
    channels = list(rf.mode.channels) if rf.mode else []
    ch_map = service._build_channel_map(channels) if channels else {}
    channel_count = rf.mode.channel_count if rf.mode else 0
    steps, left_out = fw.build_steps(channels, ch_map, channel_count, level, **policy)
    return fw.WalkFixture(
        fixture_id=rf.id, label=_label(rf), universe=rf.universe or 0,
        dmx_address=rf.dmx_address, channel_count=max(1, int(channel_count or 0)),
        signature=setup_check.patch_signature(rf.universe, rf.dmx_address, rf.mode_id),
        steps=steps, left_out=left_out,
    )


def _payload(rig_id: int, request: Request) -> Dict[str, Any]:
    walk = walk_runner.get(rig_id)
    dmx = getattr(request.app.state, "dmx_controller", None)
    state = walk_runner.state(walk)
    blocked = setup_check.output_block_reason(dmx)
    if state is not None and walk is not None and walk.holding is not None:
        f = walk.holding
        blocked = setup_check.output_block_reason(dmx, f.universe, f.dmx_address, f.channel_count)
    return {"rig_id": rig_id, "walk": state, "output_blocked_reason": blocked,
            "idle_timeout_s": fw.IDLE_TIMEOUT_S}


def _require_walk(rig_id: int, walk_id: Optional[str]) -> fw.Walk:
    walk = walk_runner.get(rig_id)
    if walk is None or (walk_id is not None and walk.walk_id != walk_id):
        raise HTTPException(status_code=404, detail="No function walk is running on this rig.")
    return walk


async def save_answers(db: AsyncSession, rig_id: int, walk: fw.Walk, fixture: fw.WalkFixture,
                       answers: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Keep this fixture's answers from this walk on the rig, replacing its last walk."""
    rig = await _require_rig(rig_id, db)
    walks = dict(rig.function_walks) if isinstance(rig.function_walks, dict) else {}
    record = fw.fixture_record(walk.walk_id, fixture.label, fixture.signature, answers)
    walks[str(fixture.fixture_id)] = record
    # A new dict, so the JSON column is seen as changed.
    rig.function_walks = walks
    await db.commit()
    return record


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.post("/rigs/{rig_id}/function-walk/start")
async def start_walk(rig_id: int, body: StartWalk, request: Request = None,
                     db: AsyncSession = Depends(get_db)):
    """Start walking one fixture, a list of them, or a group, in patch order."""
    if body.others not in fw.OTHERS_CHOICES:
        raise HTTPException(status_code=422, detail=f"others must be one of {list(fw.OTHERS_CHOICES)}")
    await _require_rig(rig_id, db)
    service = get_test_service(request)
    dmx = getattr(request.app.state, "dmx_controller", None)

    query = (select(RigFixture).where(RigFixture.rig_id == rig_id)
             .options(selectinload(RigFixture.mode).selectinload(FixtureMode.channels))
             .order_by(RigFixture.universe, RigFixture.dmx_address, RigFixture.id))
    rows = list((await db.execute(query)).scalars().all())
    if body.fixture_id is not None:
        chosen = [rf for rf in rows if rf.id == body.fixture_id]
    elif body.fixture_ids:
        wanted = set(body.fixture_ids)
        chosen = [rf for rf in rows if rf.id in wanted]
    elif body.group:
        chosen = [rf for rf in rows if _in_group(rf, body.group)]
    else:
        raise HTTPException(status_code=422, detail="Name a fixture_id, fixture_ids or a group.")
    if not chosen:
        raise HTTPException(status_code=404, detail="No such fixture in this rig.")

    rig_blocked = setup_check.output_block_reason(dmx)
    if rig_blocked:
        raise HTTPException(status_code=409, detail=rig_blocked)
    level = int(round(255 * rig_identify._venue_intensity_cap(request.app.state)))
    if level <= 0:
        raise HTTPException(status_code=409, detail=(
            "The venue intensity limit is set to zero, so the walk would not be visible. "
            "Raise it first."))

    policy = _flash_policy(dmx)
    fixtures, passed_over = [], []
    for rf in chosen:
        channel_count = rf.mode.channel_count if rf.mode else 0
        blocked = setup_check.output_block_reason(dmx, rf.universe or 0, rf.dmx_address, channel_count)
        built = walk_fixture(rf, service, level, policy)
        if blocked or not built.steps:
            reason = blocked or (built.left_out[0]["reason"] if built.left_out else "Nothing to walk.")
            passed_over.append({"fixture_id": rf.id, "label": _label(rf), "reason": reason})
            continue
        fixtures.append(built)
    if not fixtures:
        detail = passed_over[0]["reason"] if len(passed_over) == 1 else (
            "None of these lights can be walked: " + "; ".join(
                f"{p['label']}: {p['reason']}" for p in passed_over[:3]))
        raise HTTPException(status_code=409, detail=detail)

    # One owner of the wire at a time: the walkthrough and a setup check let go first.
    for session in list(rig_identify._sessions.values()):
        await rig_identify._end_session(session, service)
    await setup_hold.release(service)

    try:
        await walk_runner.start(service, request.app.state, rig_id=rig_id,
                                fixtures=fixtures, others=body.others)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    payload = _payload(rig_id, request)
    payload["passed_over"] = passed_over
    return payload


@router.get("/rigs/{rig_id}/function-walk")
async def current_step(rig_id: int, request: Request = None):
    """Where the walk is. Reading it does not keep the walk alive: only answers do."""
    return _payload(rig_id, request)


@router.post("/rigs/{rig_id}/function-walk/mark")
async def mark_step(rig_id: int, body: MarkStep, request: Request = None,
                    db: AsyncSession = Depends(get_db)):
    if body.result not in fw.RESULTS:
        raise HTTPException(status_code=422, detail=f"result must be one of {list(fw.RESULTS)}")
    walk = _require_walk(rig_id, body.walk_id)
    service = get_test_service(request)
    try:
        fixture, answers = await walk_runner.mark(service, request.app.state, walk,
                                                  body.result, body.note)
    except LookupError as e:
        raise HTTPException(status_code=409, detail=str(e))
    record = await save_answers(db, rig_id, walk, fixture, answers)
    if body.result == fw.RESULT_FAIL:
        logger.warning("Function walk: rig %s fixture %s failed %s", rig_id,
                       fixture.fixture_id, record["failed"][-1:] or "")
    return _payload(rig_id, request)


async def _move(rig_id: int, body: Optional[Move], request: Request, delta: int):
    walk = _require_walk(rig_id, body.walk_id if body else None)
    try:
        await walk_runner.move(get_test_service(request), request.app.state, walk, delta)
    except LookupError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return _payload(rig_id, request)


@router.post("/rigs/{rig_id}/function-walk/back")
async def step_back(rig_id: int, body: Optional[Move] = None, request: Request = None):
    return await _move(rig_id, body, request, -1)


@router.post("/rigs/{rig_id}/function-walk/next")
async def step_next(rig_id: int, body: Optional[Move] = None, request: Request = None):
    return await _move(rig_id, body, request, +1)


@router.post("/rigs/{rig_id}/function-walk/stop")
async def stop_walk(rig_id: int, request: Request = None):
    """Fixture back to the show. Not an error when nothing is walking."""
    walk = walk_runner.get(rig_id)
    stopped = None
    if walk is not None:
        stopped = await walk_runner.stop(get_test_service(request), walk.walk_id)
    payload = _payload(rig_id, request)
    payload["stopped"] = stopped is not None
    # The summary of what was just stopped, for the panel's last screen.
    payload["summary"] = walk_runner.state(stopped)
    return payload


@router.get("/rigs/{rig_id}/function-walk/results")
async def saved_results(rig_id: int, db: AsyncSession = Depends(get_db)):
    """Each fixture's last walk, and whether it still counts for the patch as it is."""
    rig = await _require_rig(rig_id, db)
    rows = (await db.execute(select(RigFixture).where(RigFixture.rig_id == rig_id))).scalars().all()
    walks = rig.function_walks if isinstance(rig.function_walks, dict) else {}
    out = []
    for rf in rows:
        record = walks.get(str(rf.id))
        if not isinstance(record, dict):
            continue
        signature = setup_check.patch_signature(rf.universe, rf.dmx_address, rf.mode_id)
        out.append({**record, "fixture_id": rf.id, "label": _label(rf),
                    "current": record.get("signature") == signature,
                    # Only failures that still count for the patch as it is now.
                    "failed": fw.current_failures(record, signature)})
    return {"rig_id": rig_id, "fixtures": out}


async def release_for_socket(rig_id: int, walk_id: Optional[str], service: Any) -> bool:
    """The browser's socket closed: let go of the walk it was watching."""
    walk = walk_runner.get(rig_id)
    if walk is None or (walk_id and walk.walk_id != walk_id):
        return False
    return (await walk_runner.stop(service, walk.walk_id, reason="disconnected")) is not None


@ws_router.websocket("/function-walk/{rig_id}")
async def walk_socket(websocket: WebSocket, rig_id: int):
    """Open while the panel is. When it closes the walk stops (dead-man).

    Mounted under /ws, with the other sockets, so a proxy that forwards
    websockets there (the dev server does) carries it too.
    """
    from app.api.endpoints.websocket import reject_unauthenticated

    if await reject_unauthenticated(websocket):
        return
    walk_id = websocket.query_params.get("walk_id") or None
    await websocket.accept()
    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break
    except WebSocketDisconnect:
        pass
    except Exception:  # pragma: no cover - any end of the socket is the same
        logger.debug("Function walk socket ended", exc_info=True)
    finally:
        if walk_runner.get(rig_id) is not None:
            try:
                service = get_test_service(websocket)
            except HTTPException:
                service = None
            if service is not None:
                await release_for_socket(rig_id, walk_id, service)
