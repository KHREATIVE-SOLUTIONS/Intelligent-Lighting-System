"""
DMX Control API Endpoints
=========================

Endpoints for DMX/ArtNet control operations.
"""

import asyncio
import ipaddress
import secrets
import time
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, StrictInt, StrictStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import get_db
from app.schemas.dmx import (
    DMXFrame, DMXUniverse, ArtNetConfig,
    DMXFixtureState, DMXSceneState,
    DMXCueCommand, DMXBlackoutCommand,
)
from app.services.dmx import artnet_discovery, artnet_target, universe_check
from app.services.rig import universe_shift

router = APIRouter()

# One scan at a time: two at once would race for port 6454 and the loser
# would listen on a spare port and miss replies.
_discovery_lock: Optional[asyncio.Lock] = None


def _get_discovery_lock() -> asyncio.Lock:
    global _discovery_lock
    if _discovery_lock is None:
        _discovery_lock = asyncio.Lock()
    return _discovery_lock


async def _scan(request: Request, timeout: float) -> artnet_discovery.DiscoveryResult:
    """One ArtPoll scan, kept on app.state for the universe check.

    The raw nodes are kept, not their mapped universes: the check maps them
    again against the engine's Net/Sub-Net as they are when it runs.
    """
    async with _get_discovery_lock():
        try:
            result = await asyncio.to_thread(artnet_discovery.discover_nodes, timeout)
        except OSError as e:
            raise HTTPException(
                status_code=503,
                detail=f"Could not open a network socket for Art-Net discovery: {e}",
            )
    request.app.state.artnet_last_scan = {"nodes": list(result.nodes), "at": time.time()}
    return result


def last_scan(app_state) -> Optional[dict]:
    """What the last discovery scan heard, or None when none has run."""
    scan = getattr(app_state, "artnet_last_scan", None)
    return scan if isinstance(scan, dict) else None


def live_patch_counts(app_state) -> dict:
    """universe -> fixtures for the rig the engine is running now."""
    manager = getattr(app_state, "fixture_manager", None)
    if manager is None:
        engine = getattr(app_state, "effects_engine", None)
        manager = getattr(engine, "fixtures", None)
    fixtures = getattr(manager, "fixtures", None) or {}
    values = fixtures.values() if isinstance(fixtures, dict) else fixtures
    return universe_check.patched_counts(getattr(f, "universe", 0) for f in values)


def universe_check_for(app_state, patched: dict) -> dict:
    """Compare ``patched`` with the current output target, from the last scan only."""
    controller = getattr(app_state, "dmx_controller", None)
    scan = last_scan(app_state)
    result = universe_check.compare_universes(
        patched,
        target_ip=controller.target_ip if controller is not None else None,
        nodes=scan["nodes"] if scan is not None else None,
        net=controller.config.net if controller is not None else 0,
        subnet=controller.config.subnet if controller is not None else 0,
        offset=output_offset(controller),
    )
    result["scanned_at"] = scan["at"] if scan is not None else None
    return result


def output_offset(controller) -> int:
    """The universe offset output uses (or is switching to); 0 without a controller."""
    if controller is None:
        return 0
    value = getattr(controller, "universe_offset", None)
    if value is None:
        value = getattr(getattr(controller, "config", None), "universe_offset", 0)
    return int(value or 0)


UNIVERSE_CHECK_MAX_SCAN = 2.0


@router.get("/universe-check")
async def get_universe_check(
    request: Request,
    scan: bool = Query(False, description="ArtPoll the network first (0.5-2 s) instead of using the last scan."),
    timeout: float = Query(1.0, description="Listening time for scan=true, clamped to 0.5-2 s."),
):
    """The universes the live rig is patched on against what the output target node outputs.

    Per universe: ``ok``, ``not_output_by_node`` or ``node_only`` (the node
    outputs it, nothing is patched). ``off_by_one`` is set when every patched
    universe is exactly one away from one the node outputs. ``status`` is
    ``unknown`` with a ``reason`` for a broadcast target or a target that did
    not answer the scan. Sends nothing but the ArtPoll of ``scan=true``; never DMX.
    """
    scan_warnings: list = []
    if scan:
        clamped = min(UNIVERSE_CHECK_MAX_SCAN, artnet_discovery.clamp_timeout(timeout))
        found = await _scan(request, clamped)
        scan_warnings = list(found.warnings)
    result = universe_check_for(request.app.state, live_patch_counts(request.app.state))
    live = getattr(request.app.state, "live_rig", None) or {}
    result["rig"] = {
        "id": live.get("id"), "name": live.get("name"), "demo": bool(live.get("demo", False)),
    }
    result["scanned"] = scan
    result["scan_warnings"] = scan_warnings
    return result


# ---------------------------------------------------------------------------
# Off-by-one fixes. Both are operator-confirmed (the UI dry-runs first) and
# neither sends DMX: a patch shift goes through the rig rebuild Activate uses,
# an output offset is switched by the transmitter between two frames.
# ---------------------------------------------------------------------------


class ShiftPatchRequest(BaseModel):
    shift: StrictInt
    dry_run: bool = True


class UndoShiftRequest(BaseModel):
    token: StrictStr


class OffsetOutputRequest(BaseModel):
    # Either a shift on top of the current offset (the hint's +1 or -1), or
    # the offset itself (0 puts output back to plain numbering).
    shift: Optional[StrictInt] = None
    offset: Optional[StrictInt] = Field(default=None, ge=-16, le=16)


def _valid_shift(shift: int) -> int:
    if shift not in universe_shift.VALID_SHIFTS:
        raise HTTPException(status_code=422, detail=f"shift must be 1 or -1, not {shift}")
    return shift


def _live_rig_id(request: Request) -> int:
    live = getattr(request.app.state, "live_rig", None) or {}
    if live.get("demo") or live.get("id") is None:
        raise HTTPException(
            status_code=409,
            detail="The rig on stage is the demo rig, which has no saved patch to shift. "
                   "Activate the venue's rig first, or use Offset output.",
        )
    return int(live["id"])


def _patch_rows(rig) -> List[dict]:
    from app.api.endpoints.rigs import _rig_fixture_footprint

    return [
        {"id": rf.id, "name": rf.name, "universe": rf.universe, "dmx_address": rf.dmx_address,
         "footprint": _rig_fixture_footprint(rf), "mode_id": rf.mode_id, "is_active": rf.is_active}
        for rf in rig.fixtures
    ]


async def _load_live_patch(db: AsyncSession, rig_id: int):
    from app.services.rig.rig_loader import load_rig_for_engine

    rig = await load_rig_for_engine(db, rig_id)
    if rig is None:
        raise HTTPException(status_code=404, detail=f"The rig on stage (id {rig_id}) is not in the database.")
    return rig


async def _apply_universes(request: Request, db: AsyncSession, rig_id: int, universes: dict) -> List[dict]:
    """Patch ``universes`` (fixture id -> universe) and put the rebuilt rig on stage.

    The Activate path: write, rebuild, refuse with nothing changed if the
    rebuilt rig has a problem, commit, install between two engine frames.
    Groups, positions and every export read the same rows, so they follow.
    """
    from app.services.rig.live_rig import install_patched_rig, rig_problems
    from app.services.rig.rig_loader import build_manager_from_rig

    rig = await _load_live_patch(db, rig_id)
    for rf in rig.fixtures:
        if rf.id in universes:
            rf.universe = universes[rf.id]
    await db.flush()
    rig = await _load_live_patch(db, rig_id)
    manager = build_manager_from_rig(rig)
    problems = rig_problems(manager)
    if problems:
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="The patch was not changed: the moved rig would not run. " + "; ".join(problems[:5]),
        )
    rows = _patch_rows(rig)
    name = rig.name
    await db.commit()
    # No await from here to the return: the engine changes rig between two frames.
    install_patched_rig(request.app, manager, rig_id=rig_id, name=name)
    return rows


def _check_now(request: Request) -> dict:
    return universe_check_for(request.app.state, live_patch_counts(request.app.state))


@router.post("/universe-check/shift-patch")
async def shift_patch(body: ShiftPatchRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """Move every fixture the show drives one universe up or down, addresses unchanged.

    ``dry_run`` (the default) changes nothing and lists each fixture's old and
    new universe with any problem: a universe below 0 or above 15, or channels
    landing on a switched-off fixture that stays put. A real run is refused
    with 409 while any problem stands; otherwise it applies in one step and
    returns an ``undo_token`` for POST /universe-check/undo-shift. Only the
    last shift can be undone. Sends no DMX.
    """
    from app.services.rig.live_rig import live_rig_version

    shift = _valid_shift(body.shift)
    rig_id = _live_rig_id(request)
    rig = await _load_live_patch(db, rig_id)
    rows = _patch_rows(rig)
    plan = universe_shift.plan_shift(rows, shift)
    answer = {"rig": {"id": rig_id, "name": rig.name}, **plan, "dry_run": body.dry_run}
    if body.dry_run:
        return answer
    if not plan["moves"]:
        raise HTTPException(status_code=409, detail="Nothing in the rig on stage is switched on, so nothing moves.")
    if plan["problems"]:
        raise HTTPException(
            status_code=409,
            detail="The patch was not shifted: " + " ".join(plan["problems"][:5]),
        )

    previous = {m["id"]: m["old_universe"] for m in plan["moves"]}
    after = await _apply_universes(request, db, rig_id, {m["id"]: m["new_universe"] for m in plan["moves"]})
    token = secrets.token_urlsafe(16)
    request.app.state.universe_shift_undo = {
        "token": token, "rig_id": rig_id, "shift": shift, "previous": previous,
        "fingerprint": universe_shift.fingerprint(after),
    }
    return {
        **answer, "applied": True, "undo_token": token,
        "live_rig_version": live_rig_version(request.app), "check": _check_now(request),
    }


@router.post("/universe-check/undo-shift")
async def undo_shift(body: UndoShiftRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """Put every fixture back on the universe it had before the last patch shift.

    Refused with 409 for any token but the last shift's, once it has been
    used, or when the patch has changed since (a fixture moved, added,
    removed or switched). Sends no DMX.
    """
    from app.services.rig.live_rig import live_rig_version

    saved = getattr(request.app.state, "universe_shift_undo", None)
    if not isinstance(saved, dict) or not secrets.compare_digest(str(saved.get("token")), body.token):
        raise HTTPException(status_code=409, detail="Only the last patch shift can be undone, and this is not it.")
    live = getattr(request.app.state, "live_rig", None) or {}
    if live.get("id") != saved["rig_id"]:
        raise HTTPException(status_code=409, detail="Another rig is on stage now, so the shift cannot be undone.")
    rig = await _load_live_patch(db, saved["rig_id"])
    rows = _patch_rows(rig)
    if universe_shift.fingerprint(rows) != saved["fingerprint"]:
        raise HTTPException(
            status_code=409,
            detail="The patch has changed since the shift, so undoing it could move the wrong fixtures. "
                   "Shift it back by hand or with Shift patch.",
        )
    moves = universe_shift.undo_moves(saved["previous"], rows)
    await _apply_universes(request, db, saved["rig_id"], {m["id"]: m["new_universe"] for m in moves})
    request.app.state.universe_shift_undo = None
    return {
        "undone": True, "moves": moves,
        "live_rig_version": live_rig_version(request.app), "check": _check_now(request),
    }


@router.post("/universe-check/offset-output")
async def offset_output(body: OffsetOutputRequest, request: Request):
    """Keep the patch and send Art-Net with a universe offset (-16..16).

    ``shift`` adds the hint's +1 or -1 to the current offset; ``offset`` sets
    it outright. Goes out through the one sender and the output stage: while
    live, the transmitter switches between two frames with one dark frame on
    the old and the new mapping, so no node gets another universe's levels.
    Saved with the remembered Art-Net target. Sends nothing itself.
    """
    controller = getattr(request.app.state, "dmx_controller", None)
    if controller is None:
        raise HTTPException(status_code=500, detail="DMX controller not initialized")
    if (body.shift is None) == (body.offset is None):
        raise HTTPException(status_code=422, detail="Give either shift (1 or -1) or offset (-16..16), not both.")
    before = output_offset(controller)
    new = body.offset if body.offset is not None else before + _valid_shift(body.shift)
    universes = sorted(set(live_patch_counts(request.app.state)) | set(controller.active_universes))
    problem = controller.offset_problem(new, universes)
    if problem:
        raise HTTPException(status_code=409, detail=f"The output was not changed: {problem}")
    controller.set_universe_offset(new, universes)

    target = controller.target_ip
    mode = "broadcast" if target.endswith(".255") else "unicast"
    memory = _target_memory(request)
    node_name = memory.saved.node_name if memory.saved is not None and memory.saved.ip == target else None
    remembered = _remember(request, target, mode, node_name)
    return {
        "universe_offset": new, "previous_offset": before,
        "switching": controller.is_connected and new != before,
        **remembered, "target_info": _target_info(request), "check": _check_now(request),
    }


@router.get("/artnet/discover")
async def discover_artnet_nodes(
    request: Request,
    timeout: float = Query(artnet_discovery.DEFAULT_TIMEOUT),
):
    """Find Art-Net nodes with an ArtPoll and list what each one outputs.

    Only polls and listens: nothing is sent that changes a node. ``timeout``
    is clamped to 0.5-5 s rather than rejected.

    Universe numbering: each output port carries a 15-bit Port-Address
    (Net << 8 | Sub-Net << 4 | Universe). ``app_universe`` is the universe
    number to use in this app for that port: 0-15 when the port is on the
    engine's own Net/Sub-Net (the same rule the engine sends by), otherwise
    the full Port-Address when that is above 15, and null when the engine
    cannot reach it without changing its Net/Sub-Net.
    """
    controller = getattr(request.app.state, 'dmx_controller', None)
    net = controller.config.net if controller is not None else 0
    subnet = controller.config.subnet if controller is not None else 0
    current_target = controller.target_ip if controller is not None else None
    driven = set(controller.active_universes) if controller is not None else set()

    result = await _scan(request, artnet_discovery.clamp_timeout(timeout))

    warnings = list(result.warnings)
    offset = output_offset(controller)
    warnings.extend(artnet_discovery.map_universes(result.nodes, net, subnet, offset))

    nodes = []
    for node in result.nodes:
        data = node.to_dict()
        universes_out = sorted({
            p.app_universe for p in node.output_ports if p.app_universe is not None
        })
        data["universes_out"] = universes_out
        data["drives_live_universes"] = sorted(driven.intersection(universes_out))
        data["is_current_target"] = node.ip == current_target
        nodes.append(data)

    return {
        "nodes": nodes,
        "warnings": warnings,
        "timeout": result.timeout,
        "listen_port": result.listen_port,
        "polled": result.polled,
        "current_target": current_target,
        "target_info": _target_info(request),
        "engine_net": net,
        "engine_subnet": subnet,
        "universe_offset": offset,
        "universe_numbering": (
            "app_universe 0-15 = Port-Address engine Net:Sub-Net:0-15; "
            "above 15 = the full 15-bit Port-Address; null = out of reach; "
            "the universe offset is taken off the Port-Address first"
        ),
    }


class UseNodeRequest(BaseModel):
    ip: str
    # The node's short name from discovery, kept with the saved target so the
    # operator can tell which box it was. Optional; never trusted as anything
    # but a label.
    name: Optional[str] = None


def _unicast_ipv4(value: str) -> str:
    """The IP as a unicast IPv4 string, or a 400 that says why not."""
    problem = artnet_target.unicast_error(value)
    if problem:
        raise HTTPException(status_code=400, detail=problem)
    return str(ipaddress.IPv4Address(value.strip()))


def _target_memory(request: Request) -> artnet_target.TargetMemory:
    return artnet_target.memory_for(request.app.state)


def _remember(request: Request, ip: str, mode: str, node_name: Optional[str] = None) -> dict:
    """Save the target just applied, with the output's universe offset, and say whether a restart will keep it."""
    memory = _target_memory(request)
    offset = output_offset(getattr(request.app.state, 'dmx_controller', None))
    ok, error = memory.remember(ip, mode, node_name, offset)
    return {"remembered": ok, "remember_error": error}


def _target_info(request: Request) -> dict:
    controller = getattr(request.app.state, 'dmx_controller', None)
    return _target_memory(request).describe(controller)


@router.post("/artnet/use-node")
async def use_artnet_node(body: UseNodeRequest, request: Request):
    """Send Art-Net to one discovered node, through the existing unicast path.

    Keeps the configured universes, the rig's Net/Sub-Net and the output's
    universe offset (the universe check says if the new node needs another).
    The choice is saved and survives a restart; ``remembered`` says whether
    the save worked.
    """
    controller = getattr(request.app.state, 'dmx_controller', None)
    if controller is None:
        raise HTTPException(status_code=500, detail="DMX controller not initialized")

    ip = _unicast_ipv4(body.ip)
    config = await _apply_unicast_target(controller, ip, list(controller.config.universes or [0]))
    remembered = _remember(request, ip, "unicast", body.name)
    transmit = controller.get_transmit_status()
    return {
        "status": "configured",
        "mode": "unicast",
        "target": transmit["target_ip"],
        "port": transmit["port"],
        "connected": transmit["connected"],
        "output_held": bool(getattr(request.app.state, 'dmx_output_held', False)),
        "config": config.model_dump(),
        **remembered,
        "target_info": _target_info(request),
    }


@router.get("/artnet/target")
async def get_artnet_target(request: Request):
    """Where Art-Net goes now and where that came from.

    ``source`` is ``saved`` (the remembered target), ``env`` (ARTNET_IP set by
    the operator), ``default`` (built-in broadcast) or ``session`` (changed
    this run through a path that does not save, such as PUT /config, or a save
    that failed). ``warnings`` carries a saved file that was ignored.
    """
    return _target_info(request)


@router.delete("/artnet/saved-target")
async def forget_saved_artnet_target(request: Request):
    """Forget the saved target and send output back to ARTNET_IP or the default.

    Removes the file even when it was unreadable. Keeps the rig's Net/Sub-Net
    and universes. The universe offset went with the saved node, so it goes
    back to 0. Safe to call when nothing is saved.
    """
    memory = _target_memory(request)
    try:
        existed = memory.forget()
    except OSError as e:
        # Locked or read-only: nothing changes, output stays where it is.
        raise HTTPException(
            status_code=500,
            detail=f"Could not delete the saved Art-Net target: {e}. Output is unchanged.",
        )
    controller = getattr(request.app.state, 'dmx_controller', None)
    if controller is not None:
        ip, _source = memory.fallback()
        await controller.update_config(ArtNetConfig(
            ip_address=ip,
            port=controller.config.port,
            broadcast=False,
            net=controller.config.net,
            subnet=controller.config.subnet,
            universes=list(controller.config.universes or [0]),
            universe_offset=0,
        ))
    info = _target_info(request)
    return {
        "status": "forgotten" if existed else "nothing_saved",
        "output_held": bool(getattr(request.app.state, 'dmx_output_held', False)),
        **info,
    }


@router.get("/config", response_model=ArtNetConfig)
async def get_dmx_config(request: Request):
    """Get current DMX/ArtNet configuration."""
    if not hasattr(request.app.state, 'dmx_controller'):
        raise HTTPException(status_code=500, detail="DMX controller not initialized")

    return request.app.state.dmx_controller.get_config()


@router.put("/config", response_model=ArtNetConfig)
async def update_dmx_config(
    config: ArtNetConfig,
    request: Request,
):
    """Update DMX/ArtNet configuration."""
    if not hasattr(request.app.state, 'dmx_controller'):
        raise HTTPException(status_code=500, detail="DMX controller not initialized")

    await request.app.state.dmx_controller.update_config(config)
    return config


@router.get("/status")
async def get_dmx_status(request: Request):
    """Get current DMX controller status."""
    controller = getattr(request.app.state, 'dmx_controller', None)
    if controller is None:
        return {"status": "not_initialized"}

    return {
        "status": "connected" if controller.is_connected else "disconnected",
        "universes": controller.active_universes,
        "fps": controller.current_fps,
        "packets_sent": controller.packets_sent,
        **controller.get_transmit_status(),
        "target_source": _target_memory(request).source_of(controller.target_ip),
    }


@router.get("/transmit-status")
async def get_transmit_status(request: Request):
    """Get real ArtNet output health (is anything actually leaving the socket)."""
    # main.py parks None on app.state when DMX init fails, so hasattr is not enough.
    controller = getattr(request.app.state, 'dmx_controller', None)
    if controller is None:
        return {
            "connected": False,
            "transmitting": False,
            "target_ip": None,
            "port": None,
            "broadcast": False,
            "frames_sent": 0,
            "send_error_count": 0,
            "last_send_error": "DMX controller not initialized",
            "last_send_time": None,
        }

    return controller.get_transmit_status()


@router.post("/connect")
async def connect_dmx(request: Request):
    """Connect to DMX interface."""
    if not hasattr(request.app.state, 'dmx_controller'):
        raise HTTPException(status_code=500, detail="DMX controller not initialized")

    await request.app.state.dmx_controller.connect()
    return {"status": "connected"}


@router.post("/disconnect")
async def disconnect_dmx(request: Request):
    """Disconnect from DMX interface."""
    if not hasattr(request.app.state, 'dmx_controller'):
        raise HTTPException(status_code=500, detail="DMX controller not initialized")

    await request.app.state.dmx_controller.disconnect()
    return {"status": "disconnected"}


@router.get("/output-frames")
async def get_output_frames(request: Request):
    """The frames the show engine outputs right now, for the 3D preview.

    One 512-value frame per universe the rig occupies, rendered with the
    grand master and any latched blackout, as the engine hands them to the
    DMX output. `on_wire` says whether they are reaching the DMX controller:
    false for a demo rig held off the wire and while the identify walkthrough
    has the output.

    Read-only. It renders from the engine's fixture state and never touches
    the DMX controller, so asking cannot create a universe or send a packet.
    The same frames go out on the /ws/audio socket as `lighting.dmx_frames`.
    """
    from app.api.endpoints.websocket import (
        collect_output_frames, engine_output_on_wire, output_status, serialize_dmx_frames,
    )

    engine = getattr(request.app.state, "effects_engine", None)
    if engine is None:
        return {"frames": {}, "master": None, "blackout": False, "on_wire": False}

    status = output_status(engine)
    status["on_wire"] = engine_output_on_wire(request.app.state, engine)
    return {"frames": serialize_dmx_frames(collect_output_frames(engine)), **status}


@router.get("/universe/{universe}", response_model=DMXUniverse)
async def get_universe(
    universe: int,
    request: Request,
):
    """Get current state of a DMX universe."""
    if not hasattr(request.app.state, 'dmx_controller'):
        raise HTTPException(status_code=500, detail="DMX controller not initialized")

    if universe < 0 or universe > 32767:
        raise HTTPException(status_code=400, detail="Universe must be 0-32767")

    return request.app.state.dmx_controller.get_universe(universe)


@router.post("/universe/{universe}")
async def set_universe(
    universe: int,
    frame: DMXFrame,
    request: Request,
):
    """Set DMX values for a universe."""
    if not hasattr(request.app.state, 'dmx_controller'):
        raise HTTPException(status_code=500, detail="DMX controller not initialized")

    if universe < 0 or universe > 32767:
        raise HTTPException(status_code=400, detail="Universe must be 0-32767")

    await request.app.state.dmx_controller.set_frame(universe, frame)
    return {"status": "sent", "universe": universe}


@router.post("/channel")
async def set_channel(
    universe: int,
    channel: int,
    value: int,
    request: Request,
):
    """Set a single DMX channel value."""
    if not hasattr(request.app.state, 'dmx_controller'):
        raise HTTPException(status_code=500, detail="DMX controller not initialized")

    if universe < 0 or universe > 32767:
        raise HTTPException(status_code=400, detail="Universe must be 0-32767")
    if channel < 1 or channel > 512:
        raise HTTPException(status_code=400, detail="Channel must be 1-512")
    if value < 0 or value > 255:
        raise HTTPException(status_code=400, detail="Value must be 0-255")

    await request.app.state.dmx_controller.set_channel(universe, channel, value)
    return {"status": "set", "universe": universe, "channel": channel, "value": value}


async def _fade_engine_to_blackout(engine, fade_time: float) -> None:
    """Ramp the engine's grand master to zero, latch the blackout, put the master back.

    The master is restored once the latch holds, so a later restore() returns the
    room to the level the operator had set rather than to zero.
    """
    start = engine.grand_master
    steps = int(fade_time * 30) if fade_time > 0 else 0
    try:
        for step in range(1, steps + 1):
            if engine.blackout_active:
                break
            engine.set_grand_master(start * (1 - step / steps))
            await asyncio.sleep(fade_time / steps)
    finally:
        engine.blackout()
        engine.set_grand_master(start)


@router.post("/blackout")
async def blackout(
    command: DMXBlackoutCommand,
    request: Request,
):
    """Execute a blackout on specified universes."""
    if not hasattr(request.app.state, 'dmx_controller'):
        raise HTTPException(status_code=500, detail="DMX controller not initialized")

    # The effects engine rewrites every universe each frame, so a blackout made
    # only here would last one frame. A full blackout latches the engine too, and
    # the engine fades with the controller rather than holding full for the whole
    # fade and then snapping to black.
    engine = getattr(request.app.state, "effects_engine", None)
    controller_blackout = request.app.state.dmx_controller.blackout(
        universes=command.universes,
        fade_time=command.fade_time
    )
    if not command.universes and engine is not None:
        await asyncio.gather(
            controller_blackout,
            _fade_engine_to_blackout(engine, command.fade_time),
        )
    else:
        await controller_blackout
    if not command.universes:
        # Latched at the output stage, in front of the wire, so it holds against
        # every writer and not only the show: a raw channel write, a test
        # pattern and the identify walkthrough all stay dark until restore.
        stage = getattr(request.app.state.dmx_controller, "output_stage", None)
        if stage is not None:
            stage.blackout()
    return {"status": "blackout", "universes": command.universes or "all"}


@router.post("/restore")
async def restore_from_blackout(
    fade_time: float = 0.0,
    request: Request = None,
):
    """Restore from blackout to previous state."""
    if not hasattr(request.app.state, 'dmx_controller'):
        raise HTTPException(status_code=500, detail="DMX controller not initialized")

    await request.app.state.dmx_controller.restore(fade_time=fade_time)
    stage = getattr(request.app.state.dmx_controller, "output_stage", None)
    if stage is not None:
        stage.restore()
    engine = getattr(request.app.state, "effects_engine", None)
    if engine is not None:
        engine.restore()
    return {"status": "restored"}


@router.get("/scene", response_model=DMXSceneState)
async def get_current_scene(request: Request):
    """Get the current scene state (all fixtures)."""
    if not hasattr(request.app.state, 'dmx_controller'):
        raise HTTPException(status_code=500, detail="DMX controller not initialized")

    state = request.app.state.dmx_controller.get_scene_state()
    engine = getattr(request.app.state, "effects_engine", None)
    if engine is not None:
        state.master_intensity = engine.output_master
    return state


@router.post("/cue")
async def execute_cue(
    command: DMXCueCommand,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Execute a specific cue."""
    if not hasattr(request.app.state, 'dmx_controller'):
        raise HTTPException(status_code=500, detail="DMX controller not initialized")

    # Load cue from database
    from app.models.show import ShowCue
    from sqlalchemy import select

    query = select(ShowCue).where(ShowCue.id == command.cue_id)
    result = await db.execute(query)
    cue = result.scalar_one_or_none()

    if not cue:
        raise HTTPException(status_code=404, detail="Cue not found")

    await request.app.state.dmx_controller.execute_cue(
        cue=cue,
        fade_time=command.fade_time,
        delay=command.delay,
    )

    return {"status": "executing", "cue_id": command.cue_id}


@router.post("/fixture/{rig_fixture_id}")
async def set_fixture_state(
    rig_fixture_id: int,
    state: DMXFixtureState,
    request: Request,
):
    """Set the state of a specific fixture."""
    if not hasattr(request.app.state, 'dmx_controller'):
        raise HTTPException(status_code=500, detail="DMX controller not initialized")

    await request.app.state.dmx_controller.set_fixture_state(rig_fixture_id, state)
    return {"status": "set", "rig_fixture_id": rig_fixture_id}


@router.post("/test/pattern")
async def run_test_pattern(
    universe: int = Query(0, ge=0, le=32767),
    pattern: str = "chase",
    request: Request = None,
):
    """Run a test pattern on a universe. BUG-035 fix: POST for state-changing operation."""
    if not hasattr(request.app.state, 'dmx_controller'):
        raise HTTPException(status_code=500, detail="DMX controller not initialized")

    valid_patterns = ["chase", "rainbow", "strobe", "fade", "all_on", "all_off"]
    if pattern not in valid_patterns:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid pattern. Must be one of: {', '.join(valid_patterns)}"
        )

    await request.app.state.dmx_controller.run_test_pattern(universe, pattern)
    return {"status": "running", "pattern": pattern, "universe": universe}


@router.post("/test/stop")
async def stop_test_pattern(request: Request):
    """Stop any running test pattern."""
    if not hasattr(request.app.state, 'dmx_controller'):
        raise HTTPException(status_code=500, detail="DMX controller not initialized")

    await request.app.state.dmx_controller.stop_test_pattern()
    return {"status": "stopped"}


# DMX Control 3 / Previs Configuration
@router.get("/previs/setup-guide")
async def get_previs_setup_guide():
    """Get setup guide for DMX Control 3 and other previs software.

    Returns configuration instructions for connecting to popular
    DMX visualization software.
    """
    return {
        "title": "DMX Previs Setup Guide",
        "software": {
            "dmx_control_3": {
                "name": "DMX Control 3",
                "description": "Free open-source DMX control and visualization",
                "download_url": "https://www.dmxcontrol.org/",
                "setup_steps": [
                    "1. Install DMX Control 3 from dmxcontrol.org",
                    "2. Open DMX Control 3 and go to Setup > Inputs/Outputs",
                    "3. Add a new 'Art-Net Input' device",
                    "4. Configure Art-Net Input:",
                    "   - Bind Address: 0.0.0.0 (or your network IP)",
                    "   - Port: 6454 (default Art-Net port)",
                    "   - Universe: 0 (or match your backend config)",
                    "5. Enable 'Broadcast Mode' in this backend's DMX config",
                    "6. Click 'Enable' in DMX Control 3 to start receiving",
                ],
                "tips": [
                    "Both applications must be on the same network",
                    "If using multiple universes, add multiple Art-Net inputs",
                    "Use broadcast mode (255.255.255.255) for easiest setup",
                    "Disable firewall or allow UDP port 6454"
                ]
            },
            "capture": {
                "name": "Capture (by Capture Sweden)",
                "description": "Professional lighting design and previs software",
                "setup_steps": [
                    "1. Open Capture and create/load your project",
                    "2. Go to File > Edit Universes",
                    "3. Add Art-Net input for each universe",
                    "4. Set Net/Subnet/Universe to match backend config",
                    "5. Enable Art-Net reception"
                ]
            },
            "vectorworks": {
                "name": "Vectorworks Vision",
                "description": "Professional 3D visualization",
                "setup_steps": [
                    "1. Open Vision with your Vectorworks file",
                    "2. Go to Devices > Art-Net",
                    "3. Configure Art-Net input settings",
                    "4. Map universes to fixtures in Vision"
                ]
            },
            "ma3d": {
                "name": "MA 3D",
                "description": "grandMA2/grandMA3 visualizer",
                "setup_steps": [
                    "1. Launch MA 3D",
                    "2. Configure Art-Net input in Network settings",
                    "3. Patch fixtures to match backend universe/address"
                ]
            }
        },
        "quick_test": {
            "description": "Quick test to verify connection",
            "steps": [
                "1. Use /api/dmx/test/pattern endpoint with pattern='rainbow'",
                "2. You should see changing values in your previs software",
                "3. Use /api/dmx/test/stop to stop the test"
            ]
        },
        "troubleshooting": [
            "Ensure both apps are on the same network subnet",
            "Check firewall allows UDP traffic on port 6454",
            "Verify universe numbers match in both applications",
            "Try using broadcast mode if unicast doesn't work",
            "Check if any other software is using port 6454"
        ]
    }


@router.post("/previs/configure-broadcast")
async def configure_for_broadcast(
    request: Request,
    universes: Optional[List[int]] = None,
):
    """Configure Art-Net for broadcast mode (for previs software).

    This sets up the DMX controller to broadcast Art-Net packets
    on 255.255.255.255, which DMX Control 3 and other previs
    software can easily receive.
    """
    if not hasattr(request.app.state, 'dmx_controller'):
        raise HTTPException(status_code=500, detail="DMX controller not initialized")

    # Create broadcast configuration
    config = ArtNetConfig(
        ip_address="255.255.255.255",  # Broadcast address
        port=6454,
        broadcast=True,
        # Keep the rig's Net/Sub-Net: zeroing them moved every universe.
        net=request.app.state.dmx_controller.config.net,
        subnet=request.app.state.dmx_controller.config.subnet,
        universes=universes or [0],
    )

    await request.app.state.dmx_controller.update_config(config)
    # Saved too: otherwise a restart would bring back the node chosen before.
    remembered = _remember(request, artnet_target.BROADCAST_ADDRESS, "broadcast")

    return {
        "status": "configured",
        "mode": "broadcast",
        "message": "Art-Net is now broadcasting. Your previs software should receive data.",
        "config": config.model_dump(),
        **remembered,
        "target_info": _target_info(request),
        "next_steps": [
            "Open DMX Control 3 or your previs software",
            "Configure Art-Net Input on port 6454",
            "Use /api/dmx/test/pattern to test the connection"
        ]
    }


async def _apply_unicast_target(controller, target_ip: str, universes: List[int]) -> ArtNetConfig:
    """Point Art-Net output at one IP. The single path every unicast setter uses.

    Keeps the rig's Net/Sub-Net, so the universes the show drives do not move.
    """
    config = ArtNetConfig(
        ip_address=target_ip,
        port=artnet_discovery.ARTNET_PORT,
        broadcast=False,
        net=controller.config.net,
        subnet=controller.config.subnet,
        universes=universes,
    )
    await controller.update_config(config)
    return config


@router.post("/previs/configure-unicast")
async def configure_for_unicast(
    request: Request,
    target_ip: str,
    universes: Optional[List[int]] = None,
):
    """Configure Art-Net for unicast mode (direct to specific IP).

    Use this if you want to send Art-Net data to a specific computer
    running your previs software.
    """
    if not hasattr(request.app.state, 'dmx_controller'):
        raise HTTPException(status_code=500, detail="DMX controller not initialized")

    # Validate IP address format
    try:
        ipaddress.ip_address(target_ip)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid IP address: {target_ip}")

    config = await _apply_unicast_target(
        request.app.state.dmx_controller, target_ip, universes or [0],
    )

    # Remembered when it is a target a restart can safely send to again: one
    # IPv4 node, or an x.x.x.255 that the controller sends as a broadcast.
    # Anything else (IPv6) still applies now but is reported as not saved.
    if artnet_target.unicast_error(target_ip) is None:
        remembered = _remember(request, target_ip, "unicast")
    elif artnet_target.broadcast_error(target_ip) is None:
        remembered = _remember(request, target_ip, "broadcast")
    else:
        remembered = {
            "remembered": False,
            "remember_error": (
                f"{target_ip} is not saved: only an IPv4 node address or an "
                "x.x.x.255 broadcast is remembered"
            ),
        }

    return {
        "status": "configured",
        "mode": "unicast",
        "target": target_ip,
        "message": f"Art-Net is now sending to {target_ip}",
        "config": config.model_dump(),
        **remembered,
        "target_info": _target_info(request),
    }


@router.post("/previs/test-connection")
async def test_previs_connection(
    request: Request,
    duration: float = Query(3.0, gt=0, le=30),
):
    """Send a test pattern to verify previs connection.

    Sends a quick chase pattern for the specified duration,
    which should be visible in your previs software.
    """
    if not hasattr(request.app.state, 'dmx_controller'):
        raise HTTPException(status_code=500, detail="DMX controller not initialized")

    controller = request.app.state.dmx_controller

    # Run a quick test pattern
    async def test_sequence():
        # Flash the first few channels in sequence until the deadline. Counting
        # passes instead made a 3 second test run for 18.
        loop = asyncio.get_running_loop()
        deadline = loop.time() + duration
        try:
            while loop.time() < deadline:
                for i in range(12):
                    await controller.set_channel(0, i + 1, 255)
                    await asyncio.sleep(0.05)
                    await controller.set_channel(0, i + 1, 0)
                    if loop.time() >= deadline:
                        break
        finally:
            for i in range(12):
                controller.get_universe(0).set_channel(i + 1, 0)

    # Held as the controller's test pattern so /test/stop and a blackout end it,
    # and so the task is not garbage-collected mid-run.
    await controller.stop_test_pattern()
    controller.test_pattern_task = asyncio.create_task(test_sequence())

    return {
        "status": "testing",
        "duration": duration,
        "message": f"Running test pattern for {duration} seconds. Check your previs software!"
    }


@router.get("/previs/status")
async def get_previs_status(request: Request):
    """Get current Art-Net configuration and status for previs."""
    controller = getattr(request.app.state, 'dmx_controller', None)
    if controller is None:
        return {
            "status": "not_initialized",
            "ready_for_previs": False
        }

    config = controller.get_config()
    transmit = controller.get_transmit_status()

    return {
        "status": "connected" if controller.is_connected else "disconnected",
        "ready_for_previs": transmit["transmitting"],
        "mode": "broadcast" if transmit["broadcast"] else "unicast",
        "target": transmit["target_ip"],
        "target_info": _target_info(request),
        "port": transmit["port"],
        "universes": config.universes,
        "current_fps": controller.current_fps,
        "packets_sent": controller.packets_sent,
        "transmitting": transmit["transmitting"],
        "send_error_count": transmit["send_error_count"],
        "last_send_error": transmit["last_send_error"],
        "recommendations": [
            "Use broadcast mode for easiest previs setup",
            f"Current target: {'Broadcast (all devices)' if transmit['broadcast'] else transmit['target_ip']}",
        ]
    }
