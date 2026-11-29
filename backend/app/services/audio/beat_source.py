"""
Beat Source Selection
=====================

Where the engine's beat, BPM and downbeat come from: the audio analyser
(default), a Pro DJ Link booth network, or Auto (the booth while it is
sending beats, the audio otherwise). Only the beat fields switch. Energy,
bands, mood and onsets always come from the audio, because the booth network
does not carry the sound.

`BeatSelector.select` is called once per audio analysis block with that
block's beat result and returns the beat fields `EffectsEngine.update_audio`
takes. While the booth is in use and its beat grid is locked, that includes
a `PhaseRef`, and the engine's musical clock phase-locks to the CDJ beat
instead of the audio's onsets. Otherwise (and always on Audio) it is None
and the clock locks to the audio as before.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

from app.services.audio.prodjlink import ProDJLinkListener, ProDJLinkSource

AUDIO = "audio"
PRODJLINK = "prodjlink"
AUTO = "auto"
MODES = (AUDIO, PRODJLINK, AUTO)
DEFAULT_MODE = AUDIO
DEFAULT_BIND = "0.0.0.0"
# About two analysis blocks: a beat this recent is still "this block's" beat.
_FRESH_BEAT_S = 0.1
# Analysis blocks arrive about 21 times a second; a phase reference handed to
# the engine within this long means the clock is still being steered.
_PHASE_REF_RECENT_S = 0.5


def normalise_mode(value) -> str:
    mode = str(value or "").strip().lower().replace(" ", "").replace("_", "")
    if mode in ("prodjlink", "djlink", "link"):
        return PRODJLINK
    return mode if mode in MODES else DEFAULT_MODE


def listener_wanted(mode: str) -> bool:
    """The network is only listened to when the operator asked for it."""
    return normalise_mode(mode) in (PRODJLINK, AUTO)


@dataclass(frozen=True)
class PhaseRef:
    """Where the booth's beat grid is at the moment of the block.

    `position` is the running beat count with its fraction (whole numbers on
    the beat, a multiple of 4 on beat one), `period` seconds per beat.
    `at` is the `time.monotonic()` reading `position` is for, so the engine
    can compare it with its own clock at the same instant.
    `EffectsEngine.update_audio(beat_phase_ref=...)` steers its clock to it.
    """

    position: float
    period: float
    at: Optional[float] = None


@dataclass
class BeatFields:
    is_beat: bool
    beat_number: int
    bpm: float
    tempo_confidence: Optional[float]
    source: str  # which one actually supplied this block: "audio" or "prodjlink"
    # Set only while the booth is in use and its grid is locked; None hands
    # the clock's phase to the audio, exactly as with no booth at all.
    phase_ref: Optional[PhaseRef] = None


class BeatSelector:
    """Turns the chosen source into one block's beat fields.

    A booth beat lands between analysis blocks, so the source keeps a running
    count and a block reports a beat when the count moved since the last
    block. The count is the booth's: count % 4 == beat_in_bar - 1, the same
    convention as the analyser (beat one at residue 0).
    """

    def __init__(self, source: Optional[ProDJLinkSource] = None, mode: str = DEFAULT_MODE):
        self.source = source if source is not None else ProDJLinkSource()
        self.mode = normalise_mode(mode)
        self._seen_count: Optional[int] = None
        self.last_source = AUDIO
        # When a block last handed the engine a phase reference. The status
        # reports "phase locked" from this, not from the network alone: with
        # capture stopped nothing reaches the engine, so nothing is locked.
        self._phase_ref_t: Optional[float] = None

    def set_mode(self, mode: str) -> str:
        self.mode = normalise_mode(mode)
        if self.mode == AUDIO:
            self._phase_ref_t = None
        return self.mode

    def phase_locked(self, now: float) -> bool:
        """The engine's clock is being steered by the booth right now."""
        return (
            self.mode != AUDIO
            and self._phase_ref_t is not None
            and 0.0 <= now - self._phase_ref_t <= _PHASE_REF_RECENT_S
        )

    def _from_audio(self, audio_beat: dict) -> BeatFields:
        beat = audio_beat or {}
        return BeatFields(
            is_beat=bool(beat.get("is_beat", False)),
            beat_number=int(beat.get("beat_count", beat.get("beat_position", 1))),
            bpm=float(beat.get("bpm", 128.0)),
            tempo_confidence=beat.get("tempo_confidence"),
            source=AUDIO,
        )

    def select(self, audio_beat: dict, now: float) -> BeatFields:
        if self.mode == AUDIO:
            self.last_source = AUDIO
            return self._from_audio(audio_beat)

        snap = self.source.snapshot(now)
        if not snap.active:
            self._phase_ref_t = None
            if self.mode == AUTO:
                self.last_source = AUDIO
                return self._from_audio(audio_beat)
            # Pro DJ Link chosen but nothing heard: no beats, hold the tempo
            # the engine already has (update_audio keeps it for a bpm of 0).
            self.last_source = PRODJLINK
            return BeatFields(False, max(snap.beat_count, 0), 0.0, None, PRODJLINK)

        phase_ref = None
        if snap.phase_locked and snap.phase_position is not None and snap.phase_period:
            phase_ref = PhaseRef(
                position=snap.phase_position, period=snap.phase_period, at=now
            )
            self._phase_ref_t = now
        else:
            self._phase_ref_t = None

        if self._seen_count is None:
            # First block on the booth: only a beat that just landed counts,
            # never one from before the switch.
            is_beat = snap.last_beat_t is not None and now - snap.last_beat_t < _FRESH_BEAT_S
        else:
            is_beat = snap.beat_count != self._seen_count
        self._seen_count = snap.beat_count
        self.last_source = PRODJLINK
        return BeatFields(
            is_beat=is_beat,
            beat_number=snap.beat_count,
            bpm=float(snap.bpm) if snap.bpm else 0.0,
            # The players know their tempo exactly; that is what full
            # confidence tells the clock (it picks the metrical level from it).
            tempo_confidence=1.0,
            source=PRODJLINK,
            phase_ref=phase_ref,
        )


async def apply_beat_source(state, mode: str, bind: str = DEFAULT_BIND) -> dict:
    """Make `state` (the app state) match a beat source choice.

    Keeps one selector on `state.beat_selector` and the listener on
    `state.prodjlink_listener`. The listener runs only for Pro DJ Link or Auto,
    and is rebound when the address changes. Returns `beat_source_status`.
    """
    selector = getattr(state, "beat_selector", None)
    if selector is None:
        selector = BeatSelector()
        state.beat_selector = selector
    mode = selector.set_mode(mode)
    bind = (bind or DEFAULT_BIND).strip() or DEFAULT_BIND

    listener = getattr(state, "prodjlink_listener", None)
    if listener is not None and (not listener_wanted(mode) or listener.bind != bind):
        listener.stop()
        listener = None
        state.prodjlink_listener = None
    if listener_wanted(mode):
        if listener is None:
            listener = ProDJLinkListener(selector.source, bind=bind)
            state.prodjlink_listener = listener
        if not listener.running:
            await listener.start()
    return beat_source_status(state)


def beat_source_status(state, now: Optional[float] = None) -> dict:
    now = time.monotonic() if now is None else now
    selector = getattr(state, "beat_selector", None)
    listener = getattr(state, "prodjlink_listener", None)
    phase_locked = bool(selector is not None and selector.phase_locked(now))
    # And the engine took it: it refuses a grid outside its tempo range.
    following = getattr(getattr(state, "effects_engine", None), "clock_following_link", None)
    if isinstance(following, bool):
        phase_locked = phase_locked and following
    return {
        "beat_source": selector.mode if selector is not None else DEFAULT_MODE,
        "prodjlink_bind": listener.bind if listener is not None else None,
        "listening": bool(listener is not None and listener.running),
        "error": listener.error if listener is not None else None,
        "status_error": listener.status_error if listener is not None else None,
        "in_use": selector.last_source if selector is not None else AUDIO,
        "phase_locked": phase_locked,
        "receive_only": True,
        "link": selector.source.status(now) if selector is not None else None,
    }


def stop_beat_source(state) -> None:
    listener = getattr(state, "prodjlink_listener", None)
    if listener is not None:
        listener.stop()
        state.prodjlink_listener = None
