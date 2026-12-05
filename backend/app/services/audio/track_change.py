"""
Track Change Detection
======================

Notices when a DJ has mixed into a new track, without waiting for silence.

The engine used to start a new song only after 1.5 s of silence, and a DJ mix
never goes silent, so a whole set read as one six-hour song: one palette, one
set of section statistics, one drop history. This listens for the two things
that do change at a track boundary even when the mix is seamless:

- **Harmony.** Each record keeps to its own key. The track's harmonic profile
  is the average 12-bin chroma of everything heard since it started; the last
  `WINDOW_S` is compared with it by the correlation of their log chroma. A
  breakdown or a chorus in the same key stays close to the track's profile; the
  incoming record's key does not.
- **Tempo.** A confident tempo that moves by more than `TEMPO_JUMP` and stays
  there is a new record, not a fill. Beatmatched mixes keep the tempo, which is
  why harmony is the main cue.

The profile only learns from material that already agrees with it, so the slow
crossfade of a blend cannot drag it across to the incoming key. A change is
called once the new harmony has held for `CONFIRM_S`, and the profile restarts
from what was heard while confirming. Drum-only passages carry no harmony and
neither confirm nor cancel anything.

Measured on generated material (chord stabs over drums, beatmatched
equal-power crossfades): a mix from A minor into E flat major is called within
a second of the end of a 16-bar blend and a few seconds before the end of a
32-bar one; a same-key chorus with a borrowed chord peaks at 0.49 against the
0.65 threshold, and steady material stays under 0.04. None of the harness's
single-track material registers a change. Not yet validated on recorded DJ
sets, where chroma is less clean.

Published state, read by the analyser:

- `track_id`: increments once per detected change, starting at 0.
- `transition`: 0..1, how far the current material is towards "this is a
  different record"; 1 on the update a change is confirmed.
- `changed`: true on the one update where `track_id` moved.

Two records in the same key with similar chords, mixed at the same tempo, read
as one record, which is no worse than before.

On recorded music (#67, five CC BY records, docs/REAL_RECORD_BENCH.md) two
things inside one record were called new songs, and are now held:

- The tempo tracker re-reading the record's pulse at half, double or 3:2
  (60 -> 120, 120 -> 80). Those levels count as the same tempo, and a new tempo
  found before `MIN_TRACK_S` becomes the reference instead of firing the
  moment `MIN_TRACK_S` passes.
- A record modulating late (Pixelland, C major to B flat minor at about two
  minutes). Its harmony sat between `NOVELTY_LEARN` and `NOVELTY_ON` for 38-40 s
  before it read as a new key; a blend crosses that zone in 7-18 s (16 and 32
  bars). Any harmony that first reads as new after more than `MAX_DRIFT_S`
  away from home is learned instead of called.

What that costs: a beatmatched blend much longer than 32 bars, a cut made
while the record sits in its middle zone, and a new key in the minute or so
after the rule engaged are learned too, and are caught only on tempo
(Electrodoodle into Pixelland, 120 against 115 BPM, is missed). A modulation
straight from home is still called. `MAX_DRIFT_S = float("inf")` restores the
old harmony behaviour and keeps the tempo fix.

Beatmatched blends (#77). A DJ blending the next record at the same tempo, in
a near key, was never called: tempo does not move, the harmony stays under
`NOVELTY_ON` or is learned by the drift rule. The detector also learns the
record's sound (its power shares in 12 log bands, from the same FFT) and
calls a change when sound and harmony have both moved away from the record's,
together, for `BLEND_HOLD_S`. Either move alone is common inside one record;
both together, held, is not on the five #66 records. Calls land after the
blend, not on its last bar: +1 to +8 bars on the real blends measured
(docs/REAL_RECORD_BENCH.md, #77). Blends between records that sound alike
and share a key are still one record. The detector has no downbeat; the
engine starts the new record's phrase grid on its own bar clock.

Published too: `cause`, what called the last change ("tempo", "harmony",
"beatmatch"), and `timbre_distance`, the window's sound against the record's
in dB.
"""

from collections import deque
from typing import Deque, List, Optional

import numpy as np


class TrackChangeDetector:
    """Streaming harmonic and tempo novelty against the current track's profile."""

    FFT_SIZE = 4096
    FMIN = 110.0               # A2: below this a 4096-point FFT cannot split semitones
    FMAX = 2100.0
    UPDATE_S = 1.0
    WINDOW_S = 8.0             # recent harmony
    ESTABLISH_S = 16.0         # profile needed before anything is compared with it
    LOG_FLOOR = 0.02           # keeps near-empty pitch classes from dominating
    NOVELTY_ON = 0.65          # a different key
    NOVELTY_LEARN = 0.30       # the profile only learns below this
    CONFIRM_S = 4.0
    MIN_TRACK_S = 30.0         # no change is called sooner than this after the last
    # A harmony that wandered between NOVELTY_LEARN and NOVELTY_ON for longer
    # than this before it read as a different key is the record developing (a
    # late modulation), not a mix: the profile learns it instead (#67).
    MAX_DRIFT_S = 24.0
    # A window flatter than this has no usable harmony (drums, noise, silence).
    MIN_TONALITY = 0.35
    SILENCE_RMS = 0.003
    TEMPO_JUMP = 0.04
    TEMPO_MIN_CONFIDENCE = 0.5
    # A tempo tracker re-reading the same pulse at another metrical level (half,
    # double, or the dotted 3:2 either way) has not heard a new record (#67).
    TEMPO_METRIC_RATIOS = (1.0, 2.0, 0.5, 1.5, 2.0 / 3.0)

    # Beatmatched mixes (#77). The record's sound is its share of power in
    # TIMBRE_BANDS log bands; a window's timbre distance is the RMS difference
    # in dB from the record's learned sound. Timbre and harmony that have both
    # moved, together, for BLEND_HOLD_S is the next record taking over a blend,
    # even when its key is near enough that harmony alone stays under NOVELTY_ON
    # or would be learned by the drift rule. Each move alone is common inside
    # one record (Electrodoodle's sound moves 9 dB with its harmony at home;
    # Pixelland modulates with its sound at home). Replayed over the five #66
    # records at full length, no record holds both for more than 1 s at these
    # values; at 3.5 dB / 0.5 Pixelland holds both at 195 s, and with no hold
    # Raving Energy's outro is called (266 s). `BLEND_HOLD_S = float("inf")`
    # turns the path off.
    TIMBRE_EDGES = (40.0, 16000.0)
    TIMBRE_BANDS = 12
    TIMBRE_FLOOR = 1e-3        # shares under this do not count (dB of share + floor)
    TIMBRE_LEARN_DB = 2.0      # the record's sound only learns below this
    BLEND_TIMBRE_DB = 4.0
    BLEND_NOVELTY = 0.45
    BLEND_HOLD_S = 3.0

    def __init__(self, sample_rate: int = 44100):
        self.sample_rate = int(sample_rate)
        self._build_pitch_map()
        self.reset()

    def set_sample_rate(self, sample_rate: int) -> None:
        sample_rate = int(sample_rate)
        if sample_rate > 0 and sample_rate != self.sample_rate:
            self.sample_rate = sample_rate
            self._build_pitch_map()
            self.reset()

    def _build_pitch_map(self) -> None:
        freqs = np.fft.rfftfreq(self.FFT_SIZE, 1.0 / self.sample_rate)
        band = (freqs >= self.FMIN) & (freqs <= self.FMAX)
        self._bins = np.nonzero(band)[0]
        midi = 69.0 + 12.0 * np.log2(freqs[self._bins] / 440.0)
        self._pitch_class = np.mod(np.rint(midi).astype(int), 12)
        self._window = np.hanning(self.FFT_SIZE).astype(np.float32)
        edges = np.geomspace(self.TIMBRE_EDGES[0], self.TIMBRE_EDGES[1], self.TIMBRE_BANDS + 1)
        band = np.digitize(freqs, edges) - 1
        inside = (band >= 0) & (band < self.TIMBRE_BANDS)
        self._timbre_bins = np.nonzero(inside)[0]
        self._timbre_band = band[inside]

    def reset(self) -> None:
        self._buffer = np.zeros(self.FFT_SIZE, dtype=np.float32)
        self._acc = np.zeros(12)
        self._acc_frames = 0
        self._acc_seconds = 0.0
        self._seconds = 0.0
        self._recent: Deque[np.ndarray] = deque(maxlen=int(round(self.WINDOW_S / self.UPDATE_S)))
        self._profile_sum = np.zeros(12)
        self._profile_seconds = 0.0
        self._track_start = 0.0
        self._novel_since: Optional[float] = None
        self._away_since: Optional[float] = None
        self._drifted = False
        self._pending: List[np.ndarray] = []
        self._tempo_ref: Optional[float] = None
        self._tempo_new: Optional[float] = None
        self._tempo_new_since: Optional[float] = None
        self._acc_bands = np.zeros(self.TIMBRE_BANDS)
        self._recent_bands: Deque[np.ndarray] = deque(maxlen=self._recent.maxlen)
        self._reset_timbre()

        self.track_id = 0
        self.transition = 0.0
        self.changed = False
        self.novelty = 0.0
        self.timbre_distance = 0.0
        # What called the last change: "tempo", "harmony" or "beatmatch" (#77).
        self.cause: Optional[str] = None

    def _reset_timbre(self) -> None:
        self._timbre_sum = np.zeros(self.TIMBRE_BANDS)
        self._timbre_seconds = 0.0
        self._blend_since: Optional[float] = None

    # ------------------------------------------------------------------
    # Input
    # ------------------------------------------------------------------

    def push(self, samples: np.ndarray, bpm: Optional[float] = None,
             tempo_confidence: float = 0.0) -> bool:
        """Feed one block. Returns True when the published state was updated."""
        x = np.asarray(samples, dtype=np.float32).reshape(-1)
        self.changed = False
        if x.size == 0:
            return False
        if x.size >= self.FFT_SIZE:
            self._buffer = x[-self.FFT_SIZE:].copy()
        else:
            self._buffer = np.concatenate([self._buffer[x.size:], x])

        seconds = x.size / float(self.sample_rate)
        self._seconds += seconds
        self._acc_seconds += seconds
        if float(np.sqrt(np.mean(x.astype(np.float64) ** 2))) >= self.SILENCE_RMS:
            chroma, bands = self._frame()
            self._acc += chroma
            self._acc_bands += bands
            self._acc_frames += 1

        if self._acc_seconds < self.UPDATE_S:
            return False
        self._acc_seconds -= self.UPDATE_S
        frame = self._acc / self._acc_frames if self._acc_frames else None
        bands = self._acc_bands if self._acc_frames else None
        self._acc = np.zeros(12)
        self._acc_bands = np.zeros(self.TIMBRE_BANDS)
        self._acc_frames = 0
        self._update(frame, bpm, tempo_confidence, bands)
        return True

    def _frame(self):
        """One FFT: the block's chroma (shares) and its band powers (#77)."""
        power = np.abs(np.fft.rfft(self._buffer * self._window)).astype(np.float64) ** 2
        chroma = np.bincount(self._pitch_class, weights=power[self._bins], minlength=12)
        total = chroma.sum()
        bands = np.bincount(self._timbre_band, weights=power[self._timbre_bins],
                            minlength=self.TIMBRE_BANDS)
        return (chroma / total if total > 0 else np.zeros(12)), bands

    def _chroma_frame(self) -> np.ndarray:
        return self._frame()[0]

    # ------------------------------------------------------------------
    # Decision
    # ------------------------------------------------------------------

    @staticmethod
    def _tonality(profile: np.ndarray) -> float:
        """0 for a flat profile, 1 for a single pitch class."""
        peak = float(profile.max())
        if peak <= 0.0:
            return 0.0
        return max(0.0, (peak - float(profile.mean())) / peak)

    @classmethod
    def _distance(cls, a: np.ndarray, b: np.ndarray) -> float:
        """1 minus the correlation of the two log chroma profiles (0..2)."""
        la = np.log(a / max(float(a.sum()), 1e-12) + cls.LOG_FLOOR)
        lb = np.log(b / max(float(b.sum()), 1e-12) + cls.LOG_FLOOR)
        la -= la.mean()
        lb -= lb.mean()
        na, nb = float(np.linalg.norm(la)), float(np.linalg.norm(lb))
        if na <= 0.0 or nb <= 0.0:
            return 1.0
        return 1.0 - float(np.dot(la, lb)) / (na * nb)

    def _learn(self, profile: np.ndarray) -> None:
        self._profile_sum += profile
        self._profile_seconds += self.UPDATE_S

    def _timbre_db(self, shares: np.ndarray) -> np.ndarray:
        return 10.0 * np.log10(shares + self.TIMBRE_FLOOR)

    def _update(self, frame: Optional[np.ndarray], bpm: Optional[float], tempo_confidence: float,
                bands: Optional[np.ndarray] = None) -> None:
        now = self._seconds
        if frame is not None:
            self._recent.append(frame)
        if bands is not None:
            total = float(np.sum(bands))
            if total > 0.0:
                self._recent_bands.append(np.asarray(bands, dtype=np.float64) / total)
        window = np.mean(self._recent, axis=0) if self._recent else None
        tonal = (
            window is not None
            and len(self._recent) >= self._recent.maxlen // 2
            and self._tonality(window) >= self.MIN_TONALITY
        )
        settled = (now - self._track_start) >= self.MIN_TRACK_S
        tempo_jumped = self._tempo_jumped(now, bpm, tempo_confidence, settled)

        if tempo_jumped and settled:
            self._confirm(now, window if tonal else None, "tempo")
            return

        # The record's sound over the same window (#77). None without audio
        # (no evidence either way).
        timbre = (self._timbre_db(np.mean(self._recent_bands, axis=0))
                  if len(self._recent_bands) >= self._recent_bands.maxlen // 2 else None)

        if not tonal:
            # Nothing to compare. An in-flight transition decays rather than
            # snapping back, so a drum-only bar in a blend does not restart it.
            self.novelty = 0.0
            self.timbre_distance = 0.0
            self._blend_since = None
            if self._novel_since is not None:
                self.transition = max(0.0, self.transition - self.UPDATE_S / self.CONFIRM_S)
                if self.transition <= 0.0:
                    self._novel_since = None
                    self._pending = []
            return

        if self._profile_seconds < self.ESTABLISH_S:
            self._learn(window)
            self._learn_timbre(timbre)
            self.novelty = 0.0
            self.transition = 0.0
            return

        self.novelty = self._distance(window, self._profile_sum)
        self.timbre_distance = self._timbre_distance(timbre)
        if not settled:
            # A record's first half minute is its sound: learned whatever it is,
            # so a change called inside a blend relearns from the incoming one.
            self._learn_timbre(timbre)
        elif timbre is not None and self.novelty < self.NOVELTY_LEARN \
                and self.timbre_distance < self.TIMBRE_LEARN_DB:
            self._learn_timbre(timbre)

        if self._blend_moved(now, settled):
            self._confirm(now, window, "beatmatch")
            return
        if self.novelty < self.NOVELTY_LEARN:
            self._away_since = None
            self._drifted = False
        elif self._away_since is None:
            self._away_since = now

        if self.novelty >= self.NOVELTY_ON and settled:
            if (self._novel_since is None and not self._drifted
                    and now - self._away_since > self.MAX_DRIFT_S):
                # A blend rises through the middle zone in a phrase or two; this
                # harmony crept there over longer, so it is still this record.
                self._drifted = True
            if self._drifted:
                self._learn(window)
                self.transition = 0.0
                return
            if self._novel_since is None:
                self._novel_since = now
                self._pending = []
            self._pending.append(window)
            held = now - self._novel_since
            self.transition = min(1.0, held / self.CONFIRM_S)
            if held >= self.CONFIRM_S:
                self._confirm(now, window, "harmony")
            return

        # Back inside the track's own material.
        self._novel_since = None
        self._pending = []
        self.transition = 0.0
        if self.novelty < self.NOVELTY_LEARN or self._drifted:
            self._learn(window)

    def _learn_timbre(self, timbre: Optional[np.ndarray]) -> None:
        if timbre is not None:
            self._timbre_sum += timbre
            self._timbre_seconds += self.UPDATE_S

    def _timbre_distance(self, timbre: Optional[np.ndarray]) -> float:
        """RMS dB between the window's band shares and the record's sound; 0
        without both."""
        if timbre is None or self._timbre_seconds <= 0.0:
            return 0.0
        home = self._timbre_sum / (self._timbre_seconds / self.UPDATE_S)
        return float(np.sqrt(np.mean((timbre - home) ** 2)))

    def _blend_moved(self, now: float, settled: bool) -> bool:
        """Sound and harmony both away from the record's, together, for
        BLEND_HOLD_S: the next record has taken over a beatmatched blend (#77)."""
        moved = (
            settled
            and self._timbre_seconds >= self.ESTABLISH_S
            and self.timbre_distance >= self.BLEND_TIMBRE_DB
            and self.novelty >= self.BLEND_NOVELTY
        )
        if not moved:
            self._blend_since = None
            return False
        if self._blend_since is None:
            self._blend_since = now
        return now - self._blend_since >= self.BLEND_HOLD_S

    def _tempo_jumped(self, now: float, bpm: Optional[float], confidence: float,
                      settled: bool = True) -> bool:
        try:
            bpm = float(bpm) if bpm is not None else None
            confidence = float(confidence or 0.0)
        except (TypeError, ValueError):
            return False
        if bpm is None or not (40.0 <= bpm <= 260.0) or confidence < self.TEMPO_MIN_CONFIDENCE:
            self._tempo_new = None
            self._tempo_new_since = None
            return False
        if self._tempo_ref is None:
            self._tempo_ref = bpm
            return False
        # The same pulse read at another metrical level is the same tempo; the
        # reference moves to the level the tracker now reads, so a later
        # re-read is measured from there (60 -> 120 -> 80 is one record).
        level = min(self.TEMPO_METRIC_RATIOS, key=lambda r: abs(bpm / (self._tempo_ref * r) - 1.0))
        ref = self._tempo_ref * level
        if abs(bpm / ref - 1.0) <= self.TEMPO_JUMP:
            self._tempo_ref = ref + (bpm - ref) * 0.2
            self._tempo_new = None
            self._tempo_new_since = None
            return False
        if self._tempo_new is None or abs(bpm / self._tempo_new - 1.0) > self.TEMPO_JUMP:
            self._tempo_new = bpm
            self._tempo_new_since = now
            return False
        if (now - self._tempo_new_since) < self.CONFIRM_S:
            return False
        if not settled:
            # Too early in the record to call a new one: this is the tracker
            # still finding the record's tempo, so it becomes the reference
            # rather than a change waiting for MIN_TRACK_S to pass (#67).
            self._tempo_ref = self._tempo_new
            self._tempo_new = None
            self._tempo_new_since = None
            return False
        return True

    def _confirm(self, now: float, window: Optional[np.ndarray], cause: str = "harmony") -> None:
        self.track_id += 1
        self.changed = True
        self.transition = 1.0
        self.cause = cause
        self._reset_timbre()
        heard = list(self._pending)
        if window is not None:
            heard.append(window)
        self._profile_sum = np.sum(heard, axis=0) if heard else np.zeros(12)
        self._profile_seconds = len(heard) * self.UPDATE_S
        self._pending = []
        self._novel_since = None
        self._away_since = None
        self._drifted = False
        self._track_start = now
        if self._tempo_new is not None:
            self._tempo_ref = self._tempo_new
        self._tempo_new = None
        self._tempo_new_since = None
