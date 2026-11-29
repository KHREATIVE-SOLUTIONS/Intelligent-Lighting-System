"""
External Beat Grid
==================

Where an external beat source's beats fall: beat `n` of the running count
landed at `t`, and beats are `period` seconds apart. Shared by every external
source (the Pro DJ Link booth, MIDI clock) so they phase-lock the engine the
same way.

Each beat's arrival is compared with where the grid said it would land. A
miss this small is network, USB or scheduler jitter: the grid moves a share
of the way towards it, so a few ms of jitter never reaches the lights. A
bigger miss is the DJ (a jog nudge, a hot cue, a new master deck, a restart)
and the grid re-anchors on that beat at once, bumping `epoch`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Hashable, Optional

PHASE_JITTER_S = 0.035
PHASE_SMOOTHING = 0.3
# Tempo moves smaller than this are wobble and get smoothed; anything larger
# is a real change and is taken at once.
SNAP_RATIO = 0.03
PERIOD_SMOOTHING = 0.35
# A source that has let this many of its own beats go by has stopped.
HANDOVER_BEATS = 2.2


@dataclass
class BeatGrid:
    """One source's beat grid. `key` says whose grid it is (a deck number,
    a MIDI port); a beat from another key always re-anchors."""

    key: Optional[Hashable] = None
    t: Optional[float] = None
    n: int = 0
    period: float = 0.5
    epoch: int = 0  # bumped by every re-anchor (new deck, tempo, jump)

    def update(
        self, key: Hashable, count: int, now: float, target: float, tempo_jump: bool = False
    ) -> None:
        """Fold one beat (`count` of the running count, arriving at `now`,
        `target` seconds to the next beat) into the grid."""
        fresh_grid = (
            self.t is None
            or self.key != key
            or tempo_jump
            or abs(target / self.period - 1.0) > SNAP_RATIO
            # The source stopped and started again: the old grid means nothing.
            or now - self.t > HANDOVER_BEATS * self.period
        )
        if not fresh_grid:
            period = self.period
            predicted = self.t + (count - self.n) * period
            # Against the nearest grid beat, so a dropped beat or a bar count
            # that moved is not a timing miss.
            miss = now - predicted
            miss = ((miss / period + 0.5) % 1.0 - 0.5) * period
            if abs(miss) <= PHASE_JITTER_S:
                self.t = (now - miss) + miss * PHASE_SMOOTHING
                self.n = count
                self.period = period + (target - period) * PERIOD_SMOOTHING
                return
        # A new source, a real tempo change, or the beat landed somewhere the
        # grid did not expect: take this beat as the grid at once.
        self.anchor(key, count, now, target)

    def anchor(self, key: Hashable, count: int, t: float, period: float) -> None:
        """Beat `count` is at `t`, `period` seconds apart, from now on. A
        source that already knows its grid (tap tempo) sets it directly."""
        if self.t is not None:
            self.epoch += 1
        self.key = key
        self.t = t
        self.n = count
        self.period = period

    def forget(self) -> None:
        """Drop the grid (the source stopped). The next beat anchors afresh
        and counts as a re-anchor."""
        if self.t is not None:
            self.key = None

    def holds(self, key: Hashable, last_beat_t: Optional[float], now: float) -> bool:
        """The grid is `key`'s and its last beat is recent enough to steer by."""
        return (
            self.t is not None
            and self.key == key
            and last_beat_t is not None
            and now - last_beat_t <= HANDOVER_BEATS * self.period
        )

    def position(self, now: float) -> float:
        """The running count at `now`, with its fraction."""
        return self.n + (now - self.t) / self.period
