"""
Tempo Tracker
=============

Finds the tempo a lighting operator would count, from the audio itself.

The beat detector in `AudioAnalyzer` estimates tempo from the gaps between the
beats it fires, and the engine's clock only ever sees one loudness value per
analysis block. Both are blind to *which* drum is hitting, so both get the
metrical level wrong on anything that is not four-on-the-floor: drum and bass
locks to 3/4 of its tempo, half-time trap to 3/4 or 4/3, hip-hop to double.
Measured on genre-shaped drum patterns before this module existed, median over
the second half of each track:

    ==================  =====  =========  ======
    material            true   analyser   engine
    ==================  =====  =========  ======
    drum and bass        174     1.01x     0.75x
    half-time trap       150     1.34x     0.74x
    half-time            140     1.37x     1.00x
    hip-hop              92      2.00x     2.00x
    four-on-the-floor    128     1.04x     1.00x
    ==================  =====  =========  ======

What separates the levels is the snare. In almost all popular music the snare
lands on the backbeat (beats 2 and 4) or, in half-time, once a bar on beat 3.
So the mid band is periodic at two (or four) beats and *not* at one, which is
true at the real tempo and false at its double, half, and 3/4 neighbours.

Method, every `UPDATE_S` over the last `WINDOW_S` of audio:

1. Log-magnitude spectral flux on overlapping frames (86 frames/s at 44.1 kHz,
   four per analysis block) in three bands: kick, snare/body, hats.
2. The autocorrelation of each band, and of their standardised sum.
3. Every candidate tempo from `MIN_BPM` to `MAX_BPM` is scored as

       prior(bpm) * pulse(L) * (1 + BACKBEAT_GAIN * backbeat(L)) * bar(L) * sub(L)

   where `L` is the beat period in frames and

   - `pulse` is the summed envelope's autocorrelation at `L`;
   - `backbeat` is how much more periodic the mid band is at `2L` than at any
     shorter period (or at `4L` than at `2L`, for half-time);
   - `bar` is how well the whole kit, and the kick alone, repeat at `4L`, which
     is what rules out the 3/4 and 2/3 neighbours;
   - `sub` checks that `L` is a whole number of hat-grid steps (1, 2, 3, 4,
     6 or 8 of them), measured from the hat band's own shortest strong period.

   The prior is the usual log-normal tempo preference. It only decides between
   levels the drums leave genuinely ambiguous: a boom-bap beat at 87 and a
   half-time beat at 174 are the same pattern, and this picks 87.

On 132 generated tracks (sixteen drum styles in eight variations each, from
-12 to +6 dB, with and without bass and chord parts, plus the harness's click,
dense, tempo-change and drop tracks) this lands within 3% of the counted tempo
on all 132, and on 64 of 64 held-out tracks played through it as a stream.
Pad-only and noise-only input publish no tempo at all.

The published tempo is held (task #59; see `_update`). It is first published
when two estimates agree on it, at about 4 s, at the level most of them name
(#68); for 4 s after that both windows agreeing on another level corrects it. It changes to an unrelated tempo
(128 to 174) when the last `RECENT_S` alone names it for a second, with no hole
in that window and the old pulse gone from it: about 3 s after the change, and
the history before is dropped so no blend of the two is ever scored. Its 3:2
and 4:3 relatives take the long window's sustained preference, and its double
or half eight unbroken, confident seconds of it. A fill, a break, a dropped
bar or a little noise only lowers the confidence.
"""

import math
from collections import deque
from typing import Dict, Optional, Tuple

import numpy as np


class TempoTracker:
    """Streaming multi-band tempo estimator. Feed it audio with `push`."""

    MIN_BPM = 60.0
    MAX_BPM = 200.0
    WINDOW_S = 8.0
    # The first estimate comes from this much history, unpublished: the first
    # tempo is published when the next estimate (at about 4 s) agrees with it.
    MIN_HISTORY_S = 3.5
    # The least confidence an estimate needs to take part in that agreement as
    # the partner; the one published needs `MIN_CONFIDENCE` and this much
    # history.
    FIRST_MIN_CONFIDENCE = 0.25
    PUBLISH_HISTORY_S = 4.0
    UPDATE_S = 0.5

    # Band edges in Hz. Kick fundamentals, then snare body and crack (the kick's
    # click lands here too, but only at beat rate), then hats and cymbals.
    BANDS: Dict[str, Tuple[float, Optional[float]]] = {
        "low": (30.0, 150.0),
        "mid": (150.0, 5000.0),
        "high": (5000.0, None),
    }

    PRIOR_BPM = 125.0
    PRIOR_WIDTH = 0.45         # natural-log units, about 0.65 of an octave
    BACKBEAT_GAIN = 3.0
    # Share of the score the bar and subdivision checks control; the rest is a
    # floor so material without hats, or without a repeating bar, still scores.
    BAR_WEIGHT = 0.8
    SUBDIVISION_WEIGHT = 0.8
    # Hat grid: searched between these periods, trusted above this correlation.
    TATUM_RANGE_S = (0.06, 0.40)
    TATUM_MIN = 0.3
    TATUM_TOLERANCE = 0.06
    # How readily a beat is that many hat steps long. Hats on the beat itself
    # are less usual than on eighths or sixteenths; six and eight cover a
    # sixteenth-note grid under a half-time beat.
    SUBDIVISIONS = {1: 0.6, 2: 1.0, 3: 0.9, 4: 1.0, 6: 0.5, 8: 0.5}
    GRID_STEP = 1.005          # candidate spacing, 0.5%
    GRID_MARGIN = 1.05         # the grid runs this far past MIN_BPM and MAX_BPM

    # Same tempo, for hysteresis and for picking the runner-up.
    SAME_TEMPO_RATIO = 1.04
    SMOOTHING = 0.3
    # Tempo stability. The long window picks the metrical level well but holds
    # an old tempo for most of its length after a real change, and while it
    # holds both it can score a blend of them (2/3 of 174 on the way from 128).
    # So a change is noticed on the last `RECENT_S` alone (the shortest history
    # the tracker publishes from at all), and the long window is consulted only
    # to correct the level, which takes a long, unbroken win.
    RECENT_S = 4.0
    # Metrical relatives. Double and half (`_octave`, at `_same`'s tolerance)
    # are the same pulse counted at another level, never a new tempo. 3:2 and
    # 4:3 (within `FAMILY_TOLERANCE`) are
    # what a short window tends to score at slow tempos (2/3 of 90 on a 4 s
    # window, which holds a bar and a half) and what a window holding two
    # tempos scores (2/3 of 174 on the way from 128). A DJ can really move 90
    # to 120, so they are a change, but only one the long window hears for a
    # sustained time. 128 to 174 is 1.36, clear of 4/3.
    RATIO_RELATIVES = (1.5, 2.0 / 3.0, 4.0 / 3.0, 0.75)
    FAMILY_TOLERANCE = 0.012
    # Updates in a row the recent window must name one new, unrelated tempo
    # before it is published: 1 s, so a change is followed in about 3 s.
    CHANGE_UPDATES = 2
    # Updates in a row the long window must prefer a 3:2 or 4:3 relative.
    RATIO_LEVEL_UPDATES = 3
    # Updates in a row the long window must prefer the double or half before
    # the level moves: 8 s, the window's own length, so a fill, a break or one
    # bar of half-time cannot flip it.
    LEVEL_UPDATES = 16
    # And only an update this confident counts towards it. On material whose
    # level is genuinely ambiguous (half-time drum and bass scores both 87 and
    # 174 near 0.4) the level first published is kept: a level that is merely
    # as likely is no reason to move the show.
    LEVEL_MIN_CONFIDENCE = 0.6
    # The recent window is not trusted to name a change while it holds a hole:
    # a stretch longer than `HOLE_BEATS` beats with no strong onset in it (a
    # dropped bar, a breakdown with only a pad left). A strong onset is a frame
    # at least `HOLE_ONSET_SHARE` of the whole history's loudest (its 99th
    # percentile). Even a bare click has one every beat, so steady material
    # never has a hole.
    HOLE_BEATS = 2.0
    HOLE_ONSET_SHARE = 0.25
    # And a change is only taken once the recent window has stopped hearing
    # the held tempo: its score there (or at the double or half) is under this
    # share of its best. After a real change the old pulse is gone from it
    # (measured at most 0.39 when the change was taken); a dropped bar under
    # noise only lets a fluke edge ahead of a held tempo still heard at 0.5-1.
    HELD_SUPPORT_MAX = 0.45
    # Just after a change the new level was chosen on a window that still held
    # some of the old tempo. For this many updates, both windows agreeing on
    # the double or half for `CHANGE_UPDATES` in a row is enough to correct it.
    PROVISIONAL_UPDATES = 8
    # A winning score this high counts as a fully clear drum pattern.
    STRONG_SCORE = 0.2
    # Below this the estimate is not published at all. Drum material scores
    # 0.85 or more; a sustained pad or broadband noise peaks around 0.17.
    MIN_CONFIDENCE = 0.35
    # Frames quieter than this (mean log-magnitude) are treated as silence.
    SILENCE_LEVEL = 0.02

    _BLUR = np.array([1.0, 4.0, 6.0, 4.0, 1.0]) / 16.0

    def __init__(self, sample_rate: int = 44100, hop: int = 512, frame: int = 1024):
        self.hop = int(hop)
        self.frame = int(frame)
        self._window = np.hanning(self.frame).astype(np.float32)
        self.sample_rate = 0
        self.set_sample_rate(sample_rate)

    # ------------------------------------------------------------------ setup

    def set_sample_rate(self, sample_rate: int) -> None:
        rate = int(sample_rate)
        if rate <= 0 or rate == self.sample_rate:
            return
        self.sample_rate = rate
        self.fps = rate / float(self.hop)
        freqs = np.fft.rfftfreq(self.frame, 1.0 / rate)
        self._masks = {}
        for name, (low, high) in self.BANDS.items():
            mask = freqs >= low
            if high is not None:
                mask &= freqs < high
            self._masks[name] = mask
        # Scored a little past both ends of the range, so every tempo in it is
        # an interior bin: a best score on the grid's edge is a slope running
        # off it, not a peak, and is no estimate (see `estimate`).
        # The bins in the range are exactly those of `MIN_BPM * GRID_STEP**k`;
        # near-ties between levels (a bare click at 170 reads 85 and 170 within
        # 1%) are decided by where the bins fall, so they are not moved.
        step = math.log(self.GRID_STEP)
        extra = int(math.ceil(math.log(self.GRID_MARGIN) / step))
        top = int(math.log(self.MAX_BPM / self.MIN_BPM) / step)
        bpm = self.MIN_BPM * np.power(self.GRID_STEP, np.arange(-extra, top + extra + 1))
        self._cand_bpm = bpm
        self._cand_lag = self.fps * 60.0 / bpm
        self._prior = np.exp(-0.5 * (np.log(bpm / self.PRIOR_BPM) / self.PRIOR_WIDTH) ** 2)
        self.reset()

    def reset(self) -> None:
        """Forget everything heard so far."""
        size = int(round(self.WINDOW_S * self.fps))
        self._env = {name: deque(maxlen=size) for name in self.BANDS}
        self._frame_buf = np.zeros(self.frame, dtype=np.float32)
        self._pending = np.zeros(0, dtype=np.float32)
        self._prev_mag: Optional[np.ndarray] = None
        self._frames_since_update = 0
        self._candidate: Optional[float] = None
        self._candidate_wins = 0
        self._candidate_seen = []
        self._level: Optional[float] = None
        self._level_wins = 0
        self._provisional = 0
        self._first: Optional[Tuple[float, float]] = None
        self._last_score: Optional[np.ndarray] = None
        self.bpm: Optional[float] = None
        self.confidence = 0.0
        self.raw_bpm: Optional[float] = None
        self.raw_confidence = 0.0

    # --------------------------------------------------------------- streaming

    def push(self, samples: np.ndarray) -> bool:
        """Add mono samples. Returns True when the estimate was refreshed."""
        data = np.asarray(samples, dtype=np.float32).reshape(-1)
        if data.size == 0:
            return False
        if self._pending.size:
            data = np.concatenate([self._pending, data])
        hop = self.hop
        count = data.size // hop
        for i in range(count):
            self._add_hop(data[i * hop:(i + 1) * hop])
        self._pending = data[count * hop:].copy()

        update_every = max(1, int(round(self.UPDATE_S * self.fps)))
        if self._frames_since_update < update_every:
            return False
        self._frames_since_update = 0
        self._update()
        return True

    def _add_hop(self, hop_samples: np.ndarray) -> None:
        buf = self._frame_buf
        n = hop_samples.size
        buf[:-n] = buf[n:]
        buf[-n:] = hop_samples
        mag = np.log1p(100.0 * np.abs(np.fft.rfft(buf * self._window)))
        prev = self._prev_mag
        self._prev_mag = mag
        self._frames_since_update += 1
        if prev is None:
            return
        flux = np.maximum(0.0, mag - prev)
        silent = float(mag.mean()) < self.SILENCE_LEVEL
        for name, mask in self._masks.items():
            self._env[name].append(0.0 if silent else float(flux[mask].mean()))

    # -------------------------------------------------------------- estimation

    @staticmethod
    def _autocorr(envelope: np.ndarray) -> Optional[np.ndarray]:
        e = envelope - envelope.mean()
        n = e.size
        if n < 8 or float(np.dot(e, e)) < 1e-12:
            return None
        spectrum = np.fft.rfft(e, 2 * n)
        r = np.fft.irfft(spectrum * np.conj(spectrum))[:n]
        r = r / (n - np.arange(n))          # unbiased: long lags are not shrunk
        return r / r[0]

    @staticmethod
    def _at(r: Optional[np.ndarray], lags: np.ndarray) -> np.ndarray:
        """Linearly interpolated autocorrelation at fractional lags; 0 past the end."""
        if r is None:
            return np.zeros_like(lags)
        return np.interp(lags, np.arange(r.size), r, right=0.0)

    def _features(self, window_s: Optional[float] = None):
        """Autocorrelation of each band, and of their standardised sum.

        Over the whole history, or only its last `window_s` seconds.
        """
        length = len(self._env["mid"])
        if length < self.MIN_HISTORY_S * self.fps:
            return None
        if window_s is not None:
            length = min(length, int(round(window_s * self.fps)))
        # Onsets are one frame wide and a beat is rarely a whole number of
        # frames, so unsmoothed, the autocorrelation at a fractional lag is
        # split between two bins and reads at half strength while a lag that
        # happens to land on a whole frame reads full: three beats then
        # outscore one. A short blur makes the peaks wider than the rounding.
        bands = {name: np.convolve(np.asarray(env, dtype=np.float64)[-length:],
                                   self._BLUR, mode="same")
                 for name, env in self._env.items()}
        acf = {name: self._autocorr(env) for name, env in bands.items()}
        standardised = [
            (env - env.mean()) / env.std() for env in bands.values() if env.std() > 1e-9
        ]
        if not standardised:
            return None
        acf["all"] = self._autocorr(np.sum(standardised, axis=0))
        if acf["all"] is None:
            return None
        return acf

    def _tatum(self, r_high: Optional[np.ndarray]) -> Optional[float]:
        """The hat grid's period in frames: the shortest strong hat repeat."""
        if r_high is None:
            return None
        lo = max(2, int(self.fps * self.TATUM_RANGE_S[0]))
        hi = min(r_high.size - 2, int(self.fps * self.TATUM_RANGE_S[1]))
        if hi <= lo:
            return None
        seg = r_high[lo:hi + 1]
        peak = float(seg.max())
        if peak < self.TATUM_MIN:
            return None
        for i in range(1, seg.size - 1):
            if seg[i] >= seg[i - 1] and seg[i] >= seg[i + 1] and seg[i] >= 0.7 * peak:
                a, b, c = seg[i - 1], seg[i], seg[i + 1]
                denom = a - 2.0 * b + c
                shift = 0.5 * (a - c) / denom if denom < 0.0 else 0.0
                return lo + i + max(-0.5, min(0.5, shift))
        return None

    def _score(self, acf) -> Tuple[np.ndarray, np.ndarray]:
        """Score every candidate tempo. Returns (score, pulse)."""
        lag = self._cand_lag
        pulse = np.maximum(0.0, self._at(acf["all"], lag))
        mid = {k: self._at(acf["mid"], lag * k) for k in (2.0 / 3.0, 1.0, 4.0 / 3.0, 2.0, 4.0)}
        # The snare repeats every two beats (or four, in half-time) and on no
        # shorter period. "No shorter" includes two thirds of it: otherwise any
        # steady pulse in the mid band makes a backbeat at 3/2 of its period.
        backbeat = np.maximum(0.0, np.maximum(
            mid[2.0] - np.maximum(mid[1.0], mid[2.0 / 3.0]),
            mid[4.0] - np.maximum(mid[2.0], mid[4.0 / 3.0]),
        ))
        # A real beat makes a bar: the whole kit, and the kick on its own, repeat
        # every four beats. A 3/4 or 2/3 neighbour puts its "bar" at 3 or 6 real
        # beats, where the kick pattern does not line up.
        bar = 0.5 * (np.maximum(0.0, self._at(acf["all"], lag * 4.0))
                     + np.maximum(0.0, self._at(acf["low"], lag * 4.0)))
        # And the hat grid divides it evenly: a beat is two eighths or four
        # sixteenths (or three, swung), never five. That is what rules out 4/5
        # and 2/3 on straight four-on-the-floor, where every bar test passes.
        subdivision = np.ones_like(lag)
        tatum = self._tatum(acf["high"])
        if tatum is not None:
            q = lag / tatum
            n = np.round(q)
            fit = np.exp(-0.5 * ((q - n) / (self.TATUM_TOLERANCE * np.maximum(n, 1.0))) ** 2)
            per_beat = np.array([self.SUBDIVISIONS.get(int(k), 0.0) for k in n])
            subdivision = fit * per_beat
        score = (
            self._prior
            * pulse
            * (1.0 + self.BACKBEAT_GAIN * backbeat)
            * (self.BAR_WEIGHT * bar + (1.0 - self.BAR_WEIGHT))
            * (self.SUBDIVISION_WEIGHT * subdivision + (1.0 - self.SUBDIVISION_WEIGHT))
        )
        return score, pulse

    def estimate(self, window_s: Optional[float] = None) -> Tuple[Optional[float], float]:
        """Best tempo for the current window (or its last `window_s`), and a 0..1 confidence in it."""
        acf = self._features(window_s)
        if acf is None:
            return None, 0.0
        score, pulse = self._score(acf)
        self._last_score = score

        best = int(np.argmax(score))
        top = float(score[best])
        if top <= 0.0:
            return None, 0.0
        if best == 0 or best == score.size - 1:
            # Best at the very edge of the grid: a slope running off it, not a
            # peak. Under noise this read a steady 150 BPM click as "60.3".
            return None, 0.0

        # Parabolic refinement on the log-spaced grid.
        bpm = float(self._cand_bpm[best])
        if 0 < best < score.size - 1:
            a, b, c = score[best - 1], score[best], score[best + 1]
            denom = a - 2.0 * b + c
            if denom < 0.0:
                shift = max(-0.5, min(0.5, 0.5 * (a - c) / denom))
                bpm *= self.GRID_STEP ** shift
        if not (self.MIN_BPM / 1.01 <= bpm <= self.MAX_BPM * 1.01):
            return None, 0.0  # a peak in the margin is outside the range counted

        # Confidence: how strong the winning score is in absolute terms (a drum
        # kit scores 0.2-0.3, a sustained pad under 0.03), times how far ahead
        # of the best tempo that is not this one it stands.
        ratio = self._cand_bpm / bpm
        distinct = (ratio > self.SAME_TEMPO_RATIO) | (ratio < 1.0 / self.SAME_TEMPO_RATIO)
        # Rivals only from the range counted, not the grid's margin.
        distinct &= (self._cand_bpm >= self.MIN_BPM) & (self._cand_bpm <= self.MAX_BPM)
        rival = float(score[distinct].max()) if np.any(distinct) else 0.0
        margin = max(0.0, min(1.0, 2.0 * (top - rival) / top))
        strength = max(0.0, min(1.0, top / self.STRONG_SCORE))
        return bpm, strength * (0.25 + 0.75 * margin)

    def _same(self, a: float, b: float) -> bool:
        ratio = a / b
        return 1.0 / self.SAME_TEMPO_RATIO < ratio < self.SAME_TEMPO_RATIO

    def _relative(self, a: float, b: float, ratios) -> bool:
        return any(abs(a / (b * r) - 1.0) < self.FAMILY_TOLERANCE for r in ratios)

    def _prior_at(self, bpm: float) -> float:
        return math.exp(-0.5 * (math.log(bpm / self.PRIOR_BPM) / self.PRIOR_WIDTH) ** 2)

    def _octave(self, a: float, b: float) -> bool:
        """Whether `a` is the double or half of `b`, at `_same`'s tolerance.

        Looser than the 3:2 and 4:3 test: nothing else lies near an octave,
        and a level read a little off (63 for 64) is still the same pulse.
        """
        return self._same(a, 2.0 * b) or self._same(a, 0.5 * b)

    def _support(self, score: Optional[np.ndarray], bpm: float) -> float:
        """How much a window's `score` hears `bpm` (or its double or half): its
        best score within 2% of it, as a share of the window's top score."""
        if score is None:
            return 0.0
        top = float(score.max())
        if top <= 0.0:
            return 0.0
        near = np.zeros(score.size, dtype=bool)
        for level in (bpm, 2.0 * bpm, 0.5 * bpm):
            near |= np.abs(np.log(self._cand_bpm / level)) < 0.02
        return float(score[near].max()) / top if np.any(near) else 0.0

    def _recent_has_hole(self, bpm: float) -> bool:
        """Whether the recent window holds a stretch with no strong onset in it
        longer than `HOLE_BEATS` beats at `bpm` (the slower of the held tempo
        and the one challenging it, so a real change to a slow click, whose
        clicks are a long beat apart, is not a hole)."""
        frames = int(round(self.RECENT_S * self.fps))
        total = None
        for env in self._env.values():
            values = np.asarray(env, dtype=np.float64)
            total = values if total is None else total + values
        if total is None or total.size < frames:
            return True
        # Above the history's floor (its median flux): a noise bed's flux is as
        # high in a gap as anywhere, but it has no peaks. And measured against
        # the whole history's loudest onsets, not the recent window's own, so a
        # recent window holding only a breakdown's pad is one long hole.
        peaks = total - float(np.median(total))
        loud = float(np.percentile(peaks, 99.0))
        if loud <= 0.0:
            return True
        strong = np.flatnonzero(peaks[-frames:] >= self.HOLE_ONSET_SHARE * loud)
        edges = np.concatenate([[-1], strong, [frames]])
        longest = float(np.max(np.diff(edges))) / self.fps
        return longest > self.HOLE_BEATS * 60.0 / bpm

    def _same_pulse(self, a: float, b: float) -> bool:
        """The same tempo, or its double or half, at `_same`'s looser tolerance."""
        return self._same(a, b) or self._same(a, 2.0 * b) or self._same(a, 0.5 * b)

    def _keep_recent(self) -> None:
        """Forget the history before the recent window: it is the old tempo."""
        keep = int(round(self.RECENT_S * self.fps))
        for name, env in self._env.items():
            if len(env) > keep:
                self._env[name] = deque(list(env)[-keep:], maxlen=env.maxlen)

    def _update(self) -> None:
        """Publish a tempo, and move it only on a sustained, unambiguous change.

        Against the published tempo P:

        - the long window agrees with P: P follows it slowly (`SMOOTHING`);
        - the recent window, with no hole in it, names a tempo unrelated to P
          for `CHANGE_UPDATES` in a row: the music changed. That tempo is
          published and the history before the recent window is dropped, so
          the long window never scores a blend of the two. While the recent
          window still holds some of the old tempo it can flicker between the
          new tempo's levels, so those count as one candidate;
        - the long window prefers a 3:2 or 4:3 relative of P for
          `RATIO_LEVEL_UPDATES` in a row: a change between related tempos;
        - the long window prefers P's double or half: the level is only moved
          after `LEVEL_UPDATES` unbroken wins, or `CHANGE_UPDATES` with the
          recent window agreeing in the few seconds after a change.

        Anything else (a fill, a break, a dropped beat) holds P and only lowers
        its confidence. A held tempo whose confidence has decayed is still
        the tempo: when the drums come back they are judged against it like
        any estimate, so they cannot flip its level in one update.
        """
        bpm, confidence = self.estimate()
        self.raw_bpm, self.raw_confidence = bpm, confidence
        if self._provisional > 0:
            self._provisional -= 1

        if self.bpm is None:
            # The first tempo is published once two estimates in a row agree on
            # its pulse, and at the level of the more confident of the two. The
            # first comes from the shortest history there is, and on material
            # whose level is ambiguous (half-time drum and bass) one estimate
            # alone can name the level the long window then disagrees with for
            # good. Either may be a little under `MIN_CONFIDENCE` (a drum kit
            # often starts at 0.3), but one of them must reach it.
            # The partner may also be this update's estimate over only the last
            # `MIN_HISTORY_S`: other audio, so a fluke in the first second (a
            # noisy click read at 67.6 on its own first 3.5 s) delays nothing.
            # What is published must itself be a confident estimate from at
            # least `PUBLISH_HISTORY_S`: a pad or noise reads near 68 BPM on a
            # short window, at up to 0.35, and must never be published.
            if bpm is None or confidence < self.FIRST_MIN_CONFIDENCE:
                self._first = None
                return
            history = len(self._env["mid"]) / self.fps
            if confidence >= self.MIN_CONFIDENCE and history >= self.PUBLISH_HISTORY_S - 0.05:
                partners = [self._first] if self._first is not None else []
                if history >= self.MIN_HISTORY_S + self.UPDATE_S:
                    sub = self.estimate(self.MIN_HISTORY_S)
                    if sub[0] is not None and sub[1] >= self.FIRST_MIN_CONFIDENCE:
                        partners.append(sub)
                agreeing = [p for p in partners if self._same_pulse(bpm, p[0])]
                if agreeing:
                    # The level most of the agreeing estimates name, by their
                    # summed confidence (#68): one long-window read at half
                    # tempo, paired with two at the tempo, used to win as "the
                    # more confident" and was published (60.9 on a 122 BPM
                    # record) for the 8 s a level move takes.
                    reads = [(bpm, confidence)] + agreeing
                    self.bpm, self.confidence = max(
                        reads, key=lambda e: (sum(c for b, c in reads if self._same(b, e[0])), e[1]))
                    self._first = None
                    # The level was chosen on 4 s of audio: for a few seconds
                    # both windows agreeing on another level corrects it.
                    self._provisional = self.PROVISIONAL_UPDATES
                    return
            self._first = (bpm, confidence)
            return

        if bpm is None or confidence < self.MIN_CONFIDENCE:
            # Hold the last tempo, but say how little it is worth now.
            self.confidence *= 0.7
            self._candidate, self._candidate_wins = None, 0
            self._level, self._level_wins = None, 0
            return

        held = self.bpm
        recent, recent_conf = self.estimate(self.RECENT_S)
        if recent is not None and (recent_conf < self.MIN_CONFIDENCE
                                   or self._recent_has_hole(min(held, recent))):
            recent = None
        # What the recent window names, for confirming a level (#68). The
        # held-support test below counts the held tempo's double and half as
        # the held tempo, so it vetoed every octave correction it was meant
        # to confirm (a 61 published on a 122 record, both windows on 122).
        recent_level = recent
        if recent is not None and self._support(self._last_score, held) >= self.HELD_SUPPORT_MAX:
            recent = None

        # A change to an unrelated tempo, heard on the recent window alone.
        if (recent is not None and not self._same(recent, held) and not self._octave(recent, held)
                and not self._relative(recent, held, self.RATIO_RELATIVES)):
            if self._candidate is not None and self._same_pulse(recent, self._candidate):
                self._candidate_wins += 1
                self._candidate_seen.append((recent, recent_conf))
            else:
                self._candidate_wins = 1
                self._candidate_seen = [(recent, recent_conf)]
            self._candidate = recent
            if self._candidate_wins >= self.CHANGE_UPDATES:
                # The readings can be of different levels of the new pulse (128,
                # then 63 while the old tempo leaves the window): publish the one
                # best supported, by its confidence and the tempo prior.
                self.bpm, self.confidence = max(
                    self._candidate_seen, key=lambda e: e[1] * self._prior_at(e[0]))
                self._candidate, self._candidate_wins = None, 0
                self._level, self._level_wins = None, 0
                self._provisional = self.PROVISIONAL_UPDATES
                self._keep_recent()
                return
        else:
            self._candidate, self._candidate_wins = None, 0

        if self._same(bpm, held):
            self.bpm += (bpm - held) * self.SMOOTHING
            self.confidence += (confidence - self.confidence) * 0.5
            self._level, self._level_wins = None, 0
            return

        octave = self._octave(bpm, held)
        if octave and confidence < self.LEVEL_MIN_CONFIDENCE:
            self._level, self._level_wins = None, 0
            return
        if octave or self._relative(bpm, held, self.RATIO_RELATIVES):
            if self._level is not None and self._same(bpm, self._level):
                self._level_wins += 1
            else:
                self._level, self._level_wins = bpm, 1
            # Just after the first tempo or a change, both windows naming the
            # same other level (an octave, or 3:2 or 4:3: 60 published on an
            # 80 BPM record) for `CHANGE_UPDATES` in a row corrects it.
            confirmed = (self._provisional > 0 and recent_level is not None and self._same(recent_level, bpm)
                         and self._level_wins >= self.CHANGE_UPDATES)
            need = self.LEVEL_UPDATES if octave else self.RATIO_LEVEL_UPDATES
            if confirmed or self._level_wins >= need:
                self.bpm, self.confidence = bpm, confidence
                self._level, self._level_wins = None, 0
                self._provisional = 0
            # Another level of the same pulse says nothing against the tempo
            # itself: confidence is left as it is.
            return
        self._level, self._level_wins = None, 0
        # Disagreement is evidence against the published tempo.
        self.confidence *= 0.85
