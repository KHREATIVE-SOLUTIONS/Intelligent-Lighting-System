"""
Remembered Art-Net Output Target
================================

The operator points Art-Net at a node (Discover nodes, Use this node) or at a
previs computer (configure-unicast), or back to broadcast. That used to last
only until the backend restarted, then output went back to ARTNET_IP: after a
power cut the show came back sending to the wrong place.

The choice is kept in ``artnet_target.json`` next to the database (the same
data folder as ``audio_capture.json``): the IP, unicast or broadcast, the
node's short name when it came from discovery, and when it was saved. Nothing
secret is stored.

Where output goes at startup, first match wins:

1. ``saved``: a valid saved target in the file.
2. ``env``: ARTNET_IP set by the operator (environment variable or backend/.env).
3. ``default``: the built-in ARTNET_IP default, limited broadcast.

A file that is unreadable, not JSON, or names an address that is not a usable
target is ignored with a warning (log and API) and the next rule applies. It
never stops the backend and never sends to an invalid address.
"""

import ipaddress
import json
import logging
import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

FILENAME = "artnet_target.json"
VERSION = 1
BROADCAST_ADDRESS = "255.255.255.255"
MODES = ("unicast", "broadcast")
NODE_NAME_MAX = 64

SOURCE_SAVED = "saved"
SOURCE_ENV = "env"
SOURCE_DEFAULT = "default"
# Changed this run through a path that does not remember (PUT /config), or a
# save that failed: output goes there now but a restart will not.
SOURCE_SESSION = "session"

PRECEDENCE_RULE = (
    "saved target file, else ARTNET_IP set in the environment or backend/.env, "
    "else the default 255.255.255.255 broadcast; an invalid saved file is ignored"
)


@dataclass(frozen=True)
class SavedTarget:
    ip: str
    mode: str  # "unicast" | "broadcast"
    node_name: Optional[str] = None
    saved_at: Optional[float] = None
    # The output's universe offset for this node (0 when the file has none).
    universe_offset: int = 0

    @property
    def broadcast(self) -> bool:
        """The controller's broadcast flag for this target.

        Only the limited broadcast sets it: with the flag on the controller
        sends to 255.255.255.255 whatever the IP, which would turn a saved
        directed broadcast (192.168.1.255) into a LAN-wide one. A directed
        broadcast keeps its address and still goes out as a broadcast, since
        the controller treats any x.x.x.255 that way.
        """
        return self.mode == "broadcast" and self.ip == BROADCAST_ADDRESS

    def to_dict(self) -> dict:
        return {
            "ip": self.ip,
            "mode": self.mode,
            "node_name": self.node_name,
            "saved_at": self.saved_at,
            "universe_offset": self.universe_offset,
        }


UNIVERSE_OFFSET_MIN = -16
UNIVERSE_OFFSET_MAX = 16


def clean_offset(value: object) -> Optional[int]:
    """A saved universe offset, or None when it is not a whole number in range."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if UNIVERSE_OFFSET_MIN <= value <= UNIVERSE_OFFSET_MAX else None


def settings_path(data_dir: Optional[Path] = None) -> Path:
    if data_dir is None:
        from app.core.config import settings

        data_dir = settings.data_dir
    return Path(data_dir) / FILENAME


def unicast_error(value: object) -> Optional[str]:
    """Why ``value`` is not one IPv4 unicast node address, or None if it is."""
    if not isinstance(value, str):
        return f"Not an IPv4 address: {value!r}"
    try:
        addr = ipaddress.IPv4Address(value.strip())
    except ValueError:
        return f"Not an IPv4 address: {value!r}"
    if addr.is_unspecified or addr.is_multicast or addr.is_reserved or str(addr) == BROADCAST_ADDRESS:
        return f"{addr} is not a unicast address"
    # The controller treats any x.x.x.255 as a broadcast, so it would not be
    # a single node's output any more.
    if str(addr).endswith(".255"):
        return f"{addr} looks like a broadcast address"
    return None


def broadcast_error(value: object) -> Optional[str]:
    """Why ``value`` is not a broadcast target (limited or x.x.x.255)."""
    if not isinstance(value, str):
        return f"Not an IPv4 address: {value!r}"
    try:
        addr = ipaddress.IPv4Address(value.strip())
    except ValueError:
        return f"Not an IPv4 address: {value!r}"
    if not str(addr).endswith(".255"):
        return f"{addr} is not a broadcast address"
    return None


def validate_target(ip: object, mode: object) -> Optional[str]:
    """The one check both saving and loading use. None means usable."""
    if mode not in MODES:
        return f"Unknown output mode: {mode!r}"
    return unicast_error(ip) if mode == "unicast" else broadcast_error(ip)


def clean_node_name(name: object) -> Optional[str]:
    """A node's short name is network text: printable only, short, or None."""
    if not isinstance(name, str):
        return None
    cleaned = "".join(ch for ch in name if ch.isprintable()).strip()
    return cleaned[:NODE_NAME_MAX] or None


def load(data_dir: Optional[Path] = None) -> Tuple[Optional[SavedTarget], Optional[str]]:
    """The saved target and a warning. A missing file is (None, None)."""
    path = settings_path(data_dir)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, None
    except Exception as e:
        return None, _warn(path, f"unreadable ({e.__class__.__name__}: {e})")
    if not isinstance(raw, dict):
        return None, _warn(path, "not a JSON object")
    ip, mode = raw.get("ip"), raw.get("mode")
    problem = validate_target(ip, mode)
    if problem:
        return None, _warn(path, problem)
    saved_at = raw.get("saved_at")
    # An older file has no offset (0). A bad one is ignored, not the whole
    # target: the node is still the right node, only the offset is unknown.
    warning = None
    offset = clean_offset(raw.get("universe_offset", 0))
    if offset is None:
        warning = _warn(path, f"universe_offset {raw.get('universe_offset')!r} is not -16..16; using 0")
        offset = 0
    return SavedTarget(
        ip=str(ipaddress.IPv4Address(ip.strip())),
        mode=mode,
        node_name=clean_node_name(raw.get("node_name")),
        saved_at=float(saved_at) if isinstance(saved_at, (int, float)) and not isinstance(saved_at, bool) else None,
        universe_offset=offset,
    ), warning


def _warn(path: Path, reason: str) -> str:
    message = f"Ignored the saved Art-Net target in {path.name}: {reason}"
    logger.warning("%s (%s)", message, path)
    return message


def save(
    ip: str,
    mode: str,
    node_name: Optional[str] = None,
    data_dir: Optional[Path] = None,
    universe_offset: int = 0,
) -> SavedTarget:
    """Write the target atomically. Raises ValueError for a bad target, OSError on disk trouble."""
    problem = validate_target(ip, mode)
    if problem:
        raise ValueError(problem)
    if clean_offset(universe_offset) is None:
        raise ValueError(f"universe offset must be {UNIVERSE_OFFSET_MIN}..{UNIVERSE_OFFSET_MAX}, not {universe_offset!r}")
    target = SavedTarget(
        ip=str(ipaddress.IPv4Address(ip.strip())),
        mode=mode,
        node_name=clean_node_name(node_name),
        saved_at=round(time.time(), 3),
        universe_offset=universe_offset,
    )
    path = settings_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"version": VERSION, **target.to_dict()}
    # A unique temp file in the same folder, closed before the replace (Windows
    # will not replace over an open handle), so a crash mid-write leaves the
    # old file whole rather than half a new one.
    fd, tmp_name = tempfile.mkstemp(prefix=FILENAME + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(record, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def forget(data_dir: Optional[Path] = None) -> bool:
    """Delete the saved target, corrupt or not. True if there was a file."""
    path = settings_path(data_dir)
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False


def resolve_startup(
    saved: Optional[SavedTarget],
    env_ip: Optional[str],
    default_ip: str = BROADCAST_ADDRESS,
) -> Tuple[str, bool, str]:
    """(ip, broadcast flag, source) for startup. Pure, so every rule is testable.

    ``env_ip`` is ARTNET_IP only when the operator set it, else None.
    """
    if saved is not None:
        return saved.ip, saved.broadcast, SOURCE_SAVED
    if env_ip is not None:
        return env_ip, False, SOURCE_ENV
    return default_ip, False, SOURCE_DEFAULT


class TargetMemory:
    """What the running backend knows about the saved target.

    Loaded once at startup and kept current by save and forget, so polled
    status endpoints never re-read the file (a corrupt one would flood the log).
    """

    def __init__(
        self,
        saved: Optional[SavedTarget] = None,
        warning: Optional[str] = None,
        env_ip: Optional[str] = None,
        default: str = BROADCAST_ADDRESS,
        data_dir: Optional[Path] = None,
    ):
        self.saved = saved
        self.warning = warning
        self.env_ip = env_ip
        self.default = default
        self.data_dir = data_dir
        self.last_save_error: Optional[str] = None

    @classmethod
    def from_disk(cls, settings_obj=None, data_dir: Optional[Path] = None) -> "TargetMemory":
        saved, warning = load(data_dir)
        return cls(saved, warning, operator_env_ip(settings_obj), default_ip(settings_obj), data_dir)

    def fallback(self) -> Tuple[str, str]:
        """(ip, source) that output goes to when nothing is saved."""
        if self.env_ip is not None:
            return self.env_ip, SOURCE_ENV
        return self.default, SOURCE_DEFAULT

    def remember(
        self, ip: str, mode: str, node_name: Optional[str] = None, universe_offset: int = 0,
    ) -> Tuple[bool, Optional[str]]:
        """Save, best effort: a read-only disk must not fail the switch itself."""
        try:
            self.saved = save(ip, mode, node_name, self.data_dir, universe_offset=universe_offset)
        except (OSError, ValueError) as e:
            self.last_save_error = f"Could not save the Art-Net target: {e}"
            logger.warning(self.last_save_error)
            return False, self.last_save_error
        self.warning = None
        self.last_save_error = None
        return True, None

    def forget(self) -> bool:
        existed = forget(self.data_dir)
        self.saved = None
        self.warning = None
        self.last_save_error = None
        return existed

    def source_of(self, target_ip: Optional[str]) -> str:
        """Where the target output is going to right now came from."""
        if self.saved is not None:
            return SOURCE_SAVED if target_ip == self.saved.ip else SOURCE_SESSION
        fallback_ip, fallback_source = self.fallback()
        fallback_resolved = fallback_ip.strip() or BROADCAST_ADDRESS
        if fallback_resolved == "0.0.0.0":
            fallback_resolved = BROADCAST_ADDRESS
        return fallback_source if target_ip == fallback_resolved else SOURCE_SESSION

    def describe(self, controller) -> dict:
        target_ip = controller.target_ip if controller is not None else None
        fallback_ip, fallback_source = self.fallback()
        warnings = [w for w in (self.warning, self.last_save_error) if w]
        return {
            "target": target_ip,
            # The controller's own rule: any x.x.x.255 goes out as a broadcast.
            "mode": (
                None if target_ip is None
                else "broadcast" if target_ip.endswith(".255") else "unicast"
            ),
            "source": self.source_of(target_ip) if controller is not None else None,
            "node_name": (
                self.saved.node_name
                if self.saved is not None and target_ip == self.saved.ip else None
            ),
            "saved": self.saved.to_dict() if self.saved is not None else None,
            "fallback": {"ip": fallback_ip, "source": fallback_source},
            "warnings": warnings,
            "rule": PRECEDENCE_RULE,
        }


def memory_for(app_state) -> TargetMemory:
    """The app's TargetMemory, created from disk on first use (tests, odd startups)."""
    memory = getattr(app_state, "artnet_target_memory", None)
    if memory is None:
        memory = TargetMemory.from_disk()
        app_state.artnet_target_memory = memory
    return memory


def apply_at_startup(controller, memory: TargetMemory) -> str:
    """Point a not-yet-connected controller at the resolved target. Returns the source."""
    ip, broadcast, source = resolve_startup(memory.saved, memory.env_ip, memory.default)
    if source == SOURCE_SAVED:
        controller.config = controller.config.model_copy(
            update={"ip_address": ip, "broadcast": broadcast,
                    "universe_offset": memory.saved.universe_offset}
        )
        logger.info(
            "Art-Net output: saved target %s (%s%s%s)", ip, memory.saved.mode,
            f", node {memory.saved.node_name}" if memory.saved.node_name else "",
            f", universe offset {memory.saved.universe_offset:+d}" if memory.saved.universe_offset else "",
        )
    else:
        logger.info("Art-Net output: %s from %s", controller.target_ip, source)
    return source


def operator_env_ip(settings_obj=None) -> Optional[str]:
    """ARTNET_IP if it came from the environment or .env, not the built-in default."""
    if settings_obj is None:
        from app.core.config import settings as settings_obj
    if "ARTNET_IP" in settings_obj.model_fields_set:
        return settings_obj.ARTNET_IP
    return None


def default_ip(settings_obj=None) -> str:
    if settings_obj is None:
        from app.core.config import settings as settings_obj
    field = type(settings_obj).model_fields.get("ARTNET_IP")
    return field.default if field is not None and isinstance(field.default, str) else BROADCAST_ADDRESS
