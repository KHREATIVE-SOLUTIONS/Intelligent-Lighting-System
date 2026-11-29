"""
Audio Analysis API Endpoints
============================

Endpoints for audio analysis operations.
"""

import ipaddress
import time
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.database import get_db
from app.models.audio import AudioAnalysis, AudioFingerprint
from app.schemas.audio import (
    AudioStreamConfig, AudioAnalysisResponse, AudioAnalysisHistoryResponse,
    AudioFingerprintResponse, BeatResponse, MoodResponse, FrequencyResponse,
)
from app.services.lighting.section_manager import SongSection
from app.services.lighting.pro_effects import ACCENT_OFF_POLICIES
from app.services.audio import beat_source, capture_settings, tap_tempo
from app.services.audio.system_audio_capture import capture_refusal

router = APIRouter()


def _analyzer(request: Request):
    """The running analyzer, or None.

    Startup stores None when the analyzer fails to start, so hasattr() was
    always true and every endpoint here answered 500 instead of 503.
    """
    return getattr(request.app.state, "audio_analyzer", None)


@router.get("/config", response_model=AudioStreamConfig)
async def get_audio_config():
    """Get current audio stream configuration."""
    return AudioStreamConfig()


@router.post("/config", response_model=AudioStreamConfig)
async def update_audio_config(
    config: AudioStreamConfig,
    request: Request,
):
    """Update audio stream configuration."""
    if _analyzer(request) is not None:
        await request.app.state.audio_analyzer.update_config(config)
    return config


@router.get("/status")
async def get_audio_status(request: Request):
    """Get current audio analysis status."""
    if _analyzer(request) is None:
        return {"status": "not_initialized"}

    analyzer = request.app.state.audio_analyzer
    return {
        "status": "running" if analyzer.is_running else "stopped",
        "sample_rate": analyzer.sample_rate,
        "buffer_size": analyzer.buffer_size,
        "latency_ms": analyzer.latency_ms,
    }


@router.post("/start")
async def start_audio_analysis(request: Request):
    """Start real-time audio analysis."""
    if _analyzer(request) is None:
        raise HTTPException(status_code=503, detail="Audio analyzer not initialized")

    await request.app.state.audio_analyzer.start()
    return {"status": "started"}


@router.post("/stop")
async def stop_audio_analysis(request: Request):
    """Stop real-time audio analysis."""
    if _analyzer(request) is None:
        raise HTTPException(status_code=503, detail="Audio analyzer not initialized")

    await request.app.state.audio_analyzer.stop()
    return {"status": "stopped"}


@router.get("/current", response_model=AudioAnalysisResponse)
async def get_current_analysis(request: Request):
    """Get the most recent audio analysis result."""
    if _analyzer(request) is None:
        raise HTTPException(status_code=503, detail="Audio analyzer not initialized")

    analysis = request.app.state.audio_analyzer.get_current_analysis()
    if not analysis:
        raise HTTPException(status_code=404, detail="No analysis available")

    return analysis


@router.get("/beat", response_model=BeatResponse)
async def get_current_beat(request: Request):
    """Get the current beat detection result."""
    if _analyzer(request) is None:
        raise HTTPException(status_code=503, detail="Audio analyzer not initialized")

    return request.app.state.audio_analyzer.get_beat_info()


@router.get("/mood", response_model=MoodResponse)
async def get_current_mood(request: Request):
    """Get the current mood classification result."""
    if _analyzer(request) is None:
        raise HTTPException(status_code=503, detail="Audio analyzer not initialized")

    return request.app.state.audio_analyzer.get_mood_info()


@router.get("/frequency", response_model=FrequencyResponse)
async def get_current_frequency(request: Request):
    """Get the current frequency analysis result."""
    if _analyzer(request) is None:
        raise HTTPException(status_code=503, detail="Audio analyzer not initialized")

    return request.app.state.audio_analyzer.get_frequency_info()


# History endpoints
@router.get("/history", response_model=List[AudioAnalysisHistoryResponse])
async def get_analysis_history(
    limit: int = Query(100, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
):
    """Get recent audio analysis history."""
    query = select(AudioAnalysis).order_by(
        AudioAnalysis.timestamp.desc()
    ).limit(limit)
    result = await db.execute(query)
    return result.scalars().all()


@router.delete("/history", status_code=204)
async def clear_analysis_history(
    db: AsyncSession = Depends(get_db),
):
    """Clear audio analysis history."""
    query = select(AudioAnalysis)
    result = await db.execute(query)
    for analysis in result.scalars():
        await db.delete(analysis)
    await db.commit()


# Fingerprint endpoints
@router.get("/fingerprints", response_model=List[AudioFingerprintResponse])
async def list_fingerprints(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    search: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """List stored audio fingerprints."""
    query = select(AudioFingerprint)

    if search:
        # Escape SQL wildcard characters to prevent injection (BUG-005 fix)
        safe_search = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.where(
            (AudioFingerprint.track_name.ilike(f"%{safe_search}%")) |
            (AudioFingerprint.artist.ilike(f"%{safe_search}%"))
        )

    query = query.offset((page - 1) * size).limit(size).order_by(
        AudioFingerprint.track_name
    )
    result = await db.execute(query)
    return result.scalars().all()


@router.get("/fingerprints/{fingerprint_id}", response_model=AudioFingerprintResponse)
async def get_fingerprint(
    fingerprint_id: int,
    db: AsyncSession = Depends(get_db),
):
    """Get a specific audio fingerprint."""
    query = select(AudioFingerprint).where(AudioFingerprint.id == fingerprint_id)
    result = await db.execute(query)
    fingerprint = result.scalar_one_or_none()

    if not fingerprint:
        raise HTTPException(status_code=404, detail="Fingerprint not found")

    return fingerprint


@router.post("/fingerprints/match")
async def match_fingerprint(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Attempt to match current audio against stored fingerprints."""
    if _analyzer(request) is None:
        raise HTTPException(status_code=503, detail="Audio analyzer not initialized")

    # Get current audio fingerprint
    current_fingerprint = request.app.state.audio_analyzer.get_current_fingerprint()
    if not current_fingerprint:
        raise HTTPException(status_code=400, detail="No audio fingerprint available")

    # Search for matches
    # This is a simplified version - real implementation would use
    # locality-sensitive hashing or similar techniques
    query = select(AudioFingerprint)
    result = await db.execute(query)
    fingerprints = result.scalars().all()

    best_match = None
    best_confidence = 0.0

    for fp in fingerprints:
        # Calculate similarity (placeholder)
        confidence = 0.0  # TODO: Implement actual fingerprint matching
        if confidence > best_confidence and confidence > 0.7:
            best_match = fp
            best_confidence = confidence

    if best_match:
        return {
            "matched": True,
            "fingerprint": AudioFingerprintResponse.model_validate(best_match),
            "confidence": best_confidence,
        }

    return {
        "matched": False,
        "fingerprint": None,
        "confidence": 0.0,
    }


@router.delete("/fingerprints/{fingerprint_id}", status_code=204)
async def delete_fingerprint(
    fingerprint_id: int,
    db: AsyncSession = Depends(get_db),
):
    """Delete an audio fingerprint."""
    query = select(AudioFingerprint).where(AudioFingerprint.id == fingerprint_id)
    result = await db.execute(query)
    fingerprint = result.scalar_one_or_none()

    if not fingerprint:
        raise HTTPException(status_code=404, detail="Fingerprint not found")

    await db.delete(fingerprint)
    await db.commit()


# Reactive Lighting Mode
@router.post("/reactive/enable")
async def enable_reactive_mode(
    request: Request,
    rig_id: Optional[int] = Query(None, description="Rig ID for fixture mapping"),
):
    """Enable reactive lighting mode.

    When enabled, audio analysis will automatically control DMX output:
    - Beat detection triggers intensity flashes
    - Bass energy controls movement (pan/tilt)
    - Mood/valence affects color temperature
    - Overall energy affects master dimmer

    Use WebSocket /ws/audio to stream audio data for analysis.
    """
    if _analyzer(request) is None:
        raise HTTPException(status_code=503, detail="Audio analyzer not initialized")

    # Store reactive state
    request.app.state.reactive_mode = True
    request.app.state.reactive_rig_id = rig_id

    return {
        "status": "enabled",
        "rig_id": rig_id,
        "message": "Reactive lighting mode enabled. Stream audio via WebSocket to /ws/audio",
        "instructions": [
            "1. Run: python scripts/audio_capture.py",
            "2. Select your audio input device",
            "3. Play music and watch the lights react!",
            "4. POST /api/audio/reactive/disable to stop"
        ]
    }


# === System Audio Capture Endpoints ===

@router.get("/capture/devices")
async def list_capture_devices(request: Request):
    """List all available audio devices for system audio capture."""
    if not hasattr(request.app.state, 'audio_capture') or request.app.state.audio_capture is None:
        return {"devices": [], "error": "Audio capture not initialized (sounddevice may not be installed)"}

    import asyncio
    from app.services.audio.system_audio_capture import SystemAudioCapture
    # Run in executor because soundcard lazy import initializes COM (can block)
    devices = await asyncio.get_event_loop().run_in_executor(
        None, SystemAudioCapture.list_devices
    )
    return {"devices": devices}


@router.get("/capture/status")
async def get_capture_status(request: Request):
    """Get current system audio capture status."""
    # The device the operator last picked, kept on the box rather than in one
    # browser, so every screen opens the chooser on the same input.
    remembered = capture_settings.load()
    memory = {
        "remembered_device": remembered["device_name"],
        "remembered_hostapi": remembered.get("hostapi"),
    }
    if not hasattr(request.app.state, 'audio_capture') or request.app.state.audio_capture is None:
        return {"running": False, "available": False, "device_name": None, **memory}

    status = request.app.state.audio_capture.get_status()
    status["available"] = True
    status.update(memory)
    engine = getattr(request.app.state, "effects_engine", None)
    if engine is not None:
        status["effects_engine_id"] = id(engine)
        status["effects_engine_time"] = engine.time
        status["effects_engine_running"] = engine.running
        status["effects_engine_auto_mode"] = engine.config.auto_mode
    return status


def arm_show_for_live_audio(effects_engine) -> None:
    """Put the engine in AI busker mode with its reactive layers on.

    Shared by the dashboard's start button and the boot-time restart, so a
    rebooted install comes back in the same mode the operator left it in.
    """
    if effects_engine is None:
        return
    effects_engine.config.auto_mode = True
    effects_engine.config.movement_enabled = True
    effects_engine.config.dimmer_enabled = True
    # Accents follow the accessibility posture the venue is running, so
    # starting capture never re-arms a rig the operator switched to
    # "no_strobe" and never silences one they left on.
    policy = str(getattr(effects_engine.config, "accessibility_mode", "") or "").strip().lower()
    effects_engine.set_strobe_layer_enabled(policy not in ACCENT_OFF_POLICIES)
    effects_engine.enable_pro_lighting(True)
    try:
        effects_engine.set_section(SongSection.VERSE, immediate=True)
    except Exception:
        pass


@router.post("/capture/start")
async def start_capture(
    request: Request,
    device_index: int = Query(..., description="Explicit audio capture device index"),
):
    """Start audio capture from the chosen device.

    Either this computer's own output (WASAPI loopback on Windows, a virtual
    device like BlackHole on macOS, a PulseAudio/ALSA monitor on Linux) or a
    real input: a line-in, a USB interface or a mixer's USB return. Inputs are
    opened in shared mode, so other programs keep the device.

    Args:
        device_index: Specific device index to use.
    """
    if not hasattr(request.app.state, 'audio_capture') or request.app.state.audio_capture is None:
        raise HTTPException(500, "Audio capture not available")

    capture = request.app.state.audio_capture
    if capture.is_running:
        return {"status": "already_running", "device": capture.device_name}

    try:
        devices = capture.list_devices()
        selected = next((d for d in devices if d.get("index") == device_index), None)
        if not selected:
            raise HTTPException(404, f"Audio device index {device_index} not found")
        # Loopback or any real input, on every platform. Windows used to take
        # loopback only, so a DJ feed into a USB interface could not be picked.
        refusal = capture_refusal(selected)
        if refusal:
            raise HTTPException(400, refusal)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(500, "Failed to validate selected audio device")

    import asyncio
    loop = asyncio.get_event_loop()

    # Run in executor to avoid blocking the event loop (soundcard COM init is slow)
    success = await loop.run_in_executor(
        None, lambda: capture.start(device_index=device_index, loop=loop)
    )
    if not success:
        raise HTTPException(500, "Failed to start audio capture. Check device availability.")

    # Remember the device by name, so a reboot or power cut brings capture
    # back on the same input without anyone at the dashboard.
    capture_settings.save(
        selected.get("name") or capture.device_name,
        running=True,
        hostapi=selected.get("hostapi"),
    )

    arm_show_for_live_audio(getattr(request.app.state, 'effects_engine', None))

    return {"status": "started", "device": capture.device_name}


@router.post("/capture/stop")
async def stop_capture(request: Request):
    """Stop system audio capture."""
    if not hasattr(request.app.state, 'audio_capture') or request.app.state.audio_capture is None:
        raise HTTPException(500, "Audio capture not available")

    request.app.state.audio_capture.stop()
    # Stopped on purpose, so it stays stopped after a reboot too.
    capture_settings.set_running(False)
    # Stopped on purpose, so the engine must not read it as a lost cable.
    engine = getattr(request.app.state, 'effects_engine', None)
    if engine is not None:
        engine.audio_input_stopped()
    return {"status": "stopped"}


# === Beat Source (audio / Pro DJ Link, receive only) ===


class BeatSourceRequest(BaseModel):
    beat_source: str = Field(..., description="audio, prodjlink, midiclock or auto")
    prodjlink_bind: Optional[str] = Field(
        None, description="Local IPv4 address to listen on; 0.0.0.0 for every interface"
    )
    midi_clock_port: Optional[str] = Field(
        None,
        description="MIDI input port to read clock from; omit to keep the saved one, '' to clear",
    )


def _fill_midi_port(status: dict, port: Optional[str]) -> dict:
    status["midi_clock_port"] = port
    if isinstance(status.get("midi_clock"), dict):
        status["midi_clock"]["port"] = port
    return status


def _beat_status(request: Request) -> dict:
    status = beat_source.beat_source_status(request.app.state)
    if status["prodjlink_bind"] is None:
        status["prodjlink_bind"] = capture_settings.load_beat_source()["prodjlink_bind"]
    if status.get("midi_clock_port") is None:
        _fill_midi_port(status, capture_settings.load_midi_clock_port())
    return status


@router.get("/beat-source")
async def get_beat_source(request: Request):
    """Which source drives the beat, what the booth network is sending,
    what the MIDI clock is doing and the tapped tempo."""
    return _beat_status(request)


@router.post("/beat-source")
async def set_beat_source(body: BeatSourceRequest, request: Request):
    """Choose the beat source. Pro DJ Link and MIDI clock only ever listen;
    nothing is sent to the booth."""
    mode = str(body.beat_source or "").strip().lower()
    if mode not in beat_source.MODES:
        raise HTTPException(
            422, "beat_source must be audio, prodjlink, midiclock, tap or auto"
        )
    bind = (body.prodjlink_bind or "").strip() or capture_settings.load_beat_source()["prodjlink_bind"]
    try:
        ipaddress.IPv4Address(bind)
    except ValueError:
        raise HTTPException(422, "prodjlink_bind must be an IPv4 address such as 0.0.0.0")
    if body.midi_clock_port is not None:
        port = body.midi_clock_port.strip() or None
        if port is not None and len(port) > 200:
            raise HTTPException(422, "midi_clock_port is too long")
    else:
        port = capture_settings.load_midi_clock_port()
    capture_settings.save_beat_source(mode, bind, midi_clock_port=port or "")
    status = await beat_source.apply_beat_source(
        request.app.state, mode, bind, port, tap_bpm=capture_settings.load_tap_bpm()
    )
    status["prodjlink_bind"] = bind
    return _fill_midi_port(status, port)


# === Tap tempo, nudge and resync (see docs/TAP_TEMPO.md) ===


class TapRequest(BaseModel):
    tapped_at_ms: Optional[float] = Field(
        None, description="The browser's performance.now() at the keydown or pointerdown"
    )
    sent_at_ms: Optional[float] = Field(
        None, description="performance.now() as the request was sent"
    )
    client_id: Optional[str] = Field(
        None, max_length=64, description="One id per page, so its clock offset is its own"
    )


class NudgeRequest(BaseModel):
    direction: str = Field("earlier", description="earlier or later")
    ms: float = Field(tap_tempo.NUDGE_S * 1000.0, gt=0, le=100, description="Step in ms")
    reset: bool = Field(False, description="Back to no offset on the engine clock")


class TempoRequest(BaseModel):
    action: str = Field(..., description="half or double")


def _selector(request: Request):
    selector = getattr(request.app.state, "beat_selector", None)
    if selector is None:
        selector = beat_source.BeatSelector(mode=capture_settings.load_beat_source()["beat_source"])
        request.app.state.beat_selector = selector
    return selector


def _tap_source(request: Request, need_tempo: bool = True):
    selector = _selector(request)
    if selector.mode != beat_source.TAP:
        raise HTTPException(409, "Choose Tap as the beat source first")
    if need_tempo and not selector.tap.running:
        raise HTTPException(409, "No tapped tempo yet: tap the beat first")
    return selector.tap


def _engine(request: Request):
    engine = getattr(request.app.state, "effects_engine", None)
    if engine is None or not callable(getattr(engine, "beat_nudge", None)):
        raise HTTPException(409, "The effects engine is not running")
    return engine


def _save_tap(tap) -> None:
    capture_settings.save_tap_bpm(round(tap.bpm, 1) if tap.bpm else None)


@router.post("/beat-source/tap")
async def tap_beat(request: Request, body: Optional[TapRequest] = None):
    """One tap. Stamped in the browser at the key or button press, so the
    network delay of this request does not move it."""
    received = time.monotonic()  # first thing: a tap without a stamp is this
    body = body or TapRequest()
    tap = _tap_source(request, need_tempo=False)
    clock = getattr(request.app.state, "tap_client_clock", None)
    if clock is None:
        clock = tap_tempo.ClientClock()
        request.app.state.tap_client_clock = clock
    t, offset, domain = clock.map_tap(body.client_id, body.tapped_at_ms, body.sent_at_ms, received)
    result = tap.tap(t, offset, domain)
    if tap.running:
        _save_tap(tap)
    status = _beat_status(request)
    status["tap"]["last_tap"] = result
    return status


@router.post("/beat-source/nudge")
async def nudge_beat(body: NudgeRequest, request: Request):
    """Move the beat a step earlier or later. On Tap the tapped grid moves;
    on every other source the engine clock takes an offset. Slewed."""
    direction = body.direction.strip().lower()
    if direction not in ("earlier", "later"):
        raise HTTPException(422, "direction must be earlier or later")
    step = body.ms / 1000.0 * (1.0 if direction == "earlier" else -1.0)
    selector = _selector(request)
    if body.reset:
        _engine(request).beat_nudge_reset()
    elif selector.mode == beat_source.TAP:
        _tap_source(request).nudge(step)
    else:
        _engine(request).beat_nudge(step)
    return _beat_status(request)


@router.post("/beat-source/resync")
async def resync_beat(request: Request):
    """The next beat becomes beat 1."""
    selector = _selector(request)
    if selector.mode == beat_source.TAP:
        _tap_source(request).resync(time.monotonic())
    else:
        _engine(request).beat_resync()
    return _beat_status(request)


@router.post("/beat-source/tempo")
async def scale_tapped_tempo(body: TempoRequest, request: Request):
    """Halve or double the tapped tempo (Tap only: the other sources know
    their tempo)."""
    factors = {"half": 0.5, "double": 2.0}
    action = body.action.strip().lower()
    if action not in factors:
        raise HTTPException(422, "action must be half or double")
    tap = _tap_source(request)
    try:
        tap.scale(factors[action], time.monotonic())
    except tap_tempo.TapError as e:
        raise HTTPException(409, str(e))
    _save_tap(tap)
    return _beat_status(request)


@router.post("/beat-source/clear")
async def clear_tapped_tempo(request: Request):
    """Forget the tapped tempo. On Tap the audio carries the beat until the
    next tap."""
    _selector(request).tap.clear()
    capture_settings.save_tap_bpm(None)
    return _beat_status(request)


@router.post("/reactive/disable")
async def disable_reactive_mode(request: Request):
    """Disable reactive lighting mode."""
    request.app.state.reactive_mode = False
    request.app.state.reactive_rig_id = None

    # Optionally blackout
    if hasattr(request.app.state, 'dmx_controller'):
        try:
            await request.app.state.dmx_controller.blackout(fade_time=0.5)
        except Exception:
            pass

    return {"status": "disabled", "message": "Reactive lighting mode disabled"}


@router.get("/reactive/status")
async def get_reactive_status(request: Request):
    """Get current reactive lighting mode status."""
    return {
        "enabled": getattr(request.app.state, 'reactive_mode', False),
        "rig_id": getattr(request.app.state, 'reactive_rig_id', None),
        "audio_analyzer": hasattr(request.app.state, 'audio_analyzer') and request.app.state.audio_analyzer is not None,
        "dmx_controller": hasattr(request.app.state, 'dmx_controller') and request.app.state.dmx_controller is not None,
    }
