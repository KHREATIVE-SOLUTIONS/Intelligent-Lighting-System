"""
#73: colour and energy source modes
===================================

Where the #71 rig palette's colours come from (`colour_source`), and whether
the energy tiers lean toward that source (`energy_source`). Both are palette
settings, saved in `palettes.json`. docs/COLOUR_SOURCE_MODES.md.

Colour source:

* `lead` (default): the Lighting app picks its own palette (the show before #72).
* `follow_vj`: the AI VJ app's colours over the #72 show-state link (the #72
  `follow` role; `role` lead / follow still works and maps to lead / follow_vj).
* `follow_external`: a human VJ (Resolume or similar). The key colours of the
  video output (Spout or NDI frames, through `frame_palette.FrameAnalyser`) or
  the colours Resolume sends over OSC (`ResolumeOscState`).
* `manual`: an operator-picked palette of 2 or 3 colours.

Energy source: `local` (default: the local audio analysis) or `follow_source`
(the tiers lean toward the colour source's energy: the VJ app's, or the video's
motion and brightness change; lead and manual have none, so local).

Every source goes through the one #71 choke point: `PaletteCap.follow_keys`,
read only when a palette change lands. So the cap (2 or 3 colours) and the
musical change rule (a new palette only on a section or drop downbeat) hold
for every mode. A manual palette is the operator's own: it is not swapped for a
library scheme by the no-repeat rule, and a new manual pick lands on the next
downbeat (a bar line), not the next section.

The capture adapters are optional: each checks its own dependency when asked,
and with it missing reports itself disabled with the reason. Nothing here is a
required dependency, nothing is installed, and no thread or socket opens until
the colour source is `follow_external`.

* Spout: the free `SpoutGL` Python binding (Windows).
* NDI: an NDI Python binding (`NDIlib`, from ndi-python) and the free NDI runtime.
* Resolume OSC: the standard library only. Listens (receive only, never sends)
  on 127.0.0.1, UDP port `RESOLUME_OSC_PORT` (default 7001, Resolume's usual OSC
  output port).
"""

from __future__ import annotations

import colorsys
import importlib
import logging
import math
import os
import socket
import struct
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from . import frame_palette
from .palette_cap import distinct_keys, is_chromatic

logger = logging.getLogger(__name__)

RGBt = Tuple[float, float, float]

# --- the modes --------------------------------------------------------------------------

LEAD, FOLLOW_VJ, FOLLOW_EXTERNAL, MANUAL = "lead", "follow_vj", "follow_external", "manual"
COLOUR_SOURCES: Tuple[str, ...] = (LEAD, FOLLOW_VJ, FOLLOW_EXTERNAL, MANUAL)
ENERGY_LOCAL, ENERGY_FOLLOW = "local", "follow_source"
ENERGY_SOURCES: Tuple[str, ...] = (ENERGY_LOCAL, ENERGY_FOLLOW)
DEFAULT_COLOUR_SOURCE, DEFAULT_ENERGY_SOURCE = LEAD, ENERGY_LOCAL
# The operator's palette until one is picked: magenta and a sky blue.
DEFAULT_MANUAL: Tuple[str, ...] = ("#ff0080", "#00b4ff")
MANUAL_MIN, MANUAL_MAX = 2, 3

# A colour source this old (by the engine's clock) is no longer followed.
STALE_S = 2.0
# How often the frame adapters analyse a frame (the analysis is cheap; the copy is not).
ANALYSE_HZ = 15.0
OSC_HOST = "127.0.0.1"
DEFAULT_OSC_PORT = 7001
# An OSC layer quieter than this (opacity) does not count toward the palette.
OSC_MIN_OPACITY = 0.05


def parse_colour_source(value: Any) -> str:
    choice = str(value if isinstance(value, str) else "").strip().lower()
    if choice not in COLOUR_SOURCES:
        raise ValueError(f"colour_source must be one of {', '.join(COLOUR_SOURCES)}")
    return choice


def parse_energy_source(value: Any) -> str:
    choice = str(value if isinstance(value, str) else "").strip().lower()
    if choice not in ENERGY_SOURCES:
        raise ValueError(f"energy_source must be one of {', '.join(ENERGY_SOURCES)}")
    return choice


def role_sources(role: str) -> Tuple[str, str]:
    """#72's role as the two sources: follow is the VJ's colours and energy."""
    return (FOLLOW_VJ, ENERGY_FOLLOW) if role == "follow" else (LEAD, ENERGY_LOCAL)


def _hex(rgb8: Sequence[int]) -> str:
    return "#" + "".join(f"{int(c):02x}" for c in rgb8)


def _one_colour(value: Any) -> str:
    if isinstance(value, str):
        s = value.strip().lower()
        if s.startswith("#"):
            s = s[1:]
        if len(s) == 3:
            s = "".join(c * 2 for c in s)
        if len(s) != 6 or any(c not in "0123456789abcdef" for c in s):
            raise ValueError("a manual colour must be #rrggbb or [r, g, b]")
        return "#" + s
    if isinstance(value, (list, tuple)) and len(value) == 3:
        out = []
        for c in value:
            if isinstance(c, bool) or not isinstance(c, (int, float)) or not math.isfinite(float(c)):
                raise ValueError("a manual colour's bytes must be numbers 0-255")
            if not 0 <= float(c) <= 255:
                raise ValueError("a manual colour's bytes must be 0-255")
            out.append(int(round(float(c))))
        return _hex(out)
    raise ValueError("a manual colour must be #rrggbb or [r, g, b]")


def parse_manual_colours(value: Any) -> Tuple[str, ...]:
    """2 or 3 colours, each '#rrggbb' (or '#rgb') or [r, g, b] 0-255, at least one
    of them a colour (not white, grey or black). Returned as '#rrggbb'. Raises ValueError."""
    if not isinstance(value, (list, tuple)) or not MANUAL_MIN <= len(value) <= MANUAL_MAX:
        raise ValueError(f"manual_colours must be a list of {MANUAL_MIN} or {MANUAL_MAX} colours")
    colours = tuple(_one_colour(v) for v in value)
    if not any(is_chromatic(hex_rgb(c)) for c in colours):
        raise ValueError("manual_colours need at least one colour that is not white, grey or black")
    return colours


def hex_rgb(colour: str) -> RGBt:
    s = colour.lstrip("#")
    return (int(s[0:2], 16) / 255.0, int(s[2:4], 16) / 255.0, int(s[4:6], 16) / 255.0)


def manual_keys(colours: Sequence[str]) -> Tuple[RGBt, ...]:
    return tuple(hex_rgb(c) for c in colours)


# --- OSC 1.0, receive only ----------------------------------------------------------------


def _osc_string(data: bytes, i: int) -> Tuple[str, int]:
    end = data.index(b"\0", i)
    s = data[i:end].decode("utf-8", "replace")
    return s, (end + 4) & ~3


def parse_osc(data: bytes, depth: int = 0) -> List[Tuple[str, Tuple[Any, ...]]]:
    """An OSC 1.0 packet (a message or a bundle) as [(address, args)]. Raises ValueError.

    Types: i f d h s S b r (an RGBA colour, as a 4-tuple of bytes) T F N I c m."""
    if depth > 4:
        raise ValueError("OSC bundles nested too deep")
    try:
        if data.startswith(b"#bundle\0"):
            out: List[Tuple[str, Tuple[Any, ...]]] = []
            i = 16                                          # "#bundle\0" + the time tag
            while i + 4 <= len(data):
                (size,) = struct.unpack(">i", data[i:i + 4])
                i += 4
                if size <= 0 or i + size > len(data):
                    raise ValueError("a bad OSC bundle element size")
                out.extend(parse_osc(data[i:i + size], depth + 1))
                i += size
            return out
        address, i = _osc_string(data, 0)
        if not address.startswith("/"):
            raise ValueError("an OSC address starts with /")
        if i >= len(data):
            return [(address, ())]
        tags, i = _osc_string(data, i)
        if not tags.startswith(","):
            raise ValueError("an OSC type tag string starts with ,")
        args: List[Any] = []
        for t in tags[1:]:
            if t == "i":
                args.append(struct.unpack(">i", data[i:i + 4])[0]); i += 4
            elif t == "f":
                args.append(struct.unpack(">f", data[i:i + 4])[0]); i += 4
            elif t == "d":
                args.append(struct.unpack(">d", data[i:i + 8])[0]); i += 8
            elif t == "h":
                args.append(struct.unpack(">q", data[i:i + 8])[0]); i += 8
            elif t in "sS":
                s, i = _osc_string(data, i)
                args.append(s)
            elif t == "b":
                (size,) = struct.unpack(">i", data[i:i + 4])
                args.append(bytes(data[i + 4:i + 4 + size])); i = (i + 4 + size + 3) & ~3
            elif t == "r":
                args.append(tuple(data[i:i + 4])); i += 4
            elif t in "cm":
                args.append(struct.unpack(">i", data[i:i + 4])[0]); i += 4
            elif t == "T":
                args.append(True)
            elif t == "F":
                args.append(False)
            elif t in "NI":
                args.append(None)
            else:
                raise ValueError(f"an unknown OSC type tag {t!r}")
        return [(address, tuple(args))]
    except (struct.error, IndexError) as e:
        raise ValueError(f"a truncated OSC packet: {e}") from None


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if math.isfinite(f) else None


class ResolumeOscState:
    """The colours Resolume (or any OSC sender) reports, weighted by layer opacity.

    Read, case-insensitive (Resolume's own address paths; any sender may use them):

    * `.../color` (or `/colour`) with an OSC colour (`r`), or 3-4 numbers (0-1, or 0-255
      when any is over 1): a colour parameter.
    * `.../color/red|green|blue` (one number each), and `.../hue|saturation|brightness`
      (0-1; a hue alone is fully saturated and bright): a colour parameter by parts.
    * `/composition/layers/<n>/.../opacity` (0-1): that layer's opacity (unset: 1).
    * `/composition/video/opacity` or `/composition/master` (0-1): the master.

    A colour parameter under `/composition/layers/<n>/` belongs to that layer.
    The palette is the parameters' colours, most opaque layer first (then the
    most recently heard), without white, grey or black, one per hue."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.params: Dict[str, Dict[str, float]] = {}   # parameter path -> parts
        self.heard: Dict[str, float] = {}               # parameter path -> when
        self.layers: Dict[str, float] = {}              # layer -> opacity
        self.master = 1.0
        self.messages = 0
        self.used = 0
        self.last_at: Optional[float] = None

    @staticmethod
    def _layer(address: str) -> str:
        parts = address.lower().strip("/").split("/")
        if len(parts) >= 3 and parts[0] == "composition" and parts[1] == "layers":
            return f"layers/{parts[2]}"
        return "composition"

    def take(self, address: str, args: Sequence[Any], now: float) -> bool:
        """One OSC message. True when it was a colour or an opacity."""
        self.messages += 1
        a = address.lower().rstrip("/")
        parts = a.strip("/").split("/")
        last = parts[-1] if parts else ""
        nums = [x for x in (_num(v) for v in args) if x is not None]
        used = False
        if last == "opacity" and nums:
            v = max(0.0, min(1.0, nums[0]))
            if a in ("/composition/video/opacity", "/composition/opacity"):
                self.master = v
            else:
                self.layers[self._layer(a)] = v
            used = True
        elif a == "/composition/master" and nums:
            self.master = max(0.0, min(1.0, nums[0]))
            used = True
        elif last in ("color", "colour"):
            rgba = next((v for v in args if isinstance(v, tuple) and len(v) == 4), None)
            vals = [c / 255.0 for c in rgba[:3]] if rgba is not None else None
            if vals is None and len(nums) >= 3:
                scale = 255.0 if max(nums[:3]) > 1.0 else 1.0
                vals = [max(0.0, min(1.0, c / scale)) for c in nums[:3]]
            if vals is not None:
                self.params[a] = {"r": vals[0], "g": vals[1], "b": vals[2]}
                self.heard[a] = now
                used = True
        elif last in ("red", "green", "blue", "hue", "saturation", "brightness") and nums:
            path = "/".join([""] + parts[:-1])
            value = max(0.0, min(1.0, nums[0] / 255.0 if nums[0] > 1.0 and last in ("red", "green", "blue")
                                 else nums[0]))
            self.params.setdefault(path, {})[last[0] if last in ("red", "green", "blue") else last] = value
            self.heard[path] = now
            used = True
        if used:
            self.used += 1
            self.last_at = float(now)
        return used

    def _rgb(self, parts: Mapping[str, float]) -> Optional[RGBt]:
        if "hue" in parts:
            r, g, b = colorsys.hsv_to_rgb(parts["hue"] % 1.0, parts.get("saturation", 1.0),
                                          parts.get("brightness", 1.0))
            return (r, g, b)
        if any(k in parts for k in ("r", "g", "b")):
            return (parts.get("r", 0.0), parts.get("g", 0.0), parts.get("b", 0.0))
        return None

    def keys(self, n: int = 3) -> Tuple[RGBt, ...]:
        weighted = []
        for path, parts in self.params.items():
            rgb = self._rgb(parts)
            if rgb is None or not is_chromatic(rgb):
                continue
            w = self.master * self.layers.get(self._layer(path), 1.0)
            if w < OSC_MIN_OPACITY:
                continue
            weighted.append((-w, -self.heard.get(path, 0.0), rgb))
        weighted.sort(key=lambda x: (x[0], x[1]))
        return distinct_keys([rgb for _w, _t, rgb in weighted], n)


# --- the capture adapters -----------------------------------------------------------------


def _import_optional(name: str) -> Tuple[Optional[Any], Optional[str]]:
    """The module, or None and why (a missing or broken optional binding is never fatal)."""
    try:
        return importlib.import_module(name), None
    except ImportError:
        return None, "not installed"
    except Exception as e:                                       # a binding that fails to load
        return None, f"failed to load ({type(e).__name__}: {str(e)[:80]})"


class Adapter:
    """One capture path. `probe` says whether it can run here (None) or why not."""

    name = "adapter"
    kind = "frames"                 # "frames" (video) or "osc"

    def __init__(self) -> None:
        self.reason: Optional[str] = None
        self.probed = False
        self.running = False
        self.error: Optional[str] = None
        self.received = 0
        self.last_at: Optional[float] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def probe(self) -> Optional[str]:
        raise NotImplementedError

    def check(self) -> Optional[str]:
        """The reason it is disabled (checked once), or None when it can run."""
        if not self.probed:
            self.reason = self.probe()
            self.probed = True
        return self.reason

    def start(self, source: "ExternalSource") -> None:
        if self.running or self.check() is not None:
            return
        # A new event per run: a thread left over from the last run still sees its own stop.
        self._stop = threading.Event()
        self.error = None
        self.running = True
        self._thread = threading.Thread(target=self._guarded, args=(source, self._stop),
                                        name=f"colour-source-{self.name}", daemon=True)
        self._thread.start()

    # Stopping runs on the engine's frame thread: it never waits longer than this
    # (each loop wakes within ~50 ms of the stop event; a daemon thread left over
    # finishes on its own).
    STOP_WAIT_S = 0.04

    def stop(self) -> None:
        self._stop.set()
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=self.STOP_WAIT_S)
        self._thread = None
        self.running = False

    def _guarded(self, source: "ExternalSource", stop: threading.Event) -> None:
        try:
            self.run(source, stop)
        except Exception as e:                                   # never take the show down
            if not stop.is_set():
                self.error = f"{type(e).__name__}: {str(e)[:160]}"
                logger.warning("Colour source adapter %s stopped: %s", self.name, self.error)
        finally:
            if self._stop is stop:                               # not a newer run's flag
                self.running = False

    def run(self, source: "ExternalSource", stop: threading.Event) -> None:
        raise NotImplementedError

    def detail(self) -> Optional[str]:
        return None

    def status(self, now: float) -> Dict[str, Any]:
        reason = self.check()
        return {
            "name": self.name,
            "kind": self.kind,
            "enabled": reason is None,
            "reason": reason,
            "running": bool(self.running),
            "error": self.error,
            "detail": self.detail(),
            "received": self.received,
            "age_s": None if self.last_at is None else round(max(0.0, float(now) - self.last_at), 2),
        }


class SpoutAdapter(Adapter):
    """Spout frames through the free SpoutGL binding (Windows only)."""

    name = "spout"
    GL_RGBA = 0x1908

    def __init__(self, sender: Optional[str] = None) -> None:
        super().__init__()
        self.sender = sender if sender is not None else os.environ.get("SPOUT_SENDER", "")

    def probe(self) -> Optional[str]:
        if sys.platform != "win32":
            return "Spout runs on Windows only"
        mod, why = _import_optional("SpoutGL")
        if mod is None:
            return f"SpoutGL Python binding {why} (optional: pip install SpoutGL)"
        return None

    def detail(self) -> Optional[str]:
        return f"sender {self.sender!r}" if self.sender else "the active Spout sender"

    def run(self, source: "ExternalSource", stop: threading.Event) -> None:  # pragma: no cover - needs Spout
        import array

        import numpy as np
        import SpoutGL  # type: ignore[import-not-found]

        period = 1.0 / ANALYSE_HZ
        with SpoutGL.SpoutReceiver() as receiver:
            receiver.setReceiverName(self.sender)
            buf, width, height = None, 0, 0
            while not stop.is_set():
                result = receiver.receiveImage(buf, self.GL_RGBA, False, 0)
                if receiver.isUpdated():
                    width, height = receiver.getSenderWidth(), receiver.getSenderHeight()
                    buf = array.array("B", bytes(width * height * 4))
                    continue
                if buf is not None and result and width and height:
                    frame = np.frombuffer(buf, dtype=np.uint8).reshape(height, width, 4)
                    source.feed_frame(frame[..., :3], adapter=self.name)
                stop.wait(period)


class NdiAdapter(Adapter):
    """NDI frames through an NDI Python binding (NDIlib) and the free NDI runtime."""

    name = "ndi"

    def __init__(self, source_name: Optional[str] = None) -> None:
        super().__init__()
        self.source_name = source_name if source_name is not None else os.environ.get("NDI_SOURCE", "")
        self.connected: Optional[str] = None

    def probe(self) -> Optional[str]:
        mod, why = _import_optional("NDIlib")
        if mod is None:
            return f"NDI Python binding (NDIlib, ndi-python) {why}"
        try:
            ok = bool(mod.initialize())
        except Exception as e:
            return f"NDI runtime failed to start ({type(e).__name__})"
        if not ok:
            return "the free NDI runtime was not found (install NDI Tools or the NDI runtime)"
        return None

    def detail(self) -> Optional[str]:
        if self.connected:
            return f"source {self.connected!r}"
        return f"looking for {self.source_name!r}" if self.source_name else "the first NDI source found"

    def run(self, source: "ExternalSource", stop: threading.Event) -> None:  # pragma: no cover - needs NDI
        import numpy as np
        import NDIlib as ndi  # type: ignore[import-not-found]

        finder = ndi.find_create_v2()
        try:
            chosen = None
            while chosen is None and not stop.is_set():
                ndi.find_wait_for_sources(finder, 50)
                for s in ndi.find_get_current_sources(finder) or []:
                    if not self.source_name or self.source_name.lower() in str(s.ndi_name).lower():
                        chosen = s
                        break
            if chosen is None:
                return
            settings = ndi.RecvCreateV3()
            settings.color_format = ndi.RECV_COLOR_FORMAT_BGRX_BGRA
            receiver = ndi.recv_create_v3(settings)
            ndi.recv_connect(receiver, chosen)
            self.connected = str(chosen.ndi_name)
            period, last = 1.0 / ANALYSE_HZ, 0.0
            try:
                while not stop.is_set():
                    kind, video, audio, meta = ndi.recv_capture_v2(receiver, 50)
                    if kind == ndi.FRAME_TYPE_VIDEO:
                        if time.monotonic() - last >= period:
                            last = time.monotonic()
                            frame = np.copy(video.data)[..., [2, 1, 0]]       # BGRA -> RGB
                            source.feed_frame(frame, adapter=self.name)
                        ndi.recv_free_video_v2(receiver, video)
                    elif kind == ndi.FRAME_TYPE_AUDIO:
                        ndi.recv_free_audio_v2(receiver, audio)
                    elif kind == ndi.FRAME_TYPE_METADATA:
                        ndi.recv_free_metadata(receiver, meta)
            finally:
                ndi.recv_destroy(receiver)
                self.connected = None
        finally:
            ndi.find_destroy(finder)


class ResolumeOscAdapter(Adapter):
    """Resolume's OSC output: colours and opacities on a localhost UDP port. Receive only."""

    name = "resolume_osc"
    kind = "osc"

    def __init__(self, port: Optional[int] = None, host: str = OSC_HOST) -> None:
        super().__init__()
        if port is None:
            try:
                port = int(os.environ.get("RESOLUME_OSC_PORT", DEFAULT_OSC_PORT))
            except ValueError:
                port = DEFAULT_OSC_PORT
        self.host = host
        self.port = int(port)
        self.bound_port: Optional[int] = None
        self.refused = 0
        self._sock: Optional[socket.socket] = None
        self._ready = threading.Event()

    def probe(self) -> Optional[str]:
        if not 0 <= self.port <= 65535:
            return f"bad OSC port {self.port}"
        return None                                              # the standard library is enough

    def detail(self) -> Optional[str]:
        port = self.bound_port if self.bound_port is not None else self.port
        return f"UDP {self.host}:{port}"

    def start(self, source: "ExternalSource") -> None:
        if self.running or self.check() is not None:
            return
        try:
            rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            rx.bind((self.host, self.port))
            rx.settimeout(0.25)
        except OSError as e:
            self.error = f"cannot listen on UDP {self.host}:{self.port} ({e.strerror or e})"
            return
        self._sock = rx
        self.bound_port = rx.getsockname()[1]
        super().start(source)

    def stop(self) -> None:
        # Close first: a thread blocked in recvfrom wakes at once instead of at its timeout.
        self._stop.set()
        rx, self._sock = self._sock, None
        if rx is not None:
            try:
                rx.close()
            except OSError:
                pass
        super().stop()
        self.bound_port = None

    def run(self, source: "ExternalSource", stop: threading.Event) -> None:
        rx = self._sock
        if rx is None:
            return
        while not stop.is_set():
            try:
                data, _addr = rx.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                if stop.is_set():
                    return                                 # closed by stop(): done
                raise
            try:
                messages = parse_osc(data)
            except ValueError:
                self.refused += 1
                continue
            source.feed_osc(messages, adapter=self.name)


# --- the external source --------------------------------------------------------------------


@dataclass(frozen=True)
class ExternalReading:
    keys: Tuple[RGBt, ...]
    level: Optional[float]
    via: str                         # the adapter
    at: float                        # the engine's clock when it arrived


class ExternalSource:
    """follow_external: the latest key colours and energy from the capture adapters.

    Fed from the adapters' threads (`feed_frame`, `feed_osc`), read by the
    engine on its own thread: each feed swaps in one immutable reading. Stamped
    with the engine's clock, so freshness is measured as the #72 link does."""

    def __init__(self, clock: Callable[[], float], adapters: Optional[Sequence[Adapter]] = None,
                 n: int = 3) -> None:
        self.clock = clock
        self.adapters: List[Adapter] = list(adapters) if adapters is not None else \
            [SpoutAdapter(), NdiAdapter(), ResolumeOscAdapter()]
        self.analyser = frame_palette.FrameAnalyser(n=n)
        self.osc = ResolumeOscState()
        self._lock = threading.Lock()
        self.frame_reading: Optional[ExternalReading] = None
        self.osc_reading: Optional[ExternalReading] = None
        self.active = False
        self.n = n

    def _now(self, now: Optional[float]) -> float:
        if now is not None:
            return float(now)
        try:
            return float(self.clock())
        except Exception:
            return 0.0

    # --- feeds (any thread) ---

    def feed_frame(self, frame: Any, now: Optional[float] = None, adapter: str = "frames") -> ExternalReading:
        t = self._now(now)
        with self._lock:
            got = self.analyser.update(frame, t)
            self.frame_reading = ExternalReading(keys=got.keys, level=got.level, via=adapter, at=t)
            for a in self.adapters:
                if a.name == adapter:
                    a.received += 1
                    a.last_at = t
            return self.frame_reading

    def feed_osc(self, messages: Sequence[Tuple[str, Sequence[Any]]], now: Optional[float] = None,
                 adapter: str = "resolume_osc") -> Optional[ExternalReading]:
        t = self._now(now)
        with self._lock:
            used = sum(1 for address, args in messages if self.osc.take(address, args, t))
            for a in self.adapters:
                if a.name == adapter:
                    a.received += len(messages)
                    if used:
                        a.last_at = t
            if used:
                self.osc_reading = ExternalReading(keys=self.osc.keys(self.n), level=None, via=adapter, at=t)
            return self.osc_reading

    # --- the engine ---

    def ensure(self, on: bool) -> None:
        """Start the adapters that can run when the colour source is follow_external; stop them otherwise."""
        if on and not self.active:
            self.active = True
            for a in self.adapters:
                try:
                    a.start(self)
                except Exception as e:
                    a.error = f"{type(e).__name__}: {str(e)[:160]}"
        elif not on and self.active:
            self.active = False
            for a in self.adapters:
                try:
                    a.stop()
                except Exception:
                    pass

    def _fresh(self, reading: Optional[ExternalReading], now: float) -> Optional[ExternalReading]:
        if reading is None:
            return None
        age = float(now) - reading.at
        return reading if -1.0 <= age <= STALE_S else None

    def fresh(self, now: float) -> Optional[ExternalReading]:
        """The reading to follow: fresh frames first (what is on screen), else fresh OSC colours."""
        frames = self._fresh(self.frame_reading, now)
        if frames is not None and frames.keys:
            return frames
        osc = self._fresh(self.osc_reading, now)
        if osc is not None and osc.keys:
            return osc
        return frames

    def follow_keys(self, now: float) -> Optional[Tuple[RGBt, ...]]:
        got = self.fresh(now)
        return got.keys if got is not None and got.keys else None

    def follow_level(self, now: float) -> Optional[float]:
        """The video's energy (fresh frames only; OSC colours carry none)."""
        got = self._fresh(self.frame_reading, now)
        return got.level if got is not None else None

    def status(self, now: float) -> Dict[str, Any]:
        got = self.fresh(now)
        level = self.follow_level(now)
        return {
            "active": self.active,
            "following": got is not None and bool(got.keys),
            "via": got.via if got is not None else None,
            "keys": [[int(round(c * 255)) for c in k] for k in got.keys] if got is not None else None,
            "level": level,
            "age_s": round(max(0.0, float(now) - got.at), 2) if got is not None else None,
            "adapters": [a.status(now) for a in self.adapters],
        }
