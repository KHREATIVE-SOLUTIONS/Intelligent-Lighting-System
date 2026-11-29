"""
MIDI Controller Busking (receive only)
======================================

A cheap USB pad controller (Akai APC mini, Novation Launchpad, Korg
nanoKONTROL) on the busking controls, so the operator can busk hands-on in a
booth. It only ever *receives*: no MIDI output is opened, so no pad lights
and nothing can be sent to the controller.

Three parts, as ``midi_clock``:

- ``Mapping`` and ``parse_mapping``: one control (channel, note or CC,
  number) bound to one action with its params. Saved in ``midi_busking.json``
  next to ``busking.json``.
- ``MidiBuskingMapper``: the pure core. ``feed(raw bytes, now)`` turns a
  message into a busking action, ``tick(now)`` does what needs time (debounce
  reconcile, grand master slew, saves, the blackout latch). No I/O, no clock
  reads, so a test can play a controller with fake messages.
- ``MidiBuskingInput``: the background thread. Opens the chosen input with
  mido and retries every 3 s if it is missing, or, when the MIDI clock reader
  already has the same device open, listens on that port instead. On Windows
  a MIDI input opens only once, so two readers of one port must share it.

Actions
-------
``grandmaster`` (a CC; 0-127 to 0-100 %, slewed), ``blackout`` and
``freeze`` (toggle on press), ``flash`` and ``strobe`` (held, optional
``group``), ``colour`` (press picks palette ``name``, optional ``group``),
``colour_clear`` and ``reset_all`` (on press).

A button can be a note or a CC: a nanoKONTROL's buttons send CC 127 when
pressed and CC 0 when let go, so a CC at 64 or above is "down". A note on
with velocity 0 is a note off (the APC mini and the Launchpad send that).
The grand master needs a fader or knob, so it takes CCs only.

Safety
------
- Held flash and strobe obey the busking dead-man: the thread refreshes the
  keepalive every 0.5 s only after checking the device is still in the port
  list. Unplugged, closed, or a dead thread: no refresh, and the hold lets
  go within two seconds. The strobe rate cap and the venue strobe switch are
  in the render step, which MIDI cannot get round.
- A pad that bounces (on, off, on inside 20 ms) toggles once. The final state
  of a control always lands, so a quick tap never leaves a flash stuck on.
- The grand master follows a fader through a slew (full travel in a quarter
  second), so a fader slammed from 0 to 127 fades over about 15 frames.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.services.audio import midi_clock
from app.services.effects.busking import BLACKOUT_FADE_S, palette_colour, _group_key

logger = logging.getLogger(__name__)

FILENAME = "midi_busking.json"

NOTE = "note"
CC = "cc"
TYPES = (NOTE, CC)

GRANDMASTER = "grandmaster"
BLACKOUT = "blackout"
FREEZE = "freeze"
FLASH = "flash"
STROBE = "strobe"
COLOUR = "colour"
COLOUR_CLEAR = "colour_clear"
RESET_ALL = "reset_all"

HOLD_ACTIONS = (FLASH, STROBE)
TOGGLE_ACTIONS = (BLACKOUT, FREEZE)
PRESS_ACTIONS = (COLOUR, COLOUR_CLEAR, RESET_ALL)
FADER_ACTIONS = (GRANDMASTER,)
ACTIONS = FADER_ACTIONS + TOGGLE_ACTIONS + HOLD_ACTIONS + PRESS_ACTIONS

ACTION_INFO: Tuple[Dict[str, Any], ...] = (
    {"action": GRANDMASTER, "label": "Grand master", "kind": "fader", "types": [CC]},
    {"action": BLACKOUT, "label": "Blackout", "kind": "toggle", "types": [NOTE, CC]},
    {"action": FREEZE, "label": "Freeze", "kind": "toggle", "types": [NOTE, CC]},
    {"action": FLASH, "label": "Flash", "kind": "hold", "types": [NOTE, CC]},
    {"action": STROBE, "label": "Strobe", "kind": "hold", "types": [NOTE, CC]},
    {"action": COLOUR, "label": "Colour", "kind": "press", "types": [NOTE, CC]},
    {"action": COLOUR_CLEAR, "label": "Clear colour", "kind": "press", "types": [NOTE, CC]},
    {"action": RESET_ALL, "label": "Reset all", "kind": "press", "types": [NOTE, CC]},
)

# Two edges of one control closer than this are contact bounce.
DEBOUNCE_S = 0.020
# Well inside the busking dead-man (2 s).
KEEPALIVE_S = 0.5
# Grand master slew: full travel takes this long.
GM_FULL_TRAVEL_S = 0.25
# A learn nobody finishes stops waiting.
LEARN_TIMEOUT_S = 30.0
# A CC at or over this is a button held down.
CC_BUTTON_ON = 64
# How often the thread wakes when nothing is moving.
IDLE_WAIT_S = 0.25
# ... and while a fader slew or a debounce reconcile is in progress.
BUSY_WAIT_S = 0.01


# ---------------------------------------------------------------------------
# Mappings
# ---------------------------------------------------------------------------

@dataclass
class Mapping:
    """One control bound to one action. ``channel`` is 1-16, as printed on
    controllers and in their editors."""
    channel: int
    type: str
    number: int
    action: str
    params: Dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> Tuple[int, str, int]:
        return (self.channel, self.type, self.number)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "channel": self.channel, "type": self.type, "number": self.number,
            "action": self.action, "params": dict(self.params),
        }


def _int_in(value: Any, low: int, high: int, what: str) -> int:
    if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
        raise ValueError(f"{what} must be a whole number")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be a whole number")
    if not low <= number <= high:
        raise ValueError(f"{what} must be between {low} and {high}")
    return number


def clean_params(action: str, params: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The params an action keeps, checked. Unknown keys are dropped."""
    params = dict(params or {})
    out: Dict[str, Any] = {}
    if action in HOLD_ACTIONS or action == COLOUR:
        group = _group_key(params.get("group"))
        if group is not None:
            out["group"] = group
    if action == COLOUR:
        name = str(params.get("name") or "").strip().lower()
        if palette_colour(name) is None:
            raise ValueError(f"colour needs a palette name, not {params.get('name')!r}")
        out["name"] = name
    return out


def parse_mapping(raw: Any) -> Mapping:
    """A mapping from its saved or posted form. Raises ValueError if it is not one."""
    if not isinstance(raw, dict):
        raise ValueError("a mapping is an object")
    action = str(raw.get("action") or "").strip().lower()
    if action not in ACTIONS:
        raise ValueError(f"unknown action {raw.get('action')!r}")
    kind = str(raw.get("type") or "").strip().lower()
    if kind not in TYPES:
        raise ValueError("type must be 'note' or 'cc'")
    if action in FADER_ACTIONS and kind != CC:
        raise ValueError("the grand master needs a fader or knob (a CC)")
    channel = _int_in(raw.get("channel"), 1, 16, "channel")
    number = _int_in(raw.get("number"), 0, 127, "number")
    return Mapping(channel, kind, number, action, clean_params(action, raw.get("params")))


@dataclass
class Message:
    """A note or CC, decoded. ``on`` is whether a button is down."""
    channel: int
    type: str
    number: int
    value: int
    on: bool

    @property
    def key(self) -> Tuple[int, str, int]:
        return (self.channel, self.type, self.number)


def decode(raw) -> Optional[Message]:
    """A note on, note off or CC from raw MIDI bytes, or None for anything else.

    Realtime bytes (clock ticks, 0xF8 and up), system messages and every other
    channel message are not busking: they never light the activity dot and
    never bind in learn.
    """
    if not raw:
        return None
    status = int(raw[0])
    if status >= 0xF0 or status < 0x80 or len(raw) < 3:
        return None
    kind, channel = status & 0xF0, (status & 0x0F) + 1
    number, value = int(raw[1]) & 0x7F, int(raw[2]) & 0x7F
    if kind == 0x90:
        return Message(channel, NOTE, number, value, value > 0)
    if kind == 0x80:
        return Message(channel, NOTE, number, value, False)
    if kind == 0xB0:
        return Message(channel, CC, number, value, value >= CC_BUTTON_ON)
    return None


# ---------------------------------------------------------------------------
# Saved settings
# ---------------------------------------------------------------------------

def settings_path(data_dir: Optional[Path] = None) -> Path:
    if data_dir is None:
        from app.core.config import settings

        data_dir = settings.data_dir
    return Path(data_dir) / FILENAME


def load_settings(data_dir: Optional[Path] = None) -> Dict[str, Any]:
    """``{enabled, port, mappings}``. Missing or unreadable is off and empty;
    a bad mapping is skipped, never an error."""
    out: Dict[str, Any] = {"enabled": False, "port": None, "mappings": []}
    try:
        raw = json.loads(settings_path(data_dir).read_text())
    except FileNotFoundError:
        return out
    except Exception as e:
        logger.warning("Ignoring unreadable MIDI busking settings: %s", e)
        return out
    if not isinstance(raw, dict):
        return out
    out["enabled"] = raw.get("enabled") is True
    port = raw.get("port")
    out["port"] = port.strip() or None if isinstance(port, str) else None
    seen = set()
    for item in raw.get("mappings") or []:
        try:
            mapping = parse_mapping(item)
        except ValueError as e:
            logger.warning("Skipping a saved MIDI mapping: %s", e)
            continue
        if mapping.key not in seen:
            seen.add(mapping.key)
            out["mappings"].append(mapping)
    return out


def save_settings(enabled: bool, port: Optional[str], mappings: List[Mapping],
                  data_dir: Optional[Path] = None) -> None:
    """Best effort, atomic: a read-only disk must not stop the show."""
    record = {
        "enabled": bool(enabled),
        "port": port or None,
        "mappings": [m.to_dict() for m in mappings],
    }
    path = settings_path(data_dir)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, indent=1))
        os.replace(tmp, path)
    except Exception as e:
        logger.warning("Could not save MIDI busking settings to %s: %s", path, e)


# ---------------------------------------------------------------------------
# The mapper
# ---------------------------------------------------------------------------

@dataclass
class _Edge:
    """One button's debounce state."""
    raw: bool = False        # what the controller last said
    accepted: bool = False   # what was acted on
    at: float = -1e9         # when the last accepted edge was


def _direct(fn: Callable[[], Any]) -> None:
    fn()


def loop_dispatch(loop) -> Callable[[Callable[[], Any]], None]:
    """Run engine calls on the asyncio loop, beside the engine loop and the API."""
    def dispatch(fn: Callable[[], Any]) -> None:
        def safe():
            try:
                fn()
            except Exception:
                logger.exception("A MIDI busking action failed")
        try:
            loop.call_soon_threadsafe(safe)
        except RuntimeError:  # the loop is closed: shutting down
            pass
    return dispatch


class MidiBuskingMapper:
    """Turns notes and CCs into busking actions. Pure: time is an argument.

    ``engine`` returns the effects engine (or None, and actions are dropped).
    ``dispatch`` runs an engine call where it is safe to run: the app hands
    in one that puts it on the event loop, beside the engine loop and the
    API; tests run it directly. Flash and strobe press, release and keepalive
    go straight to the busking state, which has its own lock, so a stalled
    event loop can delay a blackout but never keep a flash held.
    """

    def __init__(
        self,
        engine: Callable[[], Any],
        mappings: Optional[List[Mapping]] = None,
        dispatch: Optional[Callable[[Callable[[], Any]], None]] = None,
        on_mappings_changed: Optional[Callable[[], None]] = None,
        save_grand_master: Optional[Callable[[float], None]] = None,
    ):
        self._engine = engine
        self.dispatch = dispatch or _direct
        self._on_mappings_changed = on_mappings_changed
        self._save_gm = save_grand_master
        self._lock = threading.RLock()
        self._mappings: Dict[Tuple[int, str, int], Mapping] = {}
        for m in mappings or []:
            self._mappings[m.key] = m
        self._edges: Dict[Tuple[int, str, int], _Edge] = {}
        self._held: Dict[str, Tuple[int, str, int]] = {}
        self._learn: Optional[Dict[str, Any]] = None
        self._learned: Optional[Dict[str, Any]] = None
        self._gm_target: Optional[float] = None
        self._gm_last_t: Optional[float] = None
        self._gm_level = 1.0
        self._gm_save: Optional[float] = None
        self._latch_at: Optional[float] = None
        self._mappings_dirty = False
        self.messages = 0
        self.last_at: Optional[float] = None
        self.last: Optional[Dict[str, Any]] = None
        self.ignored = 0

    # --- mappings --------------------------------------------------------

    @property
    def mappings(self) -> List[Mapping]:
        with self._lock:
            return sorted(self._mappings.values(), key=lambda m: (m.channel, m.type, m.number))

    def set_mappings(self, mappings: List[Mapping]) -> None:
        with self._lock:
            self.release_holds()
            self._mappings = {m.key: m for m in mappings}
            self._edges.clear()

    def bind(self, mapping: Mapping) -> None:
        """Bind a control, replacing whatever it did before."""
        with self._lock:
            old = self._mappings.get(mapping.key)
            if old is not None:
                self._forget_control(mapping.key)
            self._mappings[mapping.key] = mapping

    def unbind(self, channel: int, kind: str, number: int) -> bool:
        key = (int(channel), str(kind), int(number))
        with self._lock:
            if key not in self._mappings:
                return False
            self._forget_control(key)
            del self._mappings[key]
            self._edges.pop(key, None)
            return True

    def _forget_control(self, key) -> None:
        """A control is being rebound or removed: let go of what it holds."""
        for kind, held_key in list(self._held.items()):
            if held_key == key:
                self._release(kind)

    # --- learn -----------------------------------------------------------

    def start_learn(self, action: str, params: Optional[Dict[str, Any]], now: float) -> Dict[str, Any]:
        """Wait for the next note or CC and bind it to ``action``. Checks the params."""
        action = str(action or "").strip().lower()
        if action not in ACTIONS:
            raise ValueError(f"unknown action {action!r}")
        clean = clean_params(action, params)
        with self._lock:
            self._learn = {"action": action, "params": clean, "started_at": now}
            self._learned = None
            return self.learn_status(now)

    def cancel_learn(self) -> None:
        with self._lock:
            self._learn = None

    def learn_status(self, now: float) -> Dict[str, Any]:
        with self._lock:
            self._expire_learn(now)
            learn = self._learn
            return {
                "learning": learn is not None,
                "action": learn["action"] if learn else None,
                "params": dict(learn["params"]) if learn else None,
                "waiting_s": round(now - learn["started_at"], 1) if learn else None,
                "timeout_s": LEARN_TIMEOUT_S,
                "learned": dict(self._learned) if self._learned else None,
            }

    def _expire_learn(self, now: float) -> None:
        if self._learn is not None and now - self._learn["started_at"] > LEARN_TIMEOUT_S:
            self._learn = None

    def _try_learn(self, msg: Message, now: float) -> bool:
        """True when the message was taken by learn (and must not act).

        A message that cannot bind goes on to do what it normally does: a
        release while a learn waits must still let go of a held flash, and a
        blackout pad must still work while the grand master learn waits.
        """
        self._expire_learn(now)
        learn = self._learn
        if learn is None:
            return False
        if msg.type == NOTE and not msg.on:
            return False  # the release of something: wait for a press
        if learn["action"] in FADER_ACTIONS and msg.type != CC:
            return False  # a pad cannot be a fader: wait for one
        if msg.type == CC and learn["action"] not in FADER_ACTIONS and not msg.on:
            return False  # a CC button's release, or a fader at the bottom
        mapping = Mapping(msg.channel, msg.type, msg.number, learn["action"], dict(learn["params"]))
        self.bind(mapping)
        self._learn = None
        self._learned = mapping.to_dict()
        self._mappings_dirty = True
        # The learned press is not an action, and its release must not be one.
        self._edges[msg.key] = _Edge(raw=msg.on, accepted=msg.on, at=now)
        return True

    # --- intake ----------------------------------------------------------

    def feed(self, raw, now: float) -> bool:
        """One MIDI message from the controller. True when it was a note or CC.

        Runs on the MIDI callback thread: no disk, no waiting.
        """
        msg = decode(raw)
        if msg is None:
            return False
        with self._lock:
            self.messages += 1
            self.last_at = now
            self.last = {"channel": msg.channel, "type": msg.type, "number": msg.number, "value": msg.value}
            if self._try_learn(msg, now):
                return True
            mapping = self._mappings.get(msg.key)
            if mapping is None:
                self.ignored += 1
                return True
            if mapping.action in FADER_ACTIONS:
                if msg.type == CC:
                    self._gm_target = msg.value / 127.0
                return True
            edge = self._edges.get(msg.key)
            if edge is None:
                edge = self._edges[msg.key] = _Edge()
            edge.raw = msg.on
            if msg.on == edge.accepted:
                return True  # a repeat (two note ons), or a bounce that settled
            if now - edge.at < DEBOUNCE_S:
                return True  # bounce: tick() lands the final state
            self._accept(mapping, edge, msg.on, now)
            return True

    def _accept(self, mapping: Mapping, edge: _Edge, on: bool, now: float) -> None:
        edge.accepted, edge.at = on, now
        try:
            self._fire(mapping, on, now)
        except Exception:
            logger.exception("MIDI busking action %s failed", mapping.action)

    def _fire(self, mapping: Mapping, on: bool, now: float) -> None:
        action = mapping.action
        engine = self._engine()
        if engine is None:
            return
        if action in HOLD_ACTIONS:
            if on:
                engine.busking.press(action, mapping.params.get("group"), now=now)
                self._held[action] = mapping.key
            elif self._held.get(action) == mapping.key:
                self._release(action)
            return
        if not on:
            return  # every other action happens on the press
        if action == BLACKOUT:
            def toggle_blackout():
                active = bool(engine.busking.blackout or engine.blackout_active)
                engine.busking_blackout(not active)
            self.dispatch(toggle_blackout)
            # The engine loop lands the latch when the fade is down; make
            # sure it does even if that loop is not ticking.
            self._latch_at = now + BLACKOUT_FADE_S + 0.02
        elif action == FREEZE:
            self.dispatch(lambda: engine.busking_freeze(not engine.busking.frozen))
        elif action == COLOUR:
            levels = palette_colour(mapping.params.get("name", ""))
            if levels is not None:
                group, name = mapping.params.get("group"), mapping.params.get("name")
                self.dispatch(lambda: engine.busking.set_colour(levels, group=group, name=name))
        elif action == COLOUR_CLEAR:
            self.dispatch(lambda: engine.busking.set_colour(None))
        elif action == RESET_ALL:
            self._held.clear()
            self.dispatch(engine.busking.reset_overrides)

    # --- holds -----------------------------------------------------------

    @property
    def holding(self) -> bool:
        return bool(self._held)

    def held(self) -> Dict[str, bool]:
        with self._lock:
            return {kind: kind in self._held for kind in HOLD_ACTIONS}

    def _release(self, kind: str) -> None:
        self._held.pop(kind, None)
        engine = self._engine()
        if engine is not None:
            engine.busking.release(kind)

    def release_holds(self) -> None:
        """Let go of everything MIDI holds: disabled, unplugged, stopping."""
        with self._lock:
            for kind in list(self._held):
                try:
                    self._release(kind)
                except Exception:
                    logger.exception("Could not release a MIDI %s", kind)

    def refresh_holds(self, now: float, device_present: bool) -> None:
        """The dead-man refresh, every ``KEEPALIVE_S`` while something is held.

        Only with the device still there. A hold that already let go (timed
        out, released on the panel, reset) is forgotten, never pressed again.
        """
        with self._lock:
            if not self._held:
                return
            if not device_present:
                self.release_holds()
                return
            engine = self._engine()
            if engine is None:
                self._held.clear()
                return
            for kind in list(self._held):
                if not engine.busking.keepalive(kind, now=now):
                    self._held.pop(kind, None)

    # --- time ------------------------------------------------------------

    def tick(self, now: float) -> float:
        """What needs time. Runs on the MIDI thread. Returns how soon to call again."""
        busy = False
        save_mappings = False
        gm_to_save: Optional[float] = None
        latch = False
        with self._lock:
            self._expire_learn(now)
            # Debounce: a control whose final state was bounced away lands now.
            for key, edge in self._edges.items():
                if edge.raw != edge.accepted:
                    if now - edge.at >= DEBOUNCE_S:
                        mapping = self._mappings.get(key)
                        if mapping is not None:
                            self._accept(mapping, edge, edge.raw, now)
                        else:
                            edge.accepted = edge.raw
                    else:
                        busy = True
            busy = self._slew(now) or busy
            if self._gm_target is None and self._gm_save is not None:
                gm_to_save, self._gm_save = self._gm_save, None
            if self._mappings_dirty:
                self._mappings_dirty, save_mappings = False, True
            if self._latch_at is not None and now >= self._latch_at:
                self._latch_at, latch = None, True
        engine = self._engine()
        if latch and engine is not None:
            self.dispatch(engine.busked_states)
        if gm_to_save is not None and self._save_gm is not None:
            # On the event loop, as the panel's saves: one writer of busking.json.
            save, level = self._save_gm, gm_to_save
            self.dispatch(lambda: save(level))
        if save_mappings and self._on_mappings_changed is not None:
            self._on_mappings_changed()
        return BUSY_WAIT_S if busy else IDLE_WAIT_S

    def _slew(self, now: float) -> bool:
        """Move the grand master towards the fader. True while still moving."""
        target = self._gm_target
        if target is None:
            self._gm_last_t = None
            return False
        engine = self._engine()
        if engine is None:
            self._gm_target = None
            return False
        last = self._gm_last_t
        self._gm_last_t = now
        # The first step after a fader move is a small one: there is no
        # elapsed time to move by yet. After a pause, one frame's worth.
        dt = BUSY_WAIT_S if last is None else max(0.0, min(now - last, 0.05))
        # Start from where the room is; after that from the last level sent,
        # which a dispatched call may not have landed yet.
        current = float(engine.grand_master) if last is None else self._gm_level
        step = dt / GM_FULL_TRAVEL_S
        diff = target - current
        if abs(diff) <= step:
            level, done = target, True
        else:
            level, done = current + (step if diff > 0 else -step), False
        self._gm_level = level
        self.dispatch(lambda: engine.set_grand_master(level))
        if done:
            self._gm_target = None
            self._gm_last_t = None
            self._gm_save = level
        return not done

    @property
    def grand_master_target(self) -> Optional[float]:
        return self._gm_target

    # --- readout ---------------------------------------------------------

    def activity(self, now: float) -> Dict[str, Any]:
        with self._lock:
            return {
                "messages": self.messages,
                "unmapped": self.ignored,
                "last_age_ms": int(round((now - self.last_at) * 1000)) if self.last_at is not None else None,
                "last": dict(self.last) if self.last else None,
            }


# ---------------------------------------------------------------------------
# The input thread
# ---------------------------------------------------------------------------

class MidiBuskingInput:
    """Listens to one MIDI input on a background thread and feeds the mapper.

    Receive only. When ``shared()`` returns the MIDI clock reader and it is on
    the same device, this listens on its port instead of opening a second
    one, and hands the port back the moment the clock reader goes. A missing
    port never raises: it retries every ``retry_s`` seconds.
    """

    def __init__(
        self,
        mapper: MidiBuskingMapper,
        port: str,
        shared: Callable[[], Any] = lambda: None,
        retry_s: float = 3.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.mapper = mapper
        self.port = port
        self.retry_s = retry_s
        self._shared = shared
        self._clock = clock
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._input = None
        self._tapped = None  # the clock reader we listen on, if any
        self._next_try = -1e9
        self._last_keepalive = -1e9
        self.opened_name: Optional[str] = None
        self.error: Optional[str] = None if midi_clock.mido is not None else midi_clock.MIDO_MISSING

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def shared_with_clock(self) -> bool:
        return self._tapped is not None

    @property
    def connected(self) -> bool:
        if self._tapped is not None:
            return bool(getattr(self._tapped, "connected", False))
        return self._input is not None

    def start(self) -> bool:
        if midi_clock.mido is None:
            self.error = midi_clock.MIDO_MISSING
            return False
        if self.running:
            return True
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="midi-busking-in", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        self._detach()
        self._close()
        self.mapper.release_holds()

    # --- messages --------------------------------------------------------

    def _on_message(self, msg, now: Optional[float] = None) -> None:
        now = self._clock() if now is None else now
        try:
            taken = self.mapper.feed(msg.bytes(), now)
        except Exception:  # a bad message must never stop the input
            logger.debug("Ignoring a MIDI busking message that failed", exc_info=True)
            return
        if taken:  # not for every clock tick on a shared port
            self._wake.set()

    def _tap(self, msg, now: float) -> None:
        self._on_message(msg, now)

    # --- the port --------------------------------------------------------

    def _share_target(self):
        clock_in = self._shared()
        if clock_in is None or not getattr(clock_in, "running", False):
            return None
        port = getattr(clock_in, "port", None)
        if not port or midi_clock.match_port(self.port, [port]) is None:
            return None
        return clock_in

    def _detach(self) -> None:
        tapped, self._tapped = self._tapped, None
        if tapped is not None:
            try:
                tapped.remove_tap(self._tap)
            except Exception:
                pass

    def _reconcile(self, now: float) -> None:
        """Share the clock reader's port, or own one."""
        target = self._share_target()
        if target is not None:
            if self._tapped is not target:
                self._detach()
                self._close()
                target.add_tap(self._tap)
                self._tapped = target
                self.opened_name = getattr(target, "opened_name", None) or target.port
                logger.info("MIDI busking: sharing the MIDI clock input '%s'", target.port)
            self.error = None if target.connected else getattr(target, "error", None)
            return
        if self._tapped is not None:
            self._detach()
            self._next_try = -1e9  # open our own straight away
        if now < self._next_try:
            return
        self._next_try = now + self.retry_s
        if self._input is None:
            self._open()
        else:
            self._check()

    def _open(self) -> None:
        names, error = midi_clock.list_input_ports(self._clock(), fresh=True)
        if error:
            self.error = error
            return
        name = midi_clock.match_port(self.port, names)
        if name is None:
            self.error = f"MIDI input '{self.port}' not found"
            return
        try:
            self._input = midi_clock.mido.open_input(name, callback=self._on_message)
        except Exception as e:
            self._input = None
            self.error = f"Could not open MIDI input '{name}': {e}"
            logger.info("MIDI busking: %s", self.error)
            return
        self.opened_name = name
        self.error = None
        logger.info("MIDI busking: listening on '%s' (receive only)", name)

    def _present(self) -> bool:
        """Whether the device is still plugged in: its name is in the port list."""
        if not self.connected:
            return False
        names, error = midi_clock.list_input_ports(self._clock(), fresh=True)
        if error is not None:
            return False
        return midi_clock.match_port(self.opened_name or self.port, names) is not None

    def _check(self) -> None:
        if not self._present():
            self._close()
            self.mapper.release_holds()
            self.error = f"MIDI input '{self.port}' was unplugged; retrying"
            logger.info("MIDI busking: %s", self.error)

    def _close(self) -> None:
        port, self._input = self._input, None
        if port is not None:
            try:
                port.close()
            except Exception:
                pass

    # --- the thread ------------------------------------------------------

    def step(self, now: float) -> float:
        """One pass of the thread's loop. Returns how long to wait."""
        wait = IDLE_WAIT_S
        try:
            self._reconcile(now)
            if self.mapper.holding and now - self._last_keepalive >= KEEPALIVE_S:
                self._last_keepalive = now
                self.mapper.refresh_holds(now, self._present())
            wait = self.mapper.tick(now)
        except Exception as e:  # never let the thread die
            logger.exception("MIDI busking input error")
            self.error = f"MIDI input error: {e}"
            self._close()
            self.mapper.release_holds()
        if self.mapper.holding:
            wait = min(wait, KEEPALIVE_S)
        return wait

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                wait = self.step(self._clock())
                self._wake.wait(wait)
                self._wake.clear()
        finally:
            # However the thread ends, nothing it pressed stays held.
            self.mapper.release_holds()


# ---------------------------------------------------------------------------
# The service the API and main.py use
# ---------------------------------------------------------------------------

class MidiBusking:
    """Settings, the mapper and the input thread, together."""

    def __init__(
        self,
        engine: Callable[[], Any],
        shared: Callable[[], Any] = lambda: None,
        dispatch: Optional[Callable[[Callable[[], Any]], None]] = None,
        data_dir: Optional[Path] = None,
        clock: Callable[[], float] = time.monotonic,
        retry_s: float = 3.0,
        autostart: bool = True,
    ):
        from app.services.effects.busking_settings import save_grand_master

        self._data_dir = data_dir
        self._shared = shared
        self._clock = clock
        self._retry_s = retry_s
        self._lock = threading.RLock()
        saved = load_settings(data_dir)
        self.enabled: bool = saved["enabled"]
        self.port: Optional[str] = saved["port"]
        self.mapper = MidiBuskingMapper(
            engine,
            mappings=saved["mappings"],
            dispatch=dispatch,
            on_mappings_changed=self.save,
            save_grand_master=lambda level: save_grand_master(level),
        )
        self.input: Optional[MidiBuskingInput] = None
        if autostart:
            self._apply()

    def now(self) -> float:
        return float(self._clock())

    def save(self) -> None:
        save_settings(self.enabled, self.port, self.mapper.mappings, self._data_dir)

    def configure(self, port: Any = ..., enabled: Optional[bool] = None,
                  mappings: Optional[List[Mapping]] = None) -> None:
        """Change the port (None for none), the enabled switch, or every mapping."""
        with self._lock:
            if port is not ...:
                cleaned = str(port).strip() if port is not None else ""
                self.port = cleaned or None
            if enabled is not None:
                self.enabled = bool(enabled)
            if mappings is not None:
                self.mapper.set_mappings(mappings)
            self._apply()
            self.save()

    def _apply(self) -> None:
        want = self.enabled and bool(self.port)
        current = self.input
        if current is not None and (not want or current.port != self.port):
            current.stop()  # releases anything it held
            self.input = None
        if want and self.input is None:
            self.input = MidiBuskingInput(
                self.mapper, self.port, shared=self._shared,
                retry_s=self._retry_s, clock=self._clock)
            self.input.start()  # never raises; retries on its own thread

    def stop(self) -> None:
        with self._lock:
            if self.input is not None:
                self.input.stop()
                self.input = None
            self.mapper.release_holds()

    def delete(self, channel: int, kind: str, number: int) -> bool:
        with self._lock:
            gone = self.mapper.unbind(channel, kind, number)
            if gone:
                self.save()
            return gone

    def status(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = self.now() if now is None else now
        ports, ports_error = midi_clock.list_input_ports()
        available = midi_clock.mido is not None
        inp = self.input
        error = inp.error if inp is not None else None
        if not available:
            error = midi_clock.MIDO_MISSING
        return {
            "available": available,
            "receive_only": True,
            "ports": ports,
            "ports_error": ports_error,
            "port": self.port,
            "enabled": self.enabled,
            "listening": bool(inp is not None and inp.running),
            "connected": bool(inp is not None and inp.connected),
            "shared_with_clock": bool(inp is not None and inp.shared_with_clock),
            "opened": inp.opened_name if inp is not None else None,
            "error": error,
            "mappings": [m.to_dict() for m in self.mapper.mappings],
            "learn": self.mapper.learn_status(now),
            "activity": self.mapper.activity(now),
            "held": self.mapper.held(),
            "actions": [dict(a) for a in ACTION_INFO],
            "debounce_ms": int(DEBOUNCE_S * 1000),
        }
