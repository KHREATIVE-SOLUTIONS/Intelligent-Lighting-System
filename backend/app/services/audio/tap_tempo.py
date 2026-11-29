"""
Tap Tempo Beat Source
=====================

The operator's fallback when the audio detection drifts and there is no
booth link: tap the beat, and the lights follow the tapped tempo and phase.

- BPM is the median tap interval over the last (up to) 8 intervals, taken
  across every pair of taps in that window (a span of several beats divided
  by its beats counts as an interval too), so a few ms of hand wobble does
  not move the BPM. Intervals outside 60-200 BPM are ignored. A tap more than 2 s after the last one starts a new
  series.
- A tap far off the series (more than 20 % from its median interval, and not
  a skipped beat or two) is rejected as an outlier. Three rejected taps in a
  row that agree with each other are a new tempo, not a mistake: they start a
  new series, so a tempo change does not need a 2 s pause.
- The first tap of a series is beat 1 (the next bar's count, so the count
  never runs backwards).
- After the taps stop, the tempo and phase free-run on the beat grid for as
  long as Tap is the beat source, until a new tap, a nudge, half/double,
  resync or Clear.

The grid is the shared `BeatGrid` and the readout the same `LinkSnapshot` as
Pro DJ Link and MIDI clock, so the beat selector hands the engine a
`PhaseRef` and the engine slews onto it the same way (never a jump).

`TapTempo` is pure: every method takes its times as arguments (seconds on
the backend's monotonic clock), so a test can feed a synthetic tap stream.
Thread safe: taps arrive on the API side while the audio side reads.

Taps from a browser are stamped there, at the keydown or pointerdown, in the
browser's own clock. `ClientClock` maps that clock onto the backend's: the
smallest (receive time - send time) seen from a client is its clock offset
plus the quickest trip, so network delay neither skews the tempo (intervals
are taken in the browser's time) nor, beyond that quickest trip, the phase.
"""

from __future__ import annotations

import math
import statistics
import threading
from collections import deque
from typing import Optional, Tuple

from app.services.audio.beat_grid import BeatGrid
from app.services.audio.prodjlink import LinkSnapshot

MIN_BPM = 60.0
MAX_BPM = 200.0
# The engine's clock follows a grid only up to here; half/double may not
# leave it, since the operator pressed them to get a tempo the lights follow.
ENGINE_MAX_BPM = 190.0
MIN_INTERVAL_S = 60.0 / MAX_BPM
MAX_INTERVAL_S = 60.0 / MIN_BPM
SERIES_GAP_S = 2.0
WINDOW = 8  # intervals
TOLERANCE = 0.2  # an interval this far off the series median is an outlier
RESTART_TAPS = 3  # rejected taps in a row that agree: a new tempo
MAX_SKIP = 3  # a tap that lands 2 or 3 beats on is a skipped tap, not an outlier
NUDGE_S = 0.010
BEATS_PER_BAR = 4

_KEY = "tap"


class TapError(ValueError):
    """An action that makes no sense now (no tempo yet, out of range)."""


class TapTempo:
    def __init__(self):
        self._lock = threading.Lock()
        self._grid = BeatGrid()
        self._period: Optional[float] = None
        # Highest beat count reported: the count never runs backwards, or the
        # selector would read the step back (and the next step on) as a beat.
        self._count_floor = -1
        self._bar_epoch = 0
        self._new_series_state()

    def _new_series_state(self) -> None:
        self._taps: list = []  # [(time in the tapper's clock, beat index)]
        self._intervals: deque = deque(maxlen=WINDOW)
        self._rejected: list = []
        self._domain = None
        self._offset = 0.0
        self._base = 0  # beat count of the series' first tap (beat 1)
        self._series_len = 0

    # --- taps ---------------------------------------------------------------

    def tap(self, t: float, offset: float = 0.0, domain=None) -> dict:
        """One tap at `t` in the tapper's clock; `t + offset` is the backend's
        monotonic time. `domain` names the clock (one browser page): a tap from
        another clock starts a new series. Returns {"accepted", "reason"}."""
        with self._lock:
            last = self._taps[-1] if self._taps else None
            if last is None or domain != self._domain or t - last[0] > SERIES_GAP_S:
                self._start_series(t, offset, domain)
                return {"accepted": True, "reason": "new series"}
            dt = t - last[0]
            if dt <= 0.0:
                return {"accepted": False, "reason": "out of order"}
            if dt < MIN_INTERVAL_S:
                # A bounce or a double press: faster than 200 BPM.
                return {"accepted": False, "reason": "too soon"}
            median = statistics.median(self._intervals) if self._intervals else None
            beats = _beats_for(dt, median)
            if beats is None:
                if median is None:
                    # The second tap came slower than 60 BPM: start again here.
                    self._start_series(t, offset, domain)
                    return {"accepted": True, "reason": "new series"}
                self._rejected.append(t)
                if self._restart_from_rejected(offset, domain):
                    return {"accepted": True, "reason": "new tempo"}
                return {"accepted": False, "reason": "outlier"}
            self._rejected.clear()
            self._add(t, last[1] + beats, dt / beats, offset)
            return {"accepted": True, "reason": None}

    def _start_series(self, t: float, offset: float, domain) -> None:
        self._new_series_state()
        self._domain = domain
        self._offset = offset
        self._taps = [(t, 0)]
        self._series_len = 1
        # This tap is beat 1: the next bar's count, never backwards.
        base = self._count_floor + 1
        if self._period is not None:
            base = max(base, math.floor(self._grid.position(t + offset)) + 1)
        base += (-base) % BEATS_PER_BAR
        self._base = base
        self._bar_epoch += 1
        if self._period is not None:
            # A tempo already: carry on at it, from beat 1 here.
            self._grid.anchor(_KEY, base, t + offset, self._period)

    def _add(self, t: float, index: int, interval: float, offset: float) -> None:
        self._taps.append((t, index))
        del self._taps[: -(WINDOW + 1)]
        self._intervals.append(interval)
        self._series_len += 1
        self._offset = offset
        self._fit()

    def _fit(self) -> None:
        # The median interval, measured across every pair of taps in the
        # window (each span divided by its beats), not only neighbours: a
        # longer span averages the hand's few ms of wobble down, where the
        # median of neighbours alone moves 0.27 BPM per ms at 128.
        taps = self._taps
        per_beat = [
            (tb - ta) / (ib - ia)
            for k, (ta, ia) in enumerate(taps)
            for tb, ib in taps[k + 1:]
        ]
        period = statistics.median(per_beat)
        last_t, last_index = taps[-1]
        # Where the latest tapped beat falls, averaged over the taps in the
        # window, so one early or late tap moves the phase only a little.
        fitted = sum(t + (last_index - i) * period for t, i in self._taps) / len(self._taps)
        self._period = period
        self._grid.anchor(_KEY, self._base + last_index, fitted + self._offset, period)

    def _restart_from_rejected(self, offset: float, domain) -> bool:
        if len(self._rejected) < RESTART_TAPS:
            return False
        r = self._rejected[-RESTART_TAPS:]
        gaps = [b - a for a, b in zip(r, r[1:])]
        if not all(MIN_INTERVAL_S <= g <= MAX_INTERVAL_S for g in gaps):
            return False
        mid = statistics.median(gaps)
        if any(abs(g / mid - 1.0) > TOLERANCE for g in gaps):
            return False
        self._start_series(r[0], offset, domain)
        for k, t in enumerate(r[1:], start=1):
            self._add(t, k, gaps[k - 1], offset)
        return True

    # --- operator actions ---------------------------------------------------

    def _need_tempo(self) -> float:
        if self._period is None:
            raise TapError("No tapped tempo yet: tap the beat first")
        return self._period

    def nudge(self, seconds: float) -> None:
        """Move the beat `seconds` earlier (negative: later). The engine slews
        onto the moved grid."""
        with self._lock:
            period = self._need_tempo()
            g = self._grid
            g.anchor(_KEY, g.n, g.t - float(seconds), period)

    def scale(self, factor: float, now: float) -> float:
        """Double (2) or halve (0.5) the tempo, keeping the last beat where it
        was. Returns the new BPM."""
        with self._lock:
            period = self._need_tempo()
            new_period = period / float(factor)
            bpm = 60.0 / new_period
            if not (MIN_BPM - 1e-6 <= bpm <= ENGINE_MAX_BPM + 1e-6):
                raise TapError(
                    f"{bpm:.1f} BPM is outside {MIN_BPM:.0f}-{ENGINE_MAX_BPM:.0f} BPM"
                )
            g = self._grid
            k = math.floor(g.position(now))
            beat_t = g.t + (k - g.n) * period
            g.anchor(_KEY, k, beat_t, new_period)
            self._period = new_period
            # The taps were of the old tempo; the next tap starts a series.
            self._new_series_state()
            return bpm

    def resync(self, now: float) -> None:
        """The next beat becomes beat 1. The count moves forwards only."""
        with self._lock:
            period = self._need_tempo()
            g = self._grid
            nxt = max(math.floor(g.position(now)), self._count_floor) + 1
            shift = (-nxt) % BEATS_PER_BAR
            g.anchor(_KEY, g.n + shift, g.t, period)
            self._base += shift
            self._bar_epoch += 1

    def set_bpm(self, bpm: float, now: float) -> None:
        """Run at `bpm` from beat 1 now (a saved tempo after a restart)."""
        bpm = float(bpm)
        if not (math.isfinite(bpm) and MIN_BPM <= bpm <= MAX_BPM):
            raise TapError(f"BPM must be {MIN_BPM:.0f}-{MAX_BPM:.0f}")
        with self._lock:
            self._new_series_state()
            base = self._count_floor + 1
            base += (-base) % BEATS_PER_BAR
            self._period = 60.0 / bpm
            self._grid.anchor(_KEY, base, now, self._period)
            self._bar_epoch += 1

    def clear(self) -> None:
        """Forget the tempo: Tap gives nothing and the beat comes from the
        audio until the next tap."""
        with self._lock:
            self._new_series_state()
            self._period = None
            self._grid.forget()

    # --- readout --------------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._period is not None

    @property
    def bpm(self) -> Optional[float]:
        period = self._period
        return 60.0 / period if period else None

    def snapshot(self, now: float) -> LinkSnapshot:
        with self._lock:
            if self._period is None:
                return LinkSnapshot(
                    active=False, device=None, bpm=None, beat_in_bar=None,
                    beat_count=max(self._count_floor, 0), last_beat_t=None,
                )
            g = self._grid
            # Read straight off the grid, not through `BeatGrid.holds`: a tapped
            # tempo has no beats arriving and free-runs for as long as wanted.
            position = g.position(now)
            count = max(self._count_floor, math.floor(position))
            self._count_floor = count
            return LinkSnapshot(
                active=True,
                device=None,
                bpm=60.0 / g.period,
                beat_in_bar=count % BEATS_PER_BAR + 1,
                beat_count=count,
                last_beat_t=g.t + (count - g.n) * g.period,
                phase_locked=True,
                phase_position=position,
                phase_period=g.period,
                phase_epoch=g.epoch,
                bar_epoch=self._bar_epoch,
            )

    def status(self, now: float) -> dict:
        snap = self.snapshot(now)
        with self._lock:
            taps = self._series_len
        return {
            "running": snap.active,
            "bpm": round(snap.bpm, 1) if snap.bpm is not None else None,
            "taps": taps,
            "beat_in_bar": snap.beat_in_bar,
        }


def _beats_for(dt: float, median: Optional[float]) -> Optional[int]:
    """How many beats an interval spans, or None if it fits no beat count."""
    if median is None:
        return 1 if MIN_INTERVAL_S <= dt <= MAX_INTERVAL_S else None
    # The allowance is in seconds, the same for a skipped beat as for the
    # next one: a hand is no less accurate for having missed a tap.
    for beats in range(1, MAX_SKIP + 1):
        if abs(dt - beats * median) <= TOLERANCE * median:
            return beats
    return None


# --- browser clocks -----------------------------------------------------------

_CLIENT_WINDOW_S = 30.0
_MAX_CLIENTS = 16


class ClientClock:
    """Maps a browser's clock (performance.now, in ms) onto the backend's
    monotonic clock, one offset per page."""

    def __init__(self):
        self._lock = threading.Lock()
        self._samples: dict = {}

    def offset(self, client: str, sent_s: float, recv: float) -> float:
        with self._lock:
            samples = self._samples.setdefault(client, deque())
            samples.append((recv, recv - sent_s))
            while samples and recv - samples[0][0] > _CLIENT_WINDOW_S:
                samples.popleft()
            if len(self._samples) > _MAX_CLIENTS:
                for other in [c for c, s in self._samples.items() if c != client]:
                    if not self._samples[other] or recv - self._samples[other][-1][0] > _CLIENT_WINDOW_S:
                        del self._samples[other]
                while len(self._samples) > _MAX_CLIENTS:
                    del self._samples[next(c for c in self._samples if c != client)]
            return min(s for _, s in samples)

    def map_tap(
        self,
        client: Optional[str],
        tapped_ms,
        sent_ms,
        recv: float,
    ) -> Tuple[float, float, Optional[str]]:
        """(time in the tapper's clock, offset to the backend's, clock name)
        for `TapTempo.tap`. Without a usable browser stamp, the receive time."""
        try:
            tapped = float(tapped_ms) / 1000.0
        except (TypeError, ValueError):
            return recv, 0.0, None
        if not math.isfinite(tapped):
            return recv, 0.0, None
        try:
            sent = float(sent_ms) / 1000.0
        except (TypeError, ValueError):
            sent = tapped
        if not (math.isfinite(sent) and sent >= tapped):
            sent = tapped
        name = str(client or "")[:64]
        offset = self.offset(name, sent, recv)
        mapped = tapped + offset
        if mapped > recv + 0.05 or mapped < recv - SERIES_GAP_S:
            # A stamp that makes no sense here (a page from long ago, a wrong
            # clock): the receive time is better than nothing.
            return recv, 0.0, None
        return tapped, offset, f"client:{name}"
