"""
Built-in demo track
===================

A demo has to run at a venue where no DJ feed is plugged in yet. This module
makes a 128 BPM four-on-the-floor track in code (numpy only, no audio file)
and plays it into the same chunk handler the live capture device feeds, so
the analyser, the engine and the wire see exactly what they would see from a
record coming down a line-in.

Two parts:

* `render_demo_track()` is pure and seeded: the same sample rate gives the
  same samples every time. Tests listen to it offline.
* `DemoTrackSource` plays the render in real time, one chunk per chunk
  period, on a daemon thread, looping until it is stopped.

The arrangement (bars at 128 BPM, about 1.875 s each):

    intro      8 bars  kick, hats, a low pad
    build      8 bars  kick, snare roll that subdivides, a rising noise sweep
    drop      16 bars  kick, claps on 2 and 4, off-beat open hats, bass
    breakdown  8 bars  kick on the bar only, pad up, hats
    build      4 bars  a short second build
    drop      16 bars  as before

The kick plays from the first bar: the tempo tracker publishes no tempo for
a pad with no drums under it, and a demo that shows "no BPM" for the first
fifteen seconds looks broken.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)

DEMO_BPM = 128.0
DEMO_SEED = 128

# (name, bars) in playing order.
DEMO_ARRANGEMENT: Tuple[Tuple[str, int], ...] = (
    ("intro", 8),
    ("build", 8),
    ("drop", 16),
    ("breakdown", 8),
    ("build", 4),
    ("drop", 16),
)

# The peak every render is mastered to. The same reference the analyser's
# musical tests are tuned against, so the demo plays at programme loudness.
_PEAK = 0.35
_DRIVE = 2.4


@dataclass(frozen=True)
class DemoTrack:
    samples: np.ndarray
    sample_rate: int
    bpm: float
    # Sample offset where each section starts, in order: (name, offset).
    sections: Tuple[Tuple[str, int], ...]

    @property
    def duration_s(self) -> float:
        return len(self.samples) / float(self.sample_rate)

    def section_at(self, sample: int) -> str:
        """The section playing at a sample offset (wrapping, as the source loops)."""
        position = int(sample) % max(1, len(self.samples))
        current = self.sections[0][0]
        for name, start in self.sections:
            if start > position:
                break
            current = name
        return current


# ---------------------------------------------------------------------------
# Synthesis (numpy only)
# ---------------------------------------------------------------------------


def _band(x: np.ndarray, sr: int, low: float = 0.0, high: Optional[float] = None) -> np.ndarray:
    """Keep only `low`..`high` Hz, by masking the spectrum."""
    spectrum = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(len(x), 1.0 / sr)
    mask = freqs >= low
    if high is not None:
        mask &= freqs <= high
    return np.fft.irfft(spectrum * mask, n=len(x)).astype(np.float32)


def _kick(sr: int, rng: np.random.Generator, dur: float = 0.26) -> np.ndarray:
    """Pitch-dropping sine body plus a short click."""
    n = int(sr * dur)
    t = np.arange(n) / sr
    freq = 46.0 + 120.0 * np.exp(-t * 42.0)
    body = np.sin(2.0 * np.pi * np.cumsum(freq) / sr) * np.exp(-t * 12.0)
    click = _band(rng.standard_normal(n).astype(np.float32), sr, 1800.0) * np.exp(-t * 300.0)
    return (body + 0.35 * click).astype(np.float32)


def _snare(sr: int, rng: np.random.Generator, dur: float = 0.22) -> np.ndarray:
    n = int(sr * dur)
    t = np.arange(n) / sr
    noise = _band(rng.standard_normal(n).astype(np.float32), sr, 220.0, 7000.0)
    tone = np.sin(2.0 * np.pi * 195.0 * t) * np.exp(-t * 32.0)
    return (noise * np.exp(-t * 22.0) + 0.30 * tone).astype(np.float32)


def _clap(sr: int, rng: np.random.Generator, dur: float = 0.18) -> np.ndarray:
    """Three quick noise bursts, then a tail: the classic hand-clap shape."""
    n = int(sr * dur)
    t = np.arange(n) / sr
    noise = _band(rng.standard_normal(n).astype(np.float32), sr, 900.0, 6000.0)
    envelope = np.exp(-t * 28.0)
    for offset in (0.0, 0.011, 0.022):
        envelope = envelope + np.exp(-np.clip(t - offset, 0.0, None) * 180.0) * (t >= offset)
    return (noise * envelope * 0.45).astype(np.float32)


def _hat(sr: int, rng: np.random.Generator, open_hat: bool = False) -> np.ndarray:
    n = int(sr * (0.165 if open_hat else 0.055))
    t = np.arange(n) / sr
    noise = _band(rng.standard_normal(n).astype(np.float32), sr, 6500.0)
    return (noise * np.exp(-t * (26.0 if open_hat else 95.0))).astype(np.float32)


def _bass(sr: int, freq: float, dur: float) -> np.ndarray:
    n = int(sr * dur)
    t = np.arange(n) / sr
    attack = np.clip(t / 0.012, 0.0, 1.0)
    body = np.sin(2.0 * np.pi * freq * t) + 0.30 * np.sin(4.0 * np.pi * freq * t)
    return (body * attack * np.exp(-t * 3.4)).astype(np.float32)


def _pad(n: int, sr: int, rng: np.random.Generator) -> np.ndarray:
    """A sustained chord bed, so the level never sits at zero between hits."""
    t = np.arange(n) / sr
    out = np.zeros(n, dtype=np.float32)
    for i, f in enumerate((82.41, 123.47, 164.81, 207.65)):  # E minor-ish stack
        out += (np.sin(2.0 * np.pi * f * t + i) / (i + 2.0)).astype(np.float32)
    out += 0.3 * _band(rng.standard_normal(n).astype(np.float32), sr, 0.0, 2500.0)
    return (out / (np.max(np.abs(out)) + 1e-9)).astype(np.float32)


def _place(buffer: np.ndarray, start: int, snippet: np.ndarray, gain: float) -> None:
    if start < 0 or start >= len(buffer):
        return
    end = min(len(buffer), start + len(snippet))
    buffer[start:end] += snippet[: end - start] * gain


def _master(buffer: np.ndarray) -> np.ndarray:
    """Soft-clip and normalise to the reference peak.

    Synthesised drums have a far higher crest factor than a released record;
    without the saturator the demo would sit well under programme loudness.
    """
    peak = float(np.max(np.abs(buffer))) if len(buffer) else 0.0
    if peak <= 0.0:
        return buffer.astype(np.float32)
    x = np.tanh((buffer / peak) * _DRIVE) / np.tanh(_DRIVE)
    return (x * (_PEAK / (float(np.max(np.abs(x))) + 1e-12))).astype(np.float32)


def render_demo_track(sample_rate: int = 44100, bpm: float = DEMO_BPM, seed: int = DEMO_SEED) -> DemoTrack:
    """The whole demo track, rendered once. Deterministic for a given input."""
    sr = int(sample_rate)
    rng = np.random.default_rng(seed)
    beat_s = 60.0 / float(bpm)
    beat_n = beat_s * sr
    total_beats = sum(bars for _, bars in DEMO_ARRANGEMENT) * 4
    n = int(round(total_beats * beat_n))
    buf = np.zeros(n, dtype=np.float32)

    kick = _kick(sr, rng)
    snare = _snare(sr, rng)
    clap = _clap(sr, rng)
    hat = _hat(sr, rng)
    open_hat = _hat(sr, rng, open_hat=True)
    bass_notes = [_bass(sr, f, beat_s * 0.9) for f in (41.2, 41.2, 49.0, 36.7)]
    pad = _pad(n, sr, rng)

    sections = []
    beat = 0
    for name, bars in DEMO_ARRANGEMENT:
        start = int(round(beat * beat_n))
        sections.append((name, start))
        beats = bars * 4
        end = int(round((beat + beats) * beat_n))
        span = end - start
        ramp = np.linspace(0.0, 1.0, max(1, span), dtype=np.float32)

        # The bed under each section.
        if name == "intro":
            buf[start:end] += pad[start:end] * 0.12
        elif name == "build":
            buf[start:end] += pad[start:end] * (0.15 + 0.45 * ramp)
            riser = _band(rng.standard_normal(span).astype(np.float32), sr, 900.0)
            buf[start:end] += riser * (ramp ** 2) * 0.30
        elif name == "breakdown":
            buf[start:end] += pad[start:end] * 0.55
        else:  # drop
            buf[start:end] += pad[start:end] * 0.35

        for i in range(beats):
            pos = int(round((beat + i) * beat_n))
            in_bar = i % 4
            progress = i / max(1, beats)
            if name == "intro":
                _place(buf, pos, kick, 0.55)
                _place(buf, pos + int(beat_n / 2), hat, 0.08)
            elif name == "build":
                _place(buf, pos, kick, 0.55 + 0.35 * progress)
                divisions = 1 if progress < 0.25 else 2 if progress < 0.5 else 4 if progress < 0.85 else 8
                for d in range(divisions):
                    _place(buf, pos + int(round(d * beat_n / divisions)), snare, 0.15 + 0.35 * progress)
                _place(buf, pos, hat, 0.10)
            elif name == "breakdown":
                if in_bar == 0:
                    _place(buf, pos, kick, 0.6)
                _place(buf, pos + int(beat_n / 2), hat, 0.10)
            else:  # drop: everything at full weight
                _place(buf, pos, kick, 1.0 if in_bar == 0 else 0.92)
                if in_bar in (1, 3):
                    _place(buf, pos, clap, 0.75)
                _place(buf, pos, hat, 0.18)
                _place(buf, pos + int(beat_n / 2), open_hat, 0.22)
                _place(buf, pos + int(beat_n / 2), bass_notes[(i // 4) % 4], 0.55)
        beat += beats

    return DemoTrack(samples=_master(buf), sample_rate=sr, bpm=float(bpm), sections=tuple(sections))


# ---------------------------------------------------------------------------
# Real-time source
# ---------------------------------------------------------------------------


ChunkHandler = Callable[..., None]


class DemoTrackSource:
    """Plays the demo track into a chunk handler at real-time pace.

    `handler(chunk, sample_rate=..., source="demo")` is called once per chunk
    period from a daemon thread, the same call the capture device makes
    (with `source="live"`). Start and stop are idempotent; stop waits for the
    thread to finish, so no chunk is delivered after it returns.
    """

    def __init__(
        self,
        handler: ChunkHandler,
        sample_rate: int = 44100,
        chunk_size: int = 2048,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.handler = handler
        self.sample_rate = int(sample_rate)
        self.chunk_size = int(chunk_size)
        self._clock = clock
        self._sleep = sleep
        self._track: Optional[DemoTrack] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._position = 0
        self._chunks = 0
        self._started_at: Optional[float] = None

    @property
    def track(self) -> DemoTrack:
        if self._track is None:
            self._track = render_demo_track(self.sample_rate)
        return self._track

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def next_chunk(self) -> np.ndarray:
        """The next chunk of the track, wrapping round at the end."""
        samples = self.track.samples
        start = self._position
        end = start + self.chunk_size
        if end <= len(samples):
            chunk = samples[start:end]
        else:
            chunk = np.concatenate([samples[start:], samples[: end - len(samples)]])
        self._position = end % len(samples)
        self._chunks += 1
        return chunk.copy()

    def start(self) -> bool:
        """Start playing from the top. False if it was already playing."""
        if self.is_running:
            return False
        _ = self.track  # render before the clock starts, not on the first tick
        self._stop.clear()
        self._position = 0
        self._chunks = 0
        self._started_at = self._clock()
        self._thread = threading.Thread(target=self._run, name="demo-track", daemon=True)
        self._thread.start()
        logger.info("Demo track started (%.0f BPM, %.0f s loop)", self.track.bpm, self.track.duration_s)
        return True

    def stop(self, timeout: float = 2.0) -> bool:
        """Stop and wait for the thread. False if it was not playing."""
        thread = self._thread
        if thread is None:
            return False
        self._stop.set()
        if thread is not threading.current_thread():
            thread.join(timeout)
        self._thread = None
        logger.info("Demo track stopped")
        return True

    def _run(self) -> None:
        period = self.chunk_size / float(self.sample_rate)
        next_due = self._clock()
        while not self._stop.is_set():
            chunk = self.next_chunk()
            try:
                self.handler(chunk, sample_rate=self.sample_rate, source="demo")
            except Exception as exc:  # a bad chunk must not end the demo
                logger.debug("Demo track chunk error: %s", exc)
            next_due += period
            wait = next_due - self._clock()
            if wait < -1.0:
                next_due = self._clock()  # fell far behind (a stall): do not burst to catch up
            elif wait > 0:
                self._stop.wait(wait) if self._sleep is time.sleep else self._sleep(wait)

    def admits(self, source: str) -> bool:
        """Whether a chunk from `source` should reach the analyser now.

        While the demo plays, the live device's chunks are dropped (the
        capture keeps running, so stopping the demo hands straight back to
        it); demo chunks are only admitted while the demo plays.
        """
        if source == "demo":
            return self.is_running and not self._stop.is_set()
        return not self.is_running

    def get_status(self) -> dict:
        track = self._track
        playing = self.is_running
        position_s = self._position / float(self.sample_rate) if track else 0.0
        return {
            "playing": playing,
            "bpm": track.bpm if track else DEMO_BPM,
            "duration_s": round(track.duration_s, 1) if track else None,
            "position_s": round(position_s, 2) if playing else 0.0,
            "section": track.section_at(self._position) if (track and playing) else None,
            "chunks": self._chunks,
        }
