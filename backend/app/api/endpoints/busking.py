"""
Live Busking API
================

The operator's override panel. Every POST takes an explicit state rather than
a toggle, so a request sent twice (a double tap, a retry) does no harm, and
every POST answers with the whole busking state and broadcasts it on the
audio websocket so other screens follow.

Flash and strobe are held controls. A press must be followed by a release, or
by keepalives at least every two seconds; otherwise it lets go by itself.
"""

import asyncio
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.services.effects.busking import (
    BLACKOUT_FADE_S, group_members, palette_colour, rgb_colour, _group_key,
)
from app.services.effects.busking_settings import save_grand_master

logger = logging.getLogger(__name__)
router = APIRouter()


def _engine(request: Request):
    engine = getattr(request.app.state, "effects_engine", None)
    if engine is None:
        from app.api.endpoints.effects import get_effects_engine

        try:
            engine = get_effects_engine()
        except Exception:
            engine = None
    if engine is None:
        raise HTTPException(status_code=503, detail="The effects engine is not running")
    return engine


async def _publish(engine) -> Dict[str, Any]:
    """The state after a change, sent to every screen on the audio socket."""
    state = engine.busking_status()
    try:
        from app.api.endpoints.websocket import convert_numpy_types, manager

        await manager.broadcast("audio", convert_numpy_types({"type": "busking", "busking": state}))
    except Exception:
        logger.debug("Busking broadcast failed", exc_info=True)
    return state


def _check_group(engine, group: Optional[str]) -> Optional[str]:
    key = _group_key(group)
    if key is not None and not group_members(engine.fixtures, key):
        raise HTTPException(status_code=404, detail=f"No fixtures in group {group!r}")
    return key


class GrandMasterBody(BaseModel):
    level: float = Field(..., ge=0.0, le=100.0, description="Grand master in percent")


class ActiveBody(BaseModel):
    active: bool


class ColourBody(BaseModel):
    name: Optional[str] = Field(None, description="A palette swatch name")
    rgb: Optional[List[float]] = Field(None, description="Red, green, blue, 0-255")
    group: Optional[str] = Field(None, description="Group id; omitted or 'all' for the whole rig")


class HoldBody(BaseModel):
    group: Optional[str] = None


@router.get("")
async def get_busking(request: Request):
    """Every override's state, the grand master, the palette and the groups."""
    return _engine(request).busking_status()


@router.post("/grandmaster")
async def set_grandmaster(body: GrandMasterBody, request: Request):
    """Set the grand master, 0-100 percent. Scales intensity only. Saved across restarts."""
    engine = _engine(request)
    engine.set_grand_master(body.level / 100.0)
    save_grand_master(engine.grand_master)
    return await _publish(engine)


async def _latch_when_faded(engine) -> None:
    """Make sure the latch lands even if the engine loop is not ticking."""
    await asyncio.sleep(BLACKOUT_FADE_S + 0.02)
    try:
        engine.busked_states()
    except Exception:
        logger.exception("Could not finish the busking blackout")


@router.post("/blackout")
async def set_blackout(body: ActiveBody, request: Request):
    """Blackout on (fades out over 0.2 s, then latched) or off (fades back in over 0.2 s)."""
    engine = _engine(request)
    engine.busking_blackout(body.active)
    if body.active:
        asyncio.ensure_future(_latch_when_faded(engine))
    return await _publish(engine)


@router.post("/freeze")
async def set_freeze(body: ActiveBody, request: Request):
    """Hold the current frame (the engine keeps running), or release over 0.5 s."""
    engine = _engine(request)
    engine.busking_freeze(body.active)
    return await _publish(engine)


@router.post("/colour")
async def set_colour(body: ColourBody, request: Request):
    """Override colour on colour-mixing fixtures with a palette swatch or an RGB value."""
    engine = _engine(request)
    if body.name:
        levels = palette_colour(body.name)
        if levels is None:
            raise HTTPException(status_code=404, detail=f"No palette colour {body.name!r}")
        name = body.name.strip().lower()
    elif body.rgb is not None:
        try:
            levels = rgb_colour(body.rgb)
        except (TypeError, ValueError) as e:
            raise HTTPException(status_code=422, detail=str(e))
        name = None
    else:
        raise HTTPException(status_code=422, detail="Give a palette name or an rgb value")
    group = _check_group(engine, body.group)
    engine.busking.set_colour(levels, group=group, name=name)
    return await _publish(engine)


@router.post("/colour/clear")
async def clear_colour(request: Request):
    """Hand colour back to the show, crossfading over 0.3 s."""
    engine = _engine(request)
    engine.busking.set_colour(None)
    return await _publish(engine)


def _hold_routes(kind: str) -> None:
    async def press(request: Request, body: Optional[HoldBody] = None):
        engine = _engine(request)
        group = _check_group(engine, body.group if body else None)
        engine.busking.press(kind, group)
        return await _publish(engine)

    async def keepalive(request: Request):
        engine = _engine(request)
        held = engine.busking.keepalive(kind)
        state = engine.busking_status()
        if not held:
            # It let go (timed out, or released elsewhere). Say so, so the
            # panel stops showing it as held.
            state = await _publish(engine)
        return state

    async def release(request: Request):
        engine = _engine(request)
        engine.busking.release(kind)
        return await _publish(engine)

    press.__doc__ = f"Start holding {kind}. Auto-releases after 2 s without a keepalive or release."
    keepalive.__doc__ = f"Still holding {kind}. Send at least every 2 s."
    release.__doc__ = f"Let go of {kind}."
    router.add_api_route(f"/{kind}/press", press, methods=["POST"], name=f"busking_{kind}_press")
    router.add_api_route(f"/{kind}/keepalive", keepalive, methods=["POST"], name=f"busking_{kind}_keepalive")
    router.add_api_route(f"/{kind}/release", release, methods=["POST"], name=f"busking_{kind}_release")


_hold_routes("flash")
_hold_routes("strobe")


@router.post("/reset")
@router.post("/reset-all")
async def reset_all(request: Request):
    """Freeze, colour, flash and strobe off. Never turns light on: blackout and the grand master stay."""
    engine = _engine(request)
    engine.busking.reset_overrides()
    return await _publish(engine)


# ---------------------------------------------------------------------------
# MIDI controller mapping (receive only)
# ---------------------------------------------------------------------------

def get_midi_busking(state):
    """The MIDI busking service on the app state, made on first use.

    Engine calls from the MIDI thread are run on this event loop. Works with
    no mido and no device: it then reports that, and listens to nothing.
    """
    service = getattr(state, "midi_busking", None)
    if service is None:
        from app.services.effects.midi_busking import MidiBusking, loop_dispatch

        service = MidiBusking(
            engine=lambda: getattr(state, "effects_engine", None),
            shared=lambda: getattr(state, "midi_clock_input", None),
            dispatch=loop_dispatch(asyncio.get_running_loop()),
        )
        state.midi_busking = service
    return service


def _midi(request: Request):
    return get_midi_busking(request.app.state)


class MidiSettingsBody(BaseModel):
    port: Optional[str] = Field(None, description="MIDI input name; empty or null for none")
    enabled: Optional[bool] = None
    mappings: Optional[List[Dict[str, Any]]] = Field(
        None, description="Replace every mapping (channel 1-16, type note or cc, number, action, params)")


class MidiLearnBody(BaseModel):
    action: str
    params: Optional[Dict[str, Any]] = None


class MidiControlBody(BaseModel):
    channel: int = Field(..., ge=1, le=16)
    type: str
    number: int = Field(..., ge=0, le=127)


@router.get("/midi")
async def get_midi(request: Request):
    """MIDI inputs, the chosen one, the enabled switch, mappings, learn state and activity."""
    return _midi(request).status()


@router.post("/midi")
async def set_midi(body: MidiSettingsBody, request: Request):
    """Choose the input, switch MIDI busking on or off, or replace the mappings. Saved."""
    from app.services.effects.midi_busking import parse_mapping

    service = _midi(request)
    sent = body.model_fields_set
    mappings = None
    if body.mappings is not None:
        try:
            mappings = [parse_mapping(item) for item in body.mappings]
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
    service.configure(
        port=body.port if "port" in sent else ...,
        enabled=body.enabled,
        mappings=mappings,
    )
    return service.status()


@router.get("/midi/learn")
async def get_midi_learn(request: Request):
    """Whether a learn is waiting, for which action, and the last control learned."""
    service = _midi(request)
    return service.mapper.learn_status(service.now())


@router.post("/midi/learn")
async def start_midi_learn(body: MidiLearnBody, request: Request):
    """Bind the next note or CC the controller sends to this action.

    The grand master waits for a fader or knob (a CC). Flash, strobe and
    colour take a ``group``; colour needs a palette ``name``.
    """
    service = _midi(request)
    params = dict(body.params or {})
    engine = getattr(request.app.state, "effects_engine", None)
    if engine is not None and params.get("group") is not None:
        params["group"] = _check_group(engine, params.get("group"))
    try:
        service.mapper.start_learn(body.action, params, service.now())
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return service.status()


@router.post("/midi/learn/cancel")
async def cancel_midi_learn(request: Request):
    service = _midi(request)
    service.mapper.cancel_learn()
    return service.status()


@router.post("/midi/mappings/delete")
async def delete_midi_mapping(body: MidiControlBody, request: Request):
    """Remove one control's mapping. Anything it was holding lets go."""
    service = _midi(request)
    kind = body.type.strip().lower()
    if not service.delete(body.channel, kind, body.number):
        raise HTTPException(status_code=404, detail="No mapping on that control")
    return service.status()
