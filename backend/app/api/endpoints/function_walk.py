"""
Fixture Function Walk Endpoints
===============================

POST /api/rigs/{rig_id}/function-walk/start   one fixture, a list, a group or the whole rig;
                                              fixture by fixture or step by step; or retry failed
GET  /api/rigs/{rig_id}/function-walk         the current step (does not count as an answer)
POST /api/rigs/{rig_id}/function-walk/mark    pass, fail, skip or no_response (+ note) for every
                                              light in the step, with named exceptions; then the
                                              next step (no_response: the light's later steps are
                                              not asked)
POST /api/rigs/{rig_id}/function-walk/back    the step before
POST /api/rigs/{rig_id}/function-walk/next    the next step, unanswered
POST /api/rigs/{rig_id}/function-walk/stop    fixture back to the show (always safe)
WS   /ws/function-walk/{rig_id}?walk_id=...   liveness: closing it stops the walk
GET  /api/rigs/{rig_id}/function-walk/results each fixture's last saved walk
GET  /api/rigs/{rig_id}/function-walk/summary every fixture, per step, with notes
GET  /api/rigs/{rig_id}/function-walk/summary.csv   the same, as CSV for the venue handoff
GET  /api/rigs/{rig_id}/function-walk/mode-check/{fixture_id}   Check DMX mode: the other modes,
                                              ranked by how well each explains the failure
POST /api/rigs/{rig_id}/function-walk/mode-check/{fixture_id}/apply   set the picked mode
                                              (?dry_run=true answers the plan only); undo token
POST /api/rigs/{rig_id}/function-walk/mode-check/undo   put that mode back, if nothing changed since
POST /api/rigs/{rig_id}/function-walk/address-find/start   Find address: light the footprint at the
                                              likeliest free start address, the room dark
GET  /api/rigs/{rig_id}/function-walk/address-find         which address is lit
POST /api/rigs/{rig_id}/function-walk/address-find/next|back   the next or previous candidate
POST /api/rigs/{rig_id}/function-walk/address-find/stop    light dark, show back (always safe)
POST /api/rigs/{rig_id}/function-walk/address-find/lit     "That one lit": let go, answer the plan
POST /api/rigs/{rig_id}/function-walk/address-find/{fixture_id}/apply   move the patch there
                                              (?dry_run=true answers the plan only); undo token
POST /api/rigs/{rig_id}/function-walk/address-find/undo    put that address back, if nothing changed since
WS   /ws/function-walk/{rig_id}/address-find?find_id=...   closing it lets go of the light

Answers are saved on the rig (`rigs.function_walks`) as they are given, with
the patch they were about, and readiness warns about fixtures with a failed
function. See docs/FUNCTION_WALK.md and services/fixture_test/function_walk.py.
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.endpoints import readiness as readiness_endpoints
from app.api.endpoints import rig_identify
from app.api.endpoints.fixture_test import get_test_service
from app.api.endpoints.rig_patching import _get_rig_fixtures_with_channels
from app.db.database import get_db
from app.models.fixture import FixtureMode
from app.models.rig import Rig, RigFixture
from app.services.fixture_test import function_walk as fw
from app.services.fixture_test import setup_check, walk_address_find, walk_mode_fix, walk_report
from app.services.rig import readiness_undo
from app.services.fixture_test.function_walk import walk_runner
from app.services.fixture_test.walk_address_find import address_finder
from app.services.fixture_test.walk_report import SUMMARY_NOT_WALKED, summary_csv  # noqa: F401 - re-exported
from app.services.fixture_test.setup_check import setup_hold

logger = logging.getLogger(__name__)
router = APIRouter()
ws_router = APIRouter()


class StartWalk(BaseModel):
    fixture_id: Optional[int] = None
    fixture_ids: Optional[List[int]] = None
    group: Optional[str] = Field(default=None, max_length=100)
    # Every fixture in the rig, in patch order.
    whole_rig: bool = False
    # "dark": the rest of the room dark, show parked. "current": the show
    # carries on everywhere else.
    others: str = fw.OTHERS_DARK
    # "fixture": each fixture's steps in turn. "step": each step on every
    # fixture that has it, at once.
    order: str = fw.ORDER_FIXTURE
    # Walk again only the steps that failed last time, on the fixtures (of the
    # selection, or the whole rig) that have a failure for the patch as it is.
    retry_failed: bool = False


class FixtureAnswer(BaseModel):
    fixture_id: int
    result: str
    note: Optional[str] = Field(default=None, max_length=fw.NOTE_MAX)


class MarkStep(BaseModel):
    # For every fixture lit in this step, except those in ``fixtures``.
    result: str
    note: Optional[str] = Field(default=None, max_length=fw.NOTE_MAX)
    walk_id: Optional[str] = None
    fixtures: Optional[List[FixtureAnswer]] = Field(default=None, max_length=2000)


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
    if state is not None and walk is not None and not blocked:
        for f in walk.holding.values():
            blocked = setup_check.output_block_reason(dmx, f.universe, f.dmx_address, f.channel_count)
            if blocked:
                break
    return {"rig_id": rig_id, "walk": state, "output_blocked_reason": blocked,
            "idle_timeout_s": fw.IDLE_TIMEOUT_S}


def _require_walk(rig_id: int, walk_id: Optional[str]) -> fw.Walk:
    walk = walk_runner.get(rig_id)
    if walk is None or (walk_id is not None and walk.walk_id != walk_id):
        raise HTTPException(status_code=404, detail="No function walk is running on this rig.")
    return walk


async def save_answers(db: AsyncSession, rig_id: int, walk: fw.Walk,
                       answered: List[Tuple[fw.WalkFixture, Dict[str, Dict[str, Any]]]],
                       ) -> List[Dict[str, Any]]:
    """Keep each fixture's answers from this walk on the rig, replacing its last walk.

    One record per fixture, stamped with the universe, address and mode it
    was walked at, whether it was walked alone or with the rest of a group.
    A retry's answers arrive already merged over the earlier walk's.
    """
    rig = await _require_rig(rig_id, db)
    walks = dict(rig.function_walks) if isinstance(rig.function_walks, dict) else {}
    records = []
    for fixture, answers in answered:
        record = fw.fixture_record(walk.walk_id, fixture.label, fixture.signature, answers)
        walks[str(fixture.fixture_id)] = record
        records.append(record)
    # A new dict, so the JSON column is seen as changed.
    rig.function_walks = walks
    await db.commit()
    return records


async def _rig_rows(db: AsyncSession, rig_id: int) -> List[RigFixture]:
    """The rig's fixtures in patch order, with their modes and channels."""
    query = (select(RigFixture).where(RigFixture.rig_id == rig_id)
             .options(selectinload(RigFixture.mode).selectinload(FixtureMode.channels))
             .order_by(RigFixture.universe, RigFixture.dmx_address, RigFixture.id))
    return list((await db.execute(query)).scalars().all())


def _failed_keys(record: Any, signature: str) -> List[str]:
    """Step keys this saved record says failed, if it is about the patch as it is now.

    None for a light marked no response: retrying a step will not light a unit
    that does not answer. Find its address, then Re-walk it in full.
    """
    if not isinstance(record, dict) or record.get("signature") != signature:
        return []
    results = record.get("results")
    if not isinstance(results, dict) or fw.no_response_step(results) is not None:
        return []
    return [k for k, v in results.items() if isinstance(v, dict) and v.get("result") == fw.RESULT_FAIL]


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.post("/rigs/{rig_id}/function-walk/start")
async def start_walk(rig_id: int, body: StartWalk, request: Request = None,
                     db: AsyncSession = Depends(get_db)):
    """Start walking one fixture, a list of them, a group or the whole rig, in patch order."""
    if body.others not in fw.OTHERS_CHOICES:
        raise HTTPException(status_code=422, detail=f"others must be one of {list(fw.OTHERS_CHOICES)}")
    if body.order not in fw.ORDERS:
        raise HTTPException(status_code=422, detail=f"order must be one of {list(fw.ORDERS)}")
    rig = await _require_rig(rig_id, db)
    service = get_test_service(request)
    dmx = getattr(request.app.state, "dmx_controller", None)

    rows = await _rig_rows(db, rig_id)
    if body.fixture_id is not None:
        chosen = [rf for rf in rows if rf.id == body.fixture_id]
    elif body.fixture_ids:
        wanted = set(body.fixture_ids)
        chosen = [rf for rf in rows if rf.id in wanted]
    elif body.group:
        chosen = [rf for rf in rows if _in_group(rf, body.group)]
    elif body.whole_rig or body.retry_failed:
        chosen = list(rows)
    else:
        raise HTTPException(status_code=422, detail=(
            "Name a fixture_id, fixture_ids, a group, or whole_rig."))
    if not chosen:
        raise HTTPException(status_code=404, detail=(
            "No such fixture in this rig." if not (body.whole_rig or body.retry_failed)
            else "This rig has no fixtures to walk."))

    # Retry: only the fixtures with a failure that still counts, only those steps.
    saved = rig.function_walks if isinstance(rig.function_walks, dict) else {}
    retry_keys: Dict[int, List[str]] = {}
    base: Optional[Dict[int, Dict[str, Dict[str, Any]]]] = None
    if body.retry_failed:
        for rf in chosen:
            signature = setup_check.patch_signature(rf.universe, rf.dmx_address, rf.mode_id)
            keys = _failed_keys(saved.get(str(rf.id)), signature)
            if keys:
                retry_keys[rf.id] = keys
        chosen = [rf for rf in chosen if rf.id in retry_keys]
        if not chosen:
            raise HTTPException(status_code=409, detail=(
                "Nothing failed last time, so there is nothing to walk again."))
        base = {rf.id: dict(saved[str(rf.id)].get("results") or {}) for rf in chosen}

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
        if rf.id in retry_keys:
            keys = set(retry_keys[rf.id])
            built.steps = [s for s in built.steps if s.key in keys]
            if not built.steps and not blocked:
                blocked = ("The steps that failed are no longer in this light's walk "
                           "(the safety settings may have changed). Walk it in full instead.")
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
    await address_finder.stop(service, reason="taken")

    try:
        await walk_runner.start(service, request.app.state, rig_id=rig_id,
                                fixtures=fixtures, others=body.others, order=body.order,
                                base=base)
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
    """Answer the step: ``result`` for every light in it, except those listed in ``fixtures``."""
    exceptions = {a.fixture_id: (a.result, a.note) for a in (body.fixtures or [])}
    for answer, _ in [(body.result, None), *exceptions.values()]:
        if answer not in fw.RESULTS:
            raise HTTPException(status_code=422, detail=f"result must be one of {list(fw.RESULTS)}")
    walk = _require_walk(rig_id, body.walk_id)
    service = get_test_service(request)
    try:
        answered = await walk_runner.mark(service, request.app.state, walk,
                                          body.result, body.note, exceptions)
    except LookupError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    records = await save_answers(db, rig_id, walk, answered)
    for (fixture, _), record in zip(answered, records):
        given = exceptions.get(fixture.fixture_id, (body.result,))[0]
        if given == fw.RESULT_FAIL:
            logger.warning("Function walk: rig %s fixture %s failed %s", rig_id,
                           fixture.fixture_id, record["failed"][-1:] or "")
        elif given == fw.RESULT_NO_RESPONSE:
            logger.warning("Function walk: rig %s fixture %s did not respond", rig_id, fixture.fixture_id)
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
                    "failed": fw.current_failures(record, signature),
                    # Worked out from the steps, so a record saved before no response existed reads False.
                    "no_response": fw.current_no_response(record, signature) is not None})
    return {"rig_id": rig_id, "fixtures": out}


def _summary(rig: Rig, rows: List[RigFixture]) -> Dict[str, Any]:
    """Every fixture in patch order, with each saved step's answer and note (services/fixture_test/walk_report.py)."""
    return walk_report.walk_summary(rig, rows)


@router.get("/rigs/{rig_id}/function-walk/summary")
async def walk_summary(rig_id: int, db: AsyncSession = Depends(get_db)):
    """Per fixture, per step: pass, fail or skip, with notes. Fixtures never walked are listed too."""
    rig = await _require_rig(rig_id, db)
    return _summary(rig, await _rig_rows(db, rig_id))


@router.get("/rigs/{rig_id}/function-walk/summary.csv")
async def walk_summary_csv(rig_id: int, db: AsyncSession = Depends(get_db)):
    rig = await _require_rig(rig_id, db)
    text = summary_csv(_summary(rig, await _rig_rows(db, rig_id)))
    safe = re.sub(r"[^A-Za-z0-9_-]+", "-", rig.name or f"rig-{rig_id}").strip("-") or f"rig-{rig_id}"
    return Response(content=text, media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="function-walk-{safe}.csv"'})


# ---------------------------------------------------------------------------
# Check DMX mode: fix the mode from a failed step (services/fixture_test/walk_mode_fix.py)
# ---------------------------------------------------------------------------


class ModeChange(BaseModel):
    mode_id: int


class ModeUndo(BaseModel):
    undo_token: str = Field(min_length=1, max_length=64)


async def _mode_rows(db: AsyncSession, rig_id: int):
    rig, rows, _ = await _get_rig_fixtures_with_channels(rig_id, db)
    return rig, list(rows)


def _find(rows: List[RigFixture], fixture_id: int) -> RigFixture:
    for rf in rows:
        if rf.id == fixture_id:
            return rf
    raise HTTPException(status_code=404, detail="No such fixture in this rig.")


async def _profile_modes(db: AsyncSession, rf: RigFixture) -> List[FixtureMode]:
    """The fixture's profile's modes, with their channels (the layout is what is compared)."""
    if rf.fixture_id is None:
        return []
    query = (select(FixtureMode).where(FixtureMode.fixture_id == rf.fixture_id)
             .options(selectinload(FixtureMode.channels)).order_by(FixtureMode.channel_count, FixtureMode.id))
    return list((await db.execute(query)).scalars().all())


def _walking(rig_id: int, fixture_id: int) -> bool:
    """A walk with this light that is not let go: running, or finished but able to step Back into it."""
    walk = walk_runner.get(rig_id)
    return (walk is not None and walk.status != fw.STATUS_RELEASED
            and any(f.fixture_id == fixture_id for f in walk.fixtures))


def _signature(rf: RigFixture) -> str:
    return setup_check.patch_signature(rf.universe, rf.dmx_address, rf.mode_id)


@router.get("/rigs/{rig_id}/function-walk/mode-check/{fixture_id}")
async def mode_check(rig_id: int, fixture_id: int, db: AsyncSession = Depends(get_db)):
    """The profile's other DMX modes, ranked by how well each explains what failed. Reads only."""
    rig, rows = await _mode_rows(db, rig_id)
    rf = _find(rows, fixture_id)
    walks = rig.function_walks if isinstance(rig.function_walks, dict) else {}
    failed = walk_mode_fix.failed_functions(walks.get(str(rf.id)), _signature(rf))
    return {"rig_id": rig_id, **walk_mode_fix.rank_modes(rf, await _profile_modes(db, rf), rows, failed)}


@router.post("/rigs/{rig_id}/function-walk/mode-check/{fixture_id}/apply")
async def apply_mode(rig_id: int, fixture_id: int, body: ModeChange,
                     dry_run: bool = Query(False, description="Answer the change and change nothing."),
                     db: AsyncSession = Depends(get_db)):
    """Set this fixture to the mode the operator picked, after they confirm.

    Refused (409) when the new footprint would overlap another fixture or run
    past 512, or while a walk that includes the fixture is running. Writes
    `mode_id` only, through the same write as readiness Set modes, and keeps
    one step of undo with a token (POST .../mode-check/undo). Sends nothing to
    the lights. The fixture's saved walk stops counting (its patch changed), so
    walk it again. With dry_run it answers the same plan and writes nothing.
    """
    rig, rows = await _mode_rows(db, rig_id)
    rf = _find(rows, fixture_id)
    mode = next((m for m in await _profile_modes(db, rf) if m.id == body.mode_id), None)
    if mode is None:
        raise HTTPException(status_code=422, detail="That mode is not one of this light's profile.")
    if mode.id == rf.mode_id:
        raise HTTPException(status_code=422, detail=f"{_label(rf)} is already in {mode.name}.")
    plan = walk_mode_fix.plan_change(rf, mode, rows)
    walks = rig.function_walks if isinstance(rig.function_walks, dict) else {}
    had_walk = isinstance(walks.get(str(rf.id)), dict) and walks[str(rf.id)].get("signature") == _signature(rf)
    if plan["refused"]:
        message = (f"Cannot set {plan['label']} to {mode.name}: "
                   + " ".join(c["message"] for c in plan["collisions"][:3])
                   + " Nothing was changed. Re-address first, or pick another mode.")
        if not dry_run:
            raise HTTPException(status_code=409, detail={"message": message, "collisions": plan["collisions"]})
        return {"rig_id": rig_id, "dry_run": True, **plan, "message": message, "undo": None}
    if dry_run:
        return {"rig_id": rig_id, "dry_run": True, **plan, "undo": None, "walk_goes_stale": had_walk,
                "message": f"Would set {plan['label']} to {mode.name} ({plan['after']['footprint']})."}
    if _walking(rig_id, rf.id):
        raise HTTPException(status_code=409, detail=(
            "A function walk with this light is running (or finished but not stopped). "
            "Stop the walk first, then change the mode."))

    token = uuid.uuid4().hex
    after_signature = setup_check.patch_signature(rf.universe, rf.dmx_address, mode.id)
    await readiness_endpoints.write_modes(db, rig, rows, {rf.id: mode.id}, undo_token=token,
                                          signatures={str(rf.id): after_signature})
    logger.info("Check DMX mode: rig %s fixture %s set to mode %s", rig_id, rf.id, mode.id)
    return {
        "rig_id": rig_id, "dry_run": False, **plan,
        "undo": {"token": token, "label": "Undo mode change"},
        "walk_goes_stale": had_walk,
        "message": (f"Set {plan['label']} to {mode.name} ({plan['after']['footprint']}). Set the same mode on "
                    "the unit itself, then walk it again: the earlier walk no longer counts."),
    }


@router.post("/rigs/{rig_id}/function-walk/mode-check/undo")
async def undo_mode(rig_id: int, body: ModeUndo, db: AsyncSession = Depends(get_db)):
    """Put back exactly the mode the last Check DMX mode change replaced.

    Refused (409), with nothing put back, when another change has replaced
    that undo since, or the fixture's patch (universe, address or mode) is no
    longer what the change left.
    """
    restored = await _undo_with_token(db, rig_id, body.undo_token, readiness_undo.FIX_SET_MODES,
                                      "mode change", "DMX mode")
    names = ", ".join(r["name"] or f"Fixture {r['id']}" for r in restored)
    return {"rig_id": rig_id, "restored": restored, "undo": None,
            "message": f"Undid the mode change: {names} back on the DMX mode it had."}


async def _undo_with_token(db: AsyncSession, rig_id: int, token: str, fix: str,
                           change: str, what: str) -> List[Dict[str, Any]]:
    """Put back exactly what the change with this undo token replaced, or refuse (409) and change nothing.

    Refused when another change has replaced the undo since (the token, or the
    kind of fix, is no longer the rig's last), or when a fixture it changed has
    been re-patched since (its universe, address or mode is not what the
    change left). Check DMX mode and Find address both undo through here.
    """
    rig, rows = await _mode_rows(db, rig_id)
    record = rig.readiness_undo if isinstance(rig.readiness_undo, dict) else None
    if record is None or record.get("undo_token") != token or record.get("fix") != fix:
        raise HTTPException(status_code=409, detail={"message": (
            f"This {change} can no longer be undone: another change has been made since. "
            f"Nothing was put back. Set the {what} by hand."), "stale": []})
    by_id = {rf.id: rf for rf in rows}
    left = record.get("signatures") or {}
    moved = [{"id": int(i), "name": (by_id[int(i)].name if int(i) in by_id else f"Fixture {i}"),
              "reason": "changed" if int(i) in by_id else "removed"}
             for i, sig in left.items() if int(i) not in by_id or _signature(by_id[int(i)]) != sig]
    plan = readiness_undo.plan_undo(rows, record)
    stale = plan["stale"] or moved
    if stale:
        raise HTTPException(status_code=409, detail={"message": (
            f"Cannot undo the {change}: {', '.join(s['name'] or 'a fixture' for s in stale)} has been "
            f"re-patched since. Nothing was put back. Set the {what} by hand."), "stale": stale})
    restored = readiness_undo.restore(plan)
    rig.readiness_undo = None
    await db.flush()
    if fix == readiness_undo.FIX_SET_MODES:
        readiness_endpoints._forget_modes(db, [rf for rf, _ in plan["restore"]])
    return restored


# ---------------------------------------------------------------------------
# Find address: where is the light that does not answer (services/fixture_test/walk_address_find.py)
# ---------------------------------------------------------------------------


class StartFind(BaseModel):
    fixture_id: int
    # Also try this universe (counted from 0), after the fixture's own universe's likely addresses.
    other_universe: Optional[int] = Field(default=None, ge=0, le=32767)


class FindMove(BaseModel):
    find_id: Optional[str] = None


class AddressChange(BaseModel):
    universe: int = Field(ge=0, le=32767)
    dmx_address: int = Field(ge=1, le=512)


def _find_payload(rig_id: int, request: Request) -> Dict[str, Any]:
    find = address_finder.get(rig_id)
    dmx = getattr(request.app.state, "dmx_controller", None)
    blocked = setup_check.output_block_reason(dmx)
    if not blocked and find is not None and find.lit is not None:
        blocked = setup_check.output_block_reason(dmx, find.lit[0], find.lit[1], find.channel_count)
    return {"rig_id": rig_id, "find": address_finder.state(find), "output_blocked_reason": blocked,
            "idle_timeout_s": fw.IDLE_TIMEOUT_S}


def _require_find(rig_id: int, find_id: Optional[str]) -> walk_address_find.Find:
    find = address_finder.get(rig_id)
    if find is None or (find_id is not None and find.find_id != find_id):
        raise HTTPException(status_code=404, detail="Find address is not running on this rig.")
    return find


def _had_walk(rig: Rig, rf: RigFixture) -> bool:
    walks = rig.function_walks if isinstance(rig.function_walks, dict) else {}
    record = walks.get(str(rf.id))
    return isinstance(record, dict) and record.get("signature") == _signature(rf)


@router.post("/rigs/{rig_id}/function-walk/address-find/start")
async def start_find(rig_id: int, body: StartFind, request: Request = None,
                     db: AsyncSession = Depends(get_db)):
    """Light this fixture's footprint at the likeliest free start address, the room dark.

    Refused (409) while blackout is on or the grand master or venue limit is at
    zero, as the walk is, and for a light with no DMX mode (its footprint is
    unknown). Takes the wire from a walk, a setup check or the walkthrough.
    """
    rig, rows = await _mode_rows(db, rig_id)
    rf = _find(rows, body.fixture_id)
    if rf.mode is None or not rf.mode.channels:
        raise HTTPException(status_code=409, detail=(
            f"{_label(rf)} has no DMX mode, so how many channels it takes is unknown. Set its mode first."))
    dmx = getattr(request.app.state, "dmx_controller", None)
    blocked = setup_check.output_block_reason(dmx)
    if blocked:
        raise HTTPException(status_code=409, detail=blocked)
    level = int(round(255 * rig_identify._venue_intensity_cap(request.app.state)))
    if level <= 0:
        raise HTTPException(status_code=409, detail=(
            "The venue intensity limit is set to zero, so the light would not be seen. Raise it first."))
    service = get_test_service(request)
    channels = list(rf.mode.channels)
    count = max(1, int(rf.mode.channel_count or 0))
    values = walk_address_find.steady_look(channels, service._build_channel_map(channels), count, level,
                                           **_flash_policy(dmx))
    if not values:
        raise HTTPException(status_code=409, detail=(
            "This light's mode has no dimmer or colour channel, so it cannot be turned on to find it."))
    found = walk_address_find.candidates(rf, rows, count, other_universe=body.other_universe)
    if not found:
        raise HTTPException(status_code=409, detail=(
            f"There is no free address where {_label(rf)}'s {count} channels would fit."))

    # One owner of the wire at a time.
    for session in list(rig_identify._sessions.values()):
        await rig_identify._end_session(session, service)
    await setup_hold.release(service)
    await walk_runner.stop(service, reason="taken")
    try:
        await address_finder.start(service, request.app.state, rig_id=rig_id, fixture_id=rf.id,
                                   label=_label(rf), universe=rf.universe or 0, dmx_address=rf.dmx_address,
                                   channel_count=count, values=values, candidates=found)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    logger.info("Find address: rig %s fixture %s, %s candidates", rig_id, rf.id, len(found))
    return _find_payload(rig_id, request)


@router.get("/rigs/{rig_id}/function-walk/address-find")
async def find_state(rig_id: int, request: Request = None):
    """Which address is lit. Reading it does not keep the light up: only Next, Back and answers do."""
    return _find_payload(rig_id, request)


async def _find_move(rig_id: int, body: Optional[FindMove], request: Request, delta: int):
    find = _require_find(rig_id, body.find_id if body else None)
    try:
        await address_finder.move(get_test_service(request), request.app.state, find, delta)
    except LookupError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return _find_payload(rig_id, request)


@router.post("/rigs/{rig_id}/function-walk/address-find/next")
async def find_next(rig_id: int, body: Optional[FindMove] = None, request: Request = None):
    return await _find_move(rig_id, body, request, +1)


@router.post("/rigs/{rig_id}/function-walk/address-find/back")
async def find_back(rig_id: int, body: Optional[FindMove] = None, request: Request = None):
    return await _find_move(rig_id, body, request, -1)


@router.post("/rigs/{rig_id}/function-walk/address-find/stop")
async def find_stop(rig_id: int, request: Request = None):
    """Light dark, show back. Not an error when nothing is held."""
    find = address_finder.get(rig_id)
    stopped = None
    if find is not None:
        stopped = await address_finder.stop(get_test_service(request), find.find_id)
    payload = _find_payload(rig_id, request)
    payload["stopped"] = stopped is not None
    return payload


@router.post("/rigs/{rig_id}/function-walk/address-find/lit")
async def find_lit(rig_id: int, body: Optional[FindMove] = None, request: Request = None,
                   db: AsyncSession = Depends(get_db)):
    """"That one lit": let go of the light and answer the change it would take (a dry run, nothing written)."""
    find = _require_find(rig_id, body.find_id if body else None)
    try:
        chosen = await address_finder.lit(get_test_service(request), find)
    except LookupError as e:
        raise HTTPException(status_code=409, detail=str(e))
    rig, rows = await _mode_rows(db, rig_id)
    rf = _find(rows, find.fixture_id)
    payload = _find_payload(rig_id, request)
    payload["plan"] = _address_plan(rig, rf, rows, chosen["universe"], chosen["dmx_address"], dry_run=True)
    return payload


def _address_plan(rig: Rig, rf: RigFixture, rows: List[RigFixture], universe: int, address: int,
                  dry_run: bool) -> Dict[str, Any]:
    plan = walk_address_find.plan_move(rf, universe, address, rows)
    out = {"rig_id": rig.id, "dry_run": dry_run, **plan, "undo": None, "walk_goes_stale": _had_walk(rig, rf),
           "locked": bool(rf.is_address_locked)}
    if plan["refused"]:
        out["message"] = (f"Cannot move {plan['label']} to {plan['after']['address_label']}: "
                          + " ".join(c["message"] for c in plan["collisions"][:3]) + " Nothing was changed.")
    elif rf.is_address_locked:
        out["refused"] = True
        out["message"] = (f"{plan['label']}'s address is locked, so it cannot be moved from here. "
                          "Unlock it in the patch first. Nothing was changed.")
    else:
        out["message"] = (f"Would move {plan['label']} from {plan['before']['footprint']} "
                          f"to {plan['after']['footprint']}.")
    return out


@router.post("/rigs/{rig_id}/function-walk/address-find/{fixture_id}/apply")
async def apply_address(rig_id: int, fixture_id: int, body: AddressChange, request: Request = None,
                        dry_run: bool = Query(False, description="Answer the change and change nothing."),
                        db: AsyncSession = Depends(get_db)):
    """Move this fixture's start to the address that lit, after the operator confirms.

    Refused (409) when the footprint there would overlap another fixture or run
    past 512, when the fixture's address is locked, or while a walk that
    includes it is running (or finished and not stopped). Writes `universe` and
    `dmx_address` only, through the same write as readiness Re-address, with one
    step of undo by token (POST .../address-find/undo). Sends nothing to the
    lights (a Find address hold on this fixture is let go first). The saved
    walk stops counting (its patch changed), so walk it again.
    """
    rig, rows = await _mode_rows(db, rig_id)
    rf = _find(rows, fixture_id)
    if rf.mode is None:
        raise HTTPException(status_code=422, detail=f"{_label(rf)} has no DMX mode, so its footprint is unknown.")
    if (rf.universe or 0) == body.universe and rf.dmx_address == body.dmx_address:
        raise HTTPException(status_code=422, detail=(
            f"{_label(rf)} is already at {walk_mode_fix.address_label(body.universe, body.dmx_address)}."))
    plan = _address_plan(rig, rf, rows, body.universe, body.dmx_address, dry_run=dry_run)
    if dry_run:
        return plan
    if plan["refused"]:
        raise HTTPException(status_code=409, detail={"message": plan["message"], "collisions": plan["collisions"]})
    if _walking(rig_id, rf.id):
        raise HTTPException(status_code=409, detail=(
            "A function walk with this light is running (or finished but not stopped). "
            "Stop the walk first, then change the address."))
    find = address_finder.get(rig_id)
    if find is not None and find.fixture_id == rf.id:
        await address_finder.stop(get_test_service(request), find.find_id, reason="applied")

    token = uuid.uuid4().hex
    after_signature = setup_check.patch_signature(body.universe, body.dmx_address, rf.mode_id)
    await readiness_endpoints.write_addresses(db, rig, rows, {rf.id: (body.universe, body.dmx_address)},
                                              undo_token=token, signatures={str(rf.id): after_signature})
    logger.info("Find address: rig %s fixture %s moved to %s", rig_id, rf.id, plan["after"]["address_label"])
    return {
        **plan, "dry_run": False,
        "undo": {"token": token, "label": "Undo address change"},
        "message": (f"Moved {plan['label']} to {plan['after']['footprint']}. Leave the unit where it is "
                    "(it already answers there), then walk it again: the earlier walk no longer counts."),
    }


@router.post("/rigs/{rig_id}/function-walk/address-find/undo")
async def undo_address(rig_id: int, body: ModeUndo, db: AsyncSession = Depends(get_db)):
    """Put back exactly the address the last Find address change replaced.

    Refused (409), with nothing put back, when another change has replaced
    that undo since, or the fixture's patch (universe, address or mode) is no
    longer what the change left.
    """
    restored = await _undo_with_token(db, rig_id, body.undo_token, readiness_undo.FIX_READDRESS,
                                      "address change", "address")
    names = ", ".join(r["name"] or f"Fixture {r['id']}" for r in restored)
    return {"rig_id": rig_id, "restored": restored, "undo": None,
            "message": f"Undid the address change: {names} back at the address it had."}


async def release_find_for_socket(rig_id: int, find_id: Optional[str], service: Any) -> bool:
    """The dialog's socket closed: let go of the light it was finding."""
    find = address_finder.get(rig_id)
    if find is None or (find_id and find.find_id != find_id):
        return False
    return (await address_finder.stop(service, find.find_id, reason="disconnected")) is not None


@ws_router.websocket("/function-walk/{rig_id}/address-find")
async def find_socket(websocket: WebSocket, rig_id: int):
    """Open while the Find address dialog is. When it closes the light is let go of (dead-man)."""
    from app.api.endpoints.websocket import reject_unauthenticated

    if await reject_unauthenticated(websocket):
        return
    find_id = websocket.query_params.get("find_id") or None
    await websocket.accept()
    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break
    except WebSocketDisconnect:
        pass
    except Exception:  # pragma: no cover - any end of the socket is the same
        logger.debug("Find address socket ended", exc_info=True)
    finally:
        if address_finder.get(rig_id) is not None:
            try:
                service = get_test_service(websocket)
            except HTTPException:
                service = None
            if service is not None:
                await release_find_for_socket(rig_id, find_id, service)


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
