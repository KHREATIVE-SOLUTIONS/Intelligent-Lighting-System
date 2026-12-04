"""D8: strobe and flash safety.

One switch and one cap for every strobe the show can make.

* **Off by default.** `enabled` starts False and is remembered across
  restarts. While it is off nothing strobes: the engine asks for no strobe
  (not on a shutter, not by flicking a dimmer) and the G2 output stage sends
  every shutter and strobe byte it can read as that channel's open value,
  whoever wrote it. Switching it on is an explicit call.
* **It can only tighten.** On, a strobe still needs everything it needed
  before: the strobe layer switched on, a venue profile that allows strobing,
  no camera mode. The stage's flash limit is not touched by anything here.
* **A clamped rate.** A strobe's rate in Hz is never above the lowest of:
  the configured cap (`cap_hz`, default 10), the hard maximum (20), half the
  output tick (a 40 Hz tick cannot show more than 20 flashes a second), and
  the venue's own flash cap (`strobe_hz_cap`). The venue's cap is included
  because the flash limiter cannot see a shutter strobe; leaving it out would
  let a shutter flash faster than the venue allows a dimmer to.

A strobe is driven on the fixture's shutter or strobe channel where its
profile has a plain strobe range that can run at the rate (channel_ranges),
and by the dimmer, under the stage's flash limit as before, where it has not.

This module holds the settings and the arithmetic. The engine asks it for the
rate (`EffectsEngine.strobe_armed`, `_drive_strobe`); the stage enforces it on
the wire (`OutputStage.set_strobe_limit`).
"""

from __future__ import annotations

import json
import logging
import math
import os
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

FILENAME = "strobe_safety.json"

DEFAULT_ENABLED = False
DEFAULT_CAP_HZ = 10.0
# The cap cannot be configured above this, whatever is asked.
HARD_MAX_HZ = 20.0
MIN_CAP_HZ = 0.5
# The output tick runs at 30 to 44 Hz depending on the node. Until the
# transmitter says which, the slow end is assumed.
DEFAULT_TICK_HZ = 30.0
# How long after its last strobing frame the status still says STROBING, so a
# status poll sees a strobe window shorter than its own interval.
STATUS_HOLD_S = 1.0


def _rate(value: Any, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number")
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a number")
    return number


class StrobeSafety:
    """The strobe switch, the rate cap, and what is strobing now."""

    def __init__(self, enabled: bool = DEFAULT_ENABLED, cap_hz: float = DEFAULT_CAP_HZ,
                 tick_hz: float = DEFAULT_TICK_HZ) -> None:
        # Where the settings are remembered. None (the default, and every
        # test): nowhere.
        self.persist_dir: Optional[Path] = None
        self.enabled = bool(enabled)
        self.cap_hz = DEFAULT_CAP_HZ
        self.tick_hz = DEFAULT_TICK_HZ
        self.set_cap_hz(cap_hz)
        self.set_tick_hz(tick_hz)
        # What the last frames did, for the status.
        self._active_hz = 0.0
        self._active_shutters = 0
        self._active_dimmers = 0
        self._active_at: Optional[float] = None

    # --- settings -----------------------------------------------------------

    def set_enabled(self, enabled: bool) -> bool:
        self.enabled = bool(enabled)
        self.save()
        return self.enabled

    def set_cap_hz(self, cap_hz: Any) -> float:
        """Set the cap. Refused outside MIN_CAP_HZ..HARD_MAX_HZ, never clipped
        silently: an operator who asks for 50 should hear that it was not set."""
        value = _rate(cap_hz, "cap_hz")
        if not MIN_CAP_HZ <= value <= HARD_MAX_HZ:
            raise ValueError(f"cap_hz must be between {MIN_CAP_HZ:g} and {HARD_MAX_HZ:g} Hz")
        self.cap_hz = value
        self.save()
        return value

    def set_tick_hz(self, tick_hz: Any) -> float:
        """The output tick. Unreadable or not positive: the slow default."""
        try:
            value = _rate(tick_hz, "tick_hz")
        except ValueError:
            value = DEFAULT_TICK_HZ
        self.tick_hz = value if value > 0.0 else DEFAULT_TICK_HZ
        return self.tick_hz

    # --- the rate -----------------------------------------------------------

    def limits(self, venue_cap_hz: Optional[float] = None) -> Dict[str, float]:
        """Each thing that bounds the rate, by name."""
        out = {
            "cap_hz": float(self.cap_hz),
            "hard_max_hz": HARD_MAX_HZ,
            "tick_half_hz": float(self.tick_hz) / 2.0,
        }
        if venue_cap_hz is not None:
            try:
                venue = float(venue_cap_hz)
            except (TypeError, ValueError):
                venue = 0.0
            out["venue_cap_hz"] = venue if math.isfinite(venue) and venue > 0.0 else 0.0
        return out

    def effective_max_hz(self, venue_cap_hz: Optional[float] = None) -> float:
        """The fastest any strobe may run: the lowest of the limits."""
        return max(0.0, min(self.limits(venue_cap_hz).values()))

    def clamp(self, requested_hz: Any, venue_cap_hz: Optional[float] = None) -> float:
        """The rate a request is allowed to run at. 0.0: no strobe.

        Does not look at `enabled`: whether a strobe may run at all is the
        engine's one predicate (`strobe_armed`), which also knows the venue.
        """
        try:
            wanted = _rate(requested_hz, "rate")
        except ValueError:
            return 0.0
        if wanted <= 0.0:
            return 0.0
        return min(wanted, self.effective_max_hz(venue_cap_hz))

    # --- what is strobing ---------------------------------------------------

    def note_frame(self, now: float, hz: float, shutters: int, dimmers: int) -> None:
        """One frame went out with this strobe on it (hz 0: none)."""
        if hz > 0.0 and (shutters or dimmers):
            self._active_hz = float(hz)
            self._active_shutters = int(shutters)
            self._active_dimmers = int(dimmers)
            self._active_at = float(now)

    def clear_activity(self) -> None:
        self._active_at = None
        self._active_hz = 0.0
        self._active_shutters = self._active_dimmers = 0

    def strobing(self, now: float) -> bool:
        return self._active_at is not None and 0.0 <= float(now) - self._active_at <= STATUS_HOLD_S

    def status(self, now: float, *, armed: bool, venue_cap_hz: Optional[float] = None,
               blocked_by: Optional[str] = None) -> Dict[str, Any]:
        """`armed` is the engine's predicate: enabled here and allowed by the venue."""
        strobing = bool(armed) and self.strobing(now)
        state = "strobing" if strobing else ("armed" if armed else "off")
        return {
            "enabled": self.enabled,
            "armed": bool(armed),
            "state": state,
            "blocked_by": None if armed else (blocked_by if self.enabled else "strobe is switched off"),
            "cap_hz": float(self.cap_hz),
            "effective_max_hz": round(self.effective_max_hz(venue_cap_hz), 3),
            "limits": {name: round(value, 3) for name, value in self.limits(venue_cap_hz).items()},
            "hard_max_hz": HARD_MAX_HZ,
            "min_cap_hz": MIN_CAP_HZ,
            "tick_hz": float(self.tick_hz),
            "strobing": strobing,
            "active_hz": round(self._active_hz, 2) if strobing else 0.0,
            "shutter_fixtures": self._active_shutters if strobing else 0,
            "dimmer_fixtures": self._active_dimmers if strobing else 0,
            "defaults": {"enabled": DEFAULT_ENABLED, "cap_hz": DEFAULT_CAP_HZ},
        }

    # --- remembered across restarts -----------------------------------------

    def save(self) -> None:
        """Best effort: a read-only disk must not stop the show."""
        if self.persist_dir is None:
            return
        path = Path(self.persist_dir) / FILENAME
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"enabled": self.enabled, "cap_hz": self.cap_hz}))
            os.replace(tmp, path)
        except Exception as e:
            logger.warning("Could not save strobe safety settings to %s: %s", path, e)

    def load(self, data_dir: Path) -> None:
        """Take the remembered settings and remember changes there from now on.

        A missing file is the safe default: off, at the default cap. So is an
        unreadable one, and so is any single value in it that does not make
        sense: only a literal `true` switches strobes on.
        """
        self.persist_dir = None  # nothing below may write
        path = Path(data_dir) / FILENAME
        enabled, cap = DEFAULT_ENABLED, DEFAULT_CAP_HZ
        try:
            raw = json.loads(path.read_text())
            if isinstance(raw, dict):
                enabled = raw.get("enabled") is True
                try:
                    value = float(raw.get("cap_hz"))
                    if math.isfinite(value) and MIN_CAP_HZ <= value <= HARD_MAX_HZ:
                        cap = value
                except (TypeError, ValueError):
                    pass
        except FileNotFoundError:
            pass
        except Exception as e:
            logger.warning("Ignoring unreadable strobe safety settings at %s: %s", path, e)
        self.enabled = enabled
        self.cap_hz = cap
        self.persist_dir = Path(data_dir)
