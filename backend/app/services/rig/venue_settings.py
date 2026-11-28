"""
Venue file settings
===================

The optional `settings` section of a venue file (docs/VENUE_FILE.md): where
the show's output goes (the Art-Net target) and which audio input the show
listens to. Both are settings of this PC, not of a rig: the app keeps one
output target (the DMX controller's, in memory) and one remembered capture
device (`audio_capture.json`).

So loading a file never applies them. The load answer offers them as
`suggested_settings`, and only the operator's own press of Apply writes them,
through `apply_settings` here. Even then nothing is sent to a device:

- the output target is changed only while output is off. The controller
  reconnects when its target changes, so a change while it is on would start
  sending the live frames to the new address at once;
- the audio device is only remembered (as picking it does, minus the start):
  capture is not started, stopped or moved. A device this PC does not have is
  never remembered.
"""

from __future__ import annotations

import ipaddress
import logging
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

OUTPUT_TARGET = "output_target"
AUDIO_INPUT = "audio_input"

# The protocol the app sends. The file names it so a later reader knows.
PROTOCOL = "artnet"
MAX_UNIVERSES = 64
MAX_UNIVERSE = 32767  # a 15-bit Art-Net Port-Address, as the controller takes it
MAX_DEVICE_NAME = 255
MAX_HOSTAPI = 100

DEVICE_NOT_FOUND = "device not found on this PC, kept the current one"
OUTPUT_IS_ON = (
    "output is on, so the target was not changed: changing it now would send the live show to the new "
    "address. Turn output off and apply again"
)


class BadSetting(ValueError):
    """Why a setting from a file cannot be used, in words for the operator."""


# ---------------------------------------------------------------------------
# Checking
# ---------------------------------------------------------------------------

def _whole(value: Any, name: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BadSetting(f"{name} is not a whole number")
    if not low <= value <= high:
        raise BadSetting(f"{name} {value} is outside {low} to {high}")
    return value


def _text(value: Any, name: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise BadSetting(f"{name} is not text")
    if len(value) > limit:
        raise BadSetting(f"{name} is longer than {limit} characters")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise BadSetting(f"{name} holds text that cannot be stored")
    return value


def check_output_target(raw: Any) -> Dict[str, Any]:
    """The output target as the controller takes it. BadSetting says why not."""
    if not isinstance(raw, dict):
        raise BadSetting("it is not an object")
    protocol = raw.get("protocol", PROTOCOL)
    if protocol != PROTOCOL:
        raise BadSetting(f"protocol {protocol!r} is not one this app sends (it sends Art-Net)")
    address = raw.get("ip_address")
    if not isinstance(address, str):
        raise BadSetting("ip_address is not text")
    try:
        ip = ipaddress.IPv4Address(address.strip())
    except ValueError:
        raise BadSetting(f"ip_address {address[:40]!r} is not an IPv4 address")
    broadcast = raw.get("broadcast", False)
    if not isinstance(broadcast, bool):
        raise BadSetting("broadcast is not true or false")
    universes = raw.get("universes")
    if not isinstance(universes, list) or not universes:
        raise BadSetting("universes is not a list of universes")
    if len(universes) > MAX_UNIVERSES:
        raise BadSetting(f"it lists more than {MAX_UNIVERSES} universes")
    checked = []
    for value in universes:
        number = _whole(value, "universe", 0, MAX_UNIVERSE)
        if number not in checked:
            checked.append(number)
    return {
        "protocol": PROTOCOL,
        "ip_address": str(ip),
        "port": _whole(raw.get("port", 6454), "port", 1, 65535),
        "broadcast": broadcast,
        "net": _whole(raw.get("net", 0), "net", 0, 127),
        "subnet": _whole(raw.get("subnet", 0), "subnet", 0, 15),
        "universes": checked,
    }


def check_audio_input(raw: Any) -> Dict[str, Any]:
    """The audio input: a device name, and the host API it was picked under."""
    if not isinstance(raw, dict):
        raise BadSetting("it is not an object")
    out = {"device_name": _text(raw.get("device_name"), "device_name", MAX_DEVICE_NAME)}
    hostapi = raw.get("hostapi")
    out["hostapi"] = None if hostapi is None else _text(hostapi, "hostapi", MAX_HOSTAPI)
    return out


CHECKS = {OUTPUT_TARGET: check_output_target, AUDIO_INPUT: check_audio_input}


def read_settings(raw: Any) -> Tuple[Dict[str, Optional[Dict[str, Any]]], List[Dict[str, str]]]:
    """(the settings a file's section holds, the ones ignored and why).

    Each setting stands alone: a bad output target leaves a good audio input,
    and a bad section never stops the rig from loading.
    """
    found: Dict[str, Optional[Dict[str, Any]]] = {OUTPUT_TARGET: None, AUDIO_INPUT: None}
    ignored: List[Dict[str, str]] = []
    if raw is None:
        return found, ignored
    if not isinstance(raw, dict):
        return found, [{"setting": "settings", "reason": "the settings section is not an object"}]
    for name, check in CHECKS.items():
        if raw.get(name) is None:
            continue
        try:
            found[name] = check(raw[name])
        except BadSetting as e:
            ignored.append({"setting": name, "reason": str(e)})
    return found, ignored


# ---------------------------------------------------------------------------
# This PC's settings
# ---------------------------------------------------------------------------

def current_output_target(state: Any) -> Optional[Dict[str, Any]]:
    controller = getattr(state, "dmx_controller", None)
    config = getattr(controller, "config", None)
    if config is None:
        return None
    try:
        return check_output_target({"protocol": PROTOCOL, **config.model_dump()})
    except BadSetting:
        return None  # an unset or odd target is not worth carrying


def current_audio_input() -> Optional[Dict[str, Any]]:
    from app.services.audio import capture_settings

    remembered = capture_settings.load()
    if not remembered.get("device_name"):
        return None
    try:
        return check_audio_input(remembered)
    except BadSetting:
        return None


def current_settings(state: Any) -> Dict[str, Optional[Dict[str, Any]]]:
    """What a saved file carries: this PC's output target and remembered audio input."""
    return {OUTPUT_TARGET: current_output_target(state), AUDIO_INPUT: current_audio_input()}


def output_is_on(state: Any) -> bool:
    return bool(getattr(getattr(state, "dmx_controller", None), "is_connected", False))


async def audio_devices(state: Any) -> Optional[List[dict]]:
    """This PC's capture devices, or None when they cannot be listed."""
    if getattr(state, "audio_capture", None) is None:
        return None
    import asyncio

    from app.services.audio.system_audio_capture import SystemAudioCapture

    try:
        # As the device list endpoint: listing initialises COM, which can block.
        return await asyncio.get_running_loop().run_in_executor(None, SystemAudioCapture.list_devices)
    except Exception:
        logger.warning("venue file settings: audio devices could not be listed", exc_info=True)
        return None


def matching_device(devices: Optional[List[dict]], wanted: Dict[str, Any]) -> Optional[dict]:
    """The device of that exact name on this PC, the way a remembered device is found again
    at boot: its host API first, else the first entry that can be captured from."""
    from app.services.audio.system_audio_capture import capture_refusal

    matches = [d for d in devices or [] if str(d.get("name", "")) == wanted["device_name"]]
    if wanted.get("hostapi"):
        for d in matches:
            if str(d.get("hostapi") or "") == wanted["hostapi"] and capture_refusal(d) is None:
                return d
    return next((d for d in matches if capture_refusal(d) is None), None)


async def suggested_settings(state: Any, found: Dict[str, Optional[Dict[str, Any]]]) -> Dict[str, Any]:
    """The file's settings next to this PC's, for the load answer. Nothing is written."""
    out: Dict[str, Any] = {}
    target = found.get(OUTPUT_TARGET)
    if target is not None:
        current = current_output_target(state)
        out[OUTPUT_TARGET] = {
            **target,
            "current": current,
            "same_as_current": current == target,
            "output_is_on": output_is_on(state),
        }
    audio = found.get(AUDIO_INPUT)
    if audio is not None:
        current = current_audio_input()
        device = matching_device(await audio_devices(state), audio)
        entry = {
            **audio,
            "current": current,
            "same_as_current": current is not None and current["device_name"] == audio["device_name"],
            "found_on_this_pc": device is not None,
        }
        if device is None:
            entry["note"] = DEVICE_NOT_FOUND
        out[AUDIO_INPUT] = entry
    return out


# ---------------------------------------------------------------------------
# Applying, on the operator's request only
# ---------------------------------------------------------------------------

async def apply_settings(state: Any, raw: Any) -> Dict[str, Any]:
    """Apply what the operator chose to take from a venue file.

    The body is checked again exactly as a file's section is. Each setting
    answers with `applied` and, when it was not, `reason`.
    """
    found, ignored = read_settings(raw)
    result: Dict[str, Any] = {"ignored": ignored}

    target = found[OUTPUT_TARGET]
    if target is not None:
        controller = getattr(state, "dmx_controller", None)
        if controller is None:
            result[OUTPUT_TARGET] = {"applied": False, "reason": "DMX output is not available on this PC"}
        else:
            from app.schemas.dmx import ArtNetConfig

            config = ArtNetConfig(**{k: v for k, v in target.items() if k != "protocol"})
            # Stored only while output is off: nothing connects or sends.
            if await controller.set_config_while_off(config):
                result[OUTPUT_TARGET] = {"applied": True, **target}
            else:
                result[OUTPUT_TARGET] = {"applied": False, "reason": OUTPUT_IS_ON}

    audio = found[AUDIO_INPUT]
    if audio is not None:
        device = matching_device(await audio_devices(state), audio)
        if device is None:
            result[AUDIO_INPUT] = {"applied": False, "reason": DEVICE_NOT_FOUND, **audio}
        else:
            from app.services.audio import capture_settings

            remembered = capture_settings.load()
            # Remembered only. Whether capture runs is left as it was; a running
            # capture stays on its device until someone starts it again.
            capture_settings.save(
                device.get("name") or audio["device_name"],
                running=remembered["running"],
                hostapi=device.get("hostapi") or audio.get("hostapi"),
            )
            result[AUDIO_INPUT] = {
                "applied": True,
                "device_name": device.get("name") or audio["device_name"],
                "hostapi": device.get("hostapi") or audio.get("hostapi"),
                "capture_running": bool(getattr(getattr(state, "audio_capture", None), "is_running", False)),
            }
    return result
