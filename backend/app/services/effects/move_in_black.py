"""
D10: move in black
==================

When the automatic look engine (the live renderer's look library) takes a new
look, every moving head is asked for a new position and, on a phrase line, a
new colour. A head that is lit when that happens would be seen swinging across
the room and changing colour. Move in black stops that:

* **Dark: move now.** A head whose intensity is exactly 0 on the frame that
  goes out (after the D7 mix, and the grand master or blackout) starts toward
  its new position and takes its new colour on that frame, so the move is made
  while nobody can see it. "Exactly 0" is the engine's level of 0.0, which the
  output stage always sends as DMX 0 (it only limits rises), or a master of 0.
* **Lit: wait.** A lit head keeps running the look it is showing - the old
  movement keeps moving, it does not freeze - and keeps its colour, until the
  first frame it is dark.
* **Waited too long: fade.** After `max_wait_beats` (2 by default, counted on
  the beat clock) it moves anyway, through the renderer's existing glide (no
  head is ever asked to turn faster than it can, `live_moves`), and its colour
  crosses over one beat. A stopped beat clock cannot hold a head for ever: the
  wait also ends after `max_wait_beats` seconds.

Nothing here touches intensity: the dimmer bytes go out on the same frame as
before, so move in black adds no latency to the light. The head's travel is
still the head's: a dark frame starts the glide, and a head that is lit again
before it arrives is seen finishing it (a real move in black needs a dark gap
as long as the travel).

The first look of a show is not held (there is no position before it), and
nothing is held while the ambient hold or the idle look have the rig.

`MoveSettings` also carries the D10 link switch (`link_enabled`), so the two
D10 settings are read and written together.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

MAX_WAIT_DEFAULT_BEATS = 2.0
MAX_WAIT_MIN_BEATS = 0.25
MAX_WAIT_MAX_BEATS = 16.0
COLOUR_FADE_BEATS = 1.0
# A stopped beat clock: the wait ends after this many seconds per beat of it.
SECONDS_PER_WAIT_BEAT = 1.0

RGB = Tuple[float, float, float]


@dataclass
class MoveSettings:
    mib_enabled: bool = True
    max_wait_beats: float = MAX_WAIT_DEFAULT_BEATS
    link_enabled: bool = True


@dataclass
class HeldLook:
    """What a waiting head keeps showing: the look it had, and when the new one was asked for."""

    pattern: Optional[str]           # the movement it keeps running; None: only its colour is held
    motion: object = None            # live_looks.SectionMotion
    speed: float = 1.0
    amp: float = 1.0
    colour: Optional[RGB] = None     # the base colour before the recolour
    section: Optional[str] = None    # the section whose palette narrative it keeps
    since_beats: float = 0.0
    since_time: float = 0.0


@dataclass
class Fade:
    start_beats: float
    start_time: float
    colour: RGB                      # the colour it was showing when the wait ran out


@dataclass
class MoveInBlack:
    settings: MoveSettings = field(default_factory=MoveSettings)
    held: Dict[str, HeldLook] = field(default_factory=dict)
    fades: Dict[str, Fade] = field(default_factory=dict)
    # This frame, per waiting head: (position before this frame, the new look's
    # target, frame time step). Filled by the renderer, read by `resolve`.
    frame: Dict[str, Tuple[Tuple[float, float], Tuple[float, float], float]] = field(default_factory=dict)
    # This frame, per waiting head: the colour the new look would give it.
    frame_colour: Dict[str, RGB] = field(default_factory=dict)
    shown_colour: Dict[str, RGB] = field(default_factory=dict)
    moved_in_black: int = 0
    moved_after_wait: int = 0

    # --- settings -----------------------------------------------------------

    def configure(self, mib_enabled: Optional[bool] = None, max_wait_beats: Optional[float] = None,
                  link_enabled: Optional[bool] = None) -> MoveSettings:
        """Change any of the settings. Refuses a wait outside 0.25-16 beats, changing nothing."""
        if max_wait_beats is not None:
            try:
                wait = float(max_wait_beats)
            except (TypeError, ValueError):
                wait = float("nan")
            if not (math.isfinite(wait) and MAX_WAIT_MIN_BEATS <= wait <= MAX_WAIT_MAX_BEATS):
                raise ValueError(f"max wait must be {MAX_WAIT_MIN_BEATS:g} to {MAX_WAIT_MAX_BEATS:g} beats")
            self.settings.max_wait_beats = wait
        if mib_enabled is not None:
            self.settings.mib_enabled = bool(mib_enabled)
            if not mib_enabled:
                self.release_all()
        if link_enabled is not None:
            self.settings.link_enabled = bool(link_enabled)
        return self.settings

    # --- holding ------------------------------------------------------------

    def hold(self, fid: str, look: HeldLook) -> None:
        """A head is asked for a new look. It keeps the one it shows (the oldest, if asked twice)."""
        if not self.settings.mib_enabled:
            return
        current = self.held.get(fid)
        if current is None:
            self.fades.pop(fid, None)
            self.held[fid] = look
        elif current.pattern is None and look.pattern is not None:
            # Only its colour was held: now its movement is too, from the same moment.
            look.colour = current.colour if current.colour is not None else look.colour
            look.section = current.section or look.section
            look.since_beats, look.since_time = current.since_beats, current.since_time
            self.held[fid] = look

    def hold_colour(self, fid: str, colour: RGB, section: str, beats: float, now: float) -> None:
        """A recolour on its own (no new look): the head keeps its colour until dark."""
        if not self.settings.mib_enabled:
            return
        current = self.held.get(fid)
        if current is None:
            self.fades.pop(fid, None)
            self.held[fid] = HeldLook(pattern=None, colour=colour, section=section,
                                      since_beats=beats, since_time=now)
        elif current.colour is None:
            current.colour = colour
            current.section = section

    def release_all(self) -> None:
        self.held.clear()
        self.fades.clear()
        self.frame.clear()
        self.frame_colour.clear()

    @property
    def moving_heads_held(self) -> bool:
        return any(h.pattern is not None for h in self.held.values())

    def waiting(self) -> List[str]:
        return sorted(self.held)

    # --- deciding -----------------------------------------------------------

    def expired(self, look: HeldLook, beats: float, now: float) -> bool:
        wait = self.settings.max_wait_beats
        return beats - look.since_beats >= wait - 1e-9 or now - look.since_time >= wait * SECONDS_PER_WAIT_BEAT

    def resolve(self, levels: Dict[str, Optional[float]], master: float, beats: float,
                now: float) -> Tuple[List[str], List[str]]:
        """Decide every waiting head on this frame: (move now in black, move now after the wait).

        `levels`: each waiting head's intensity on the frame going out (None:
        the head is gone). Both lists are released from the hold here.
        """
        dark_now: List[str] = []
        timed_out: List[str] = []
        for fid, look in list(self.held.items()):
            level = levels.get(fid)
            if level is None:
                del self.held[fid]
                continue
            if master <= 0.0 or level <= 0.0:
                dark_now.append(fid)
                self.moved_in_black += 1
                del self.held[fid]
            elif self.expired(look, beats, now):
                timed_out.append(fid)
                self.moved_after_wait += 1
                if look.colour is not None and fid in self.shown_colour:
                    self.fades[fid] = Fade(beats, now, self.shown_colour[fid])
                del self.held[fid]
        return dark_now, timed_out

    def fade_weight(self, fid: str, beats: float, now: float) -> Optional[Tuple[RGB, float]]:
        """For a head crossing to its new colour after a wait: (the old colour, how far across, 0-1)."""
        fade = self.fades.get(fid)
        if fade is None:
            return None
        w = max((beats - fade.start_beats) / COLOUR_FADE_BEATS,
                (now - fade.start_time) / (COLOUR_FADE_BEATS * SECONDS_PER_WAIT_BEAT))
        if w >= 1.0:
            del self.fades[fid]
            return None
        return fade.colour, max(0.0, w)

    def status(self) -> Dict:
        return {
            "enabled": self.settings.mib_enabled,
            "max_wait_beats": self.settings.max_wait_beats,
            "waiting": len(self.held),
            "waiting_fixtures": self.waiting(),
            "fading_colour": len(self.fades),
            "moved_in_black": self.moved_in_black,
            "moved_after_wait": self.moved_after_wait,
        }
