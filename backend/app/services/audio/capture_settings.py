"""
Remembered Audio Capture Choice
===============================

The operator picks the capture device once, from the dashboard. That choice
used to live only in memory, so after a power cut or a reboot the show came
back with no audio until someone picked the device again, which on an
unattended install means a dead night.

This keeps the choice in a small JSON file next to the database: the device's
name (indices move between boots, names do not) and whether capture was left
running. Boot starts it again from here. A missing or unreadable file means
nothing was chosen, never an error.
"""

import json
import logging
import os
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

FILENAME = "audio_capture.json"


def settings_path(data_dir: Optional[Path] = None) -> Path:
    if data_dir is None:
        from app.core.config import settings

        data_dir = settings.data_dir
    return Path(data_dir) / FILENAME


def load(data_dir: Optional[Path] = None) -> dict:
    """The remembered choice: {"device_name": str|None, "running": bool}."""
    path = settings_path(data_dir)
    try:
        raw = json.loads(path.read_text())
    except FileNotFoundError:
        return {"device_name": None, "running": False}
    except Exception as e:
        logger.warning("Ignoring unreadable audio capture settings at %s: %s", path, e)
        return {"device_name": None, "running": False}
    name = raw.get("device_name") if isinstance(raw, dict) else None
    choice = {
        "device_name": name if isinstance(name, str) and name.strip() else None,
        "running": bool(raw.get("running")) if isinstance(raw, dict) else False,
    }
    # Present only when one was remembered: Windows lists the same input once
    # per host API, and this says which of those entries was picked.
    hostapi = raw.get("hostapi") if isinstance(raw, dict) else None
    if choice["device_name"] and isinstance(hostapi, str) and hostapi.strip():
        choice["hostapi"] = hostapi
    return choice


def save(
    device_name: Optional[str],
    running: bool,
    data_dir: Optional[Path] = None,
    hostapi: Optional[str] = None,
) -> None:
    """Remember the choice. Best effort: a read-only disk must not stop the show."""
    record = {"device_name": device_name, "running": bool(running)}
    if device_name and hostapi:
        record["hostapi"] = hostapi
    # The beat source lives in the same file; picking a device keeps it.
    record.update({k: v for k, v in _raw(data_dir).items() if k in _BEAT_KEYS})
    _write(record, data_dir)


def _raw(data_dir: Optional[Path] = None) -> dict:
    try:
        raw = json.loads(settings_path(data_dir).read_text())
    except Exception:
        return {}
    return raw if isinstance(raw, dict) else {}


def _write(record: dict, data_dir: Optional[Path] = None) -> None:
    path = settings_path(data_dir)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record))
        os.replace(tmp, path)
    except Exception as e:
        logger.warning("Could not save audio capture settings to %s: %s", path, e)


_BEAT_KEYS = ("beat_source", "prodjlink_bind", "midi_clock_port", "tap_bpm")


def load_tap_bpm(data_dir: Optional[Path] = None) -> Optional[float]:
    """The last tapped tempo, so a restart in Tap mode resumes at it."""
    from app.services.audio.tap_tempo import MAX_BPM, MIN_BPM

    bpm = _raw(data_dir).get("tap_bpm")
    if isinstance(bpm, bool) or not isinstance(bpm, (int, float)):
        return None
    return float(bpm) if MIN_BPM <= bpm <= MAX_BPM else None


def save_tap_bpm(bpm: Optional[float], data_dir: Optional[Path] = None) -> None:
    """Remember the tapped tempo (None forgets it), keeping everything else."""
    record = _raw(data_dir)
    if bpm is None:
        if "tap_bpm" not in record:
            return
        record.pop("tap_bpm", None)
    else:
        rounded = round(float(bpm), 2)
        if record.get("tap_bpm") == rounded:
            return  # unchanged: no disk write on every tap
        record["tap_bpm"] = rounded
    _write(record, data_dir)


def load_midi_clock_port(data_dir: Optional[Path] = None) -> Optional[str]:
    """The MIDI input chosen for MIDI clock, or None if none was chosen."""
    port = _raw(data_dir).get("midi_clock_port")
    return port.strip() if isinstance(port, str) and port.strip() else None


def load_beat_source(data_dir: Optional[Path] = None) -> dict:
    """{"beat_source": "audio"|"prodjlink"|"midiclock"|"tap"|"auto", "prodjlink_bind": str}.

    The MIDI port is saved in the same record; read it with
    `load_midi_clock_port`."""
    from app.services.audio.beat_source import DEFAULT_BIND, normalise_mode

    raw = _raw(data_dir)
    bind = raw.get("prodjlink_bind")
    return {
        "beat_source": normalise_mode(raw.get("beat_source")),
        "prodjlink_bind": bind.strip() if isinstance(bind, str) and bind.strip() else DEFAULT_BIND,
    }


def save_beat_source(
    beat_source: str,
    prodjlink_bind: str,
    data_dir: Optional[Path] = None,
    midi_clock_port: Optional[str] = None,
) -> None:
    """Remember the beat source next to the capture device, keeping that.
    `midi_clock_port` None keeps the saved port; "" clears it."""
    record = _raw(data_dir)
    record["beat_source"] = beat_source
    record["prodjlink_bind"] = prodjlink_bind
    if midi_clock_port is not None:
        port = midi_clock_port.strip()
        if port:
            record["midi_clock_port"] = port
        else:
            record.pop("midi_clock_port", None)
    _write(record, data_dir)


def set_running(running: bool, data_dir: Optional[Path] = None) -> None:
    """Keep the remembered device, change only whether capture should run."""
    remembered = load(data_dir)
    save(remembered["device_name"], running, data_dir, hostapi=remembered.get("hostapi"))
