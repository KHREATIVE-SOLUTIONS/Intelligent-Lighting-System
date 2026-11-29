"""
MIDI Clock Beat Source (receive only)
=====================================

DJ mixers (Pioneer DJM, Allen & Heath Xone, Rane), DJ software (rekordbox,
Serato, Traktor) and drum machines can send MIDI clock over USB MIDI. It is
the booth tempo when there is no Pro DJ Link network.

MIDI clock is a stream of one-byte realtime messages:

- 0xF8 Timing Clock: 24 per quarter note (one beat in 4/4).
- 0xFA Start: play from the top. The next tick is beat 1 of bar 1.
- 0xFB Continue: play on from the Song Position Pointer.
- 0xFC Stop: hold. Ticks often keep coming (so the tempo stays known), but
  the song does not move.
- 0xF2 Song Position Pointer (two data bytes, LSB first): where Continue
  resumes, in 16th notes (6 ticks each).

Many mixers send ticks with no Start at all. Ticks alone count as running;
only an explicit Stop holds the source until Start or Continue.

`MidiClockSource` is the pure core: feed it (status byte, timestamp) and read
a `LinkSnapshot`, the same shape the Pro DJ Link source gives, so the beat
selector and the engine's phase lock treat both alike. Tempo comes from a
least-squares fit of tick times over the last four beats, with outlier
rejection for USB jitter, and is re-fitted from scratch when the tempo
clearly changes. Every 24th tick is a beat, folded into the shared
`BeatGrid`.

`MidiClockInput` opens one MIDI *input* port with mido on a background thread
and feeds the source. It never opens an output, so it can never send MIDI.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from typing import Callable, List, Optional, Tuple

from app.services.audio.beat_grid import BeatGrid
from app.services.audio.prodjlink import LinkSnapshot

logger = logging.getLogger(__name__)

try:  # optional: the rest of the system runs without MIDI
    import mido  # type: ignore
except Exception:  # ImportError, or a broken backend
    mido = None

MIDO_MISSING = (
    "MIDI clock needs the mido and python-rtmidi packages "
    "(pip install mido python-rtmidi)"
)

CLOCK = 0xF8
START = 0xFA
CONTINUE = 0xFB
STOP = 0xFC
SONG_POSITION = 0xF2
MESSAGES = (CLOCK, START, CONTINUE, STOP, SONG_POSITION)

TICKS_PER_BEAT = 24
TICKS_PER_SIXTEENTH = 6
BEATS_PER_BAR = 4  # 4/4 assumed
MIN_BPM = 60.0
MAX_BPM = 200.0
# No tick for this long: the clock is gone (cable, software closed).
STALE_S = 1.0

# Tempo fit over the last four beats of ticks.
_WINDOW_TICKS = 4 * TICKS_PER_BEAT
_MIN_FIT_TICKS = 6
# A gap this long between ticks is a pause, not a slow tick (a tick at 60 BPM
# is 42 ms): the fit starts again.
_GAP_S = 0.25
# A real tempo change: the last beat's worth of ticks runs this much faster or
# slower than the fit. Jitter of a few ms moves a beat-long span by about 1 %.
_CHANGE_SPAN = TICKS_PER_BEAT
_CHANGE_RATIO = 0.03
# After a change the fit keeps only this many ticks, all of the new tempo.
_KEEP_AFTER_CHANGE = 6
# Outlier rejection: a tick further than this many robust sigmas from the fit
# (and at least _OUTLIER_FLOOR_S) is a USB hiccup and is left out of the fit.
# It is still counted: phase never drifts by a dropped tick.
_OUTLIER_SIGMAS = 4.0
_OUTLIER_FLOOR_S = 0.003

_KEY = "midi"

PLAYING = "playing"
STOPPED = "stopped"
FREE = "free"  # ticks with no Start or Stop heard: a free-running clock


def _fit(points) -> Optional[Tuple[float, float]]:
    """Least-squares line t = a + b * index, or None if degenerate."""
    n = len(points)
    if n < 2:
        return None
    mx = sum(p[0] for p in points) / n
    my = sum(p[1] for p in points) / n
    sxx = sum((p[0] - mx) ** 2 for p in points)
    if sxx <= 0:
        return None
    b = sum((p[0] - mx) * (p[1] - my) for p in points) / sxx
    return my - b * mx, b


def _robust_fit(points) -> Optional[Tuple[float, float]]:
    line = _fit(points)
    if line is None or len(points) < 8:
        return line
    a, b = line
    res = [p[1] - (a + b * p[0]) for p in points]
    mad = sorted(abs(r) for r in res)[len(res) // 2]
    limit = max(_OUTLIER_SIGMAS * 1.4826 * mad, _OUTLIER_FLOOR_S)
    kept = [p for p, r in zip(points, res) if abs(r) <= limit]
    if len(kept) == len(points) or len(kept) < _MIN_FIT_TICKS:
        return line
    return _fit(kept) or line


class MidiClockSource:
    """Tempo, bar position and beat grid from a stream of MIDI clock bytes.

    Pure: no I/O, no clock reads. Every method takes the time as an argument
    (seconds, monotonic), so a test can feed a synthetic stream. Thread safe:
    the MIDI thread feeds it while the audio thread reads snapshots.
    """

    def __init__(self, stale_s: float = STALE_S):
        self.stale_s = stale_s
        self._lock = threading.Lock()
        self._grid = BeatGrid()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._ticks: deque = deque(maxlen=_WINDOW_TICKS)  # (index, time)
            self._index = 0
            self._last_tick_t: Optional[float] = None
            self._line: Optional[Tuple[float, float]] = None
            self._tempo_jump = False
            self.transport = FREE
            self._pos: Optional[int] = None  # song position of the next tick
            self._beat_count = -1  # running; count % 4 == beat_in_bar - 1
            self._beat_in_bar: Optional[int] = None
            self._last_beat_t: Optional[float] = None  # raw arrival
            self._last_beat_fit_t: Optional[float] = None  # on the fitted line
            self._received = 0
            self._ignored = 0

    # --- intake -----------------------------------------------------------

    def feed(self, status: int, now: float, data: bytes = b"") -> bool:
        """One MIDI message. True when it is part of the clock."""
        with self._lock:
            if status == CLOCK:
                self._tick(now)
            elif status == START:
                self.transport = PLAYING
                self._pos = 0
                self._grid.forget()  # beat 1 from here: a fresh grid
            elif status == CONTINUE:
                self.transport = PLAYING
                if self._pos is None:
                    self._pos = 0
            elif status == STOP:
                self.transport = STOPPED
                self._grid.forget()
            elif status == SONG_POSITION:
                if len(data) < 2:
                    self._ignored += 1
                    return False
                sixteenths = (data[0] & 0x7F) | ((data[1] & 0x7F) << 7)
                self._pos = sixteenths * TICKS_PER_SIXTEENTH
            else:
                self._ignored += 1
                return False
            self._received += 1
            return True

    def _tick(self, now: float) -> None:
        if self._last_tick_t is not None and now - self._last_tick_t > _GAP_S:
            self._ticks.clear()
            self._line = None
        self._last_tick_t = now
        self._ticks.append((self._index, now))
        self._index += 1
        self._refit()

        if self.transport == STOPPED:
            return  # the tempo is still measured, but the song holds
        pos = 0 if self._pos is None else self._pos
        self._pos = pos + 1
        if pos % TICKS_PER_BEAT != 0:
            return
        beat_in_bar = (pos // TICKS_PER_BEAT) % BEATS_PER_BAR + 1
        # Next count with this bar position, never backwards (as Pro DJ Link).
        nxt = self._beat_count + 1
        nxt += (beat_in_bar - 1 - nxt) % BEATS_PER_BAR
        self._beat_count = nxt
        self._beat_in_bar = beat_in_bar
        self._last_beat_t = now
        if self._line is not None:
            a, b = self._line
            beat_t = a + b * (self._index - 1)
            self._last_beat_fit_t = beat_t
            period = b * TICKS_PER_BEAT
            if 60.0 / MAX_BPM * 0.97 <= period <= 60.0 / MIN_BPM * 1.03:
                self._grid.update(_KEY, nxt, beat_t, period, self._tempo_jump)
                self._tempo_jump = False
        else:
            self._last_beat_fit_t = now

    def _refit(self) -> None:
        ticks = self._ticks
        if self._line is not None and len(ticks) > _CHANGE_SPAN:
            span = (ticks[-1][1] - ticks[-1 - _CHANGE_SPAN][1]) / _CHANGE_SPAN
            if abs(span / self._line[1] - 1.0) > _CHANGE_RATIO:
                # A real tempo change: fit only what came after it.
                for _ in range(len(ticks) - _KEEP_AFTER_CHANGE):
                    ticks.popleft()
                self._tempo_jump = True
        if len(ticks) < _MIN_FIT_TICKS:
            self._line = None
            return
        line = _robust_fit(list(ticks))
        if line is not None and line[1] > 0:
            self._line = line

    # --- readout ----------------------------------------------------------

    def _fresh(self, now: float) -> bool:
        # A tick can be stamped on the MIDI thread just after the reader took
        # `now`; that is a fresh tick, not a clock from the future.
        return self._last_tick_t is not None and -0.5 <= now - self._last_tick_t <= self.stale_s

    def _bpm(self) -> Optional[float]:
        if self._line is None:
            return None
        return 60.0 / (self._line[1] * TICKS_PER_BEAT)

    def bpm(self, now: float) -> Optional[float]:
        """The clock's tempo, or None with no ticks in the last second."""
        with self._lock:
            return self._bpm() if self._fresh(now) else None

    def snapshot(self, now: float) -> LinkSnapshot:
        with self._lock:
            fresh = self._fresh(now)
            bpm = self._bpm() if fresh else None
            in_range = bpm is not None and MIN_BPM * 0.99 <= bpm <= MAX_BPM * 1.01
            active = (
                fresh and self.transport != STOPPED and in_range and self._beat_count >= 0
            )
            locked = active and self._grid.holds(_KEY, self._last_beat_fit_t, now)
            return LinkSnapshot(
                active=active,
                device=None,
                bpm=bpm if active else None,
                beat_in_bar=self._beat_in_bar if active else None,
                beat_count=self._beat_count,
                last_beat_t=self._last_beat_t,
                phase_locked=bool(locked),
                phase_position=self._grid.position(now) if locked else None,
                phase_period=self._grid.period if locked else None,
                phase_epoch=self._grid.epoch,
            )

    def status(self, now: float) -> dict:
        snap = self.snapshot(now)
        with self._lock:
            fresh = self._fresh(now)
            bpm = self._bpm() if fresh else None
            transport = self.transport
            received, ignored = self._received, self._ignored
        return {
            "ticking": fresh,
            "running": fresh and transport != STOPPED,
            "transport": transport,
            "active": snap.active,
            "bpm": round(bpm, 1) if bpm is not None else None,
            "beat_in_bar": snap.beat_in_bar,
            "phase_locked": snap.phase_locked,
            "messages": received,
            "ignored": ignored,
        }


# --- ports ----------------------------------------------------------------

_PORTS_CACHE_S = 3.0
_ports_cache: Tuple[float, List[str], Optional[str]] = (-1.0e9, [], None)


def list_input_ports(now: Optional[float] = None, fresh: bool = False) -> Tuple[List[str], Optional[str]]:
    """(MIDI input port names, error). Cached for a few seconds: the
    dashboard polls twice a second and listing builds a backend each time."""
    global _ports_cache
    now = time.monotonic() if now is None else now
    if mido is None:
        return [], MIDO_MISSING
    at, names, error = _ports_cache
    if not fresh and 0.0 <= now - at < _PORTS_CACHE_S:
        return list(names), error
    try:
        names, error = list(mido.get_input_names()), None
    except Exception as e:  # no backend (python-rtmidi missing), driver trouble
        names, error = [], f"Could not list MIDI inputs: {e}"
    _ports_cache = (now, names, error)
    return list(names), error


_INDEX_SUFFIX = re.compile(r"\s+\d+$")


def match_port(wanted: str, names: List[str]) -> Optional[str]:
    """The port called `wanted`, or the same device under a new index: on
    Windows names end in a number that can change when it is plugged back in."""
    if not wanted:
        return None
    if wanted in names:
        return wanted
    base = _INDEX_SUFFIX.sub("", wanted)
    for name in names:
        if _INDEX_SUFFIX.sub("", name) == base:
            return name
    return None


class MidiClockInput:
    """Listens to one MIDI input port on a background thread and feeds a
    `MidiClockSource`. Receive only: it opens an input, never an output.

    A missing or unplugged port never raises: the thread retries every
    `retry_s` seconds and `error` says what is wrong.
    """

    def __init__(
        self,
        source: MidiClockSource,
        port: str,
        retry_s: float = 3.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.source = source
        self.port = port
        self.retry_s = retry_s
        self._clock = clock
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._input = None
        self.opened_name: Optional[str] = None
        self.error: Optional[str] = None if mido is not None else MIDO_MISSING
        # Other readers of the same port (the busking controller map). On
        # Windows an input can be opened only once, so they listen here.
        self._taps: List[Callable] = []

    def add_tap(self, tap: Callable) -> None:
        """Also hand every message to ``tap(msg, now)``, after the clock has it."""
        if tap not in self._taps:
            self._taps = self._taps + [tap]

    def remove_tap(self, tap: Callable) -> None:
        self._taps = [t for t in self._taps if t is not tap]

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def connected(self) -> bool:
        return self._input is not None

    def start(self) -> bool:
        if mido is None:
            self.error = MIDO_MISSING
            return False
        if self.running:
            return True
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="midi-clock-in", daemon=True
        )
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        self._close()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    # --- thread -------------------------------------------------------------

    def _on_message(self, msg) -> None:
        now = self._clock()  # first thing: the timestamp is the beat
        try:
            raw = msg.bytes()
            if raw and raw[0] in MESSAGES:
                self.source.feed(raw[0], now, bytes(raw[1:]))
        except Exception:  # a bad message must never stop the input
            logger.debug("Ignoring a MIDI message that failed", exc_info=True)
        for tap in self._taps:  # a copy-on-write list: safe to walk unlocked
            try:
                tap(msg, now)
            except Exception:  # nor a reader that shares the port
                logger.debug("A MIDI tap failed", exc_info=True)

    def _open(self) -> None:
        names, error = list_input_ports(self._clock(), fresh=True)
        if error:
            self.error = error
            return
        name = match_port(self.port, names)
        if name is None:
            self.error = f"MIDI input '{self.port}' not found"
            return
        try:
            self._input = mido.open_input(name, callback=self._on_message)
        except Exception as e:
            self._input = None
            self.error = f"Could not open MIDI input '{name}': {e}"
            logger.info("MIDI clock: %s", self.error)
            return
        self.opened_name = name
        self.error = None
        logger.info("MIDI clock: listening on '%s' (receive only)", name)

    def _check(self) -> None:
        """Notice an unplugged device: its name leaves the port list."""
        names, error = list_input_ports(self._clock(), fresh=True)
        if error is None and self.opened_name not in names:
            self._close()
            self.error = f"MIDI input '{self.port}' was unplugged; retrying"
            logger.info("MIDI clock: %s", self.error)

    def _close(self) -> None:
        port, self._input = self._input, None
        if port is not None:
            try:
                port.close()
            except Exception:
                pass

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                if self._input is None:
                    self._open()
                else:
                    self._check()
            except Exception as e:  # never let the thread die
                self._close()
                self.error = f"MIDI input error: {e}"
            self._stop.wait(self.retry_s)
