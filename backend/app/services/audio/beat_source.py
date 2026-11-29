"""
Beat Source Selection
=====================

Where the engine's beat, BPM and downbeat come from: the audio analyser
(default), a Pro DJ Link booth network, MIDI clock from a mixer or DJ
software, the operator's tap tempo, or Auto (Pro DJ Link while a deck is
beating, then MIDI clock while ticks are flowing, then the audio; never Tap).
Only the beat fields switch. Energy, bands, mood and onsets always come from
the audio, because no beat source carries the sound.

`BeatSelector.select` is called once per audio analysis block with that
block's beat result and returns the beat fields `EffectsEngine.update_audio`
takes. While an external source is in use and its beat grid is locked, that
includes a `PhaseRef`, and the engine's musical clock phase-locks to it
instead of the audio's onsets. Otherwise (and always on Audio) it is None
and the clock locks to the audio as before. Both external sources give the
same `LinkSnapshot`, so they share this one path.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

from app.services.audio import midi_clock
from app.services.audio.midi_clock import MidiClockInput, MidiClockSource
from app.services.audio.prodjlink import ProDJLinkListener, ProDJLinkSource
from app.services.audio.tap_tempo import TapTempo

AUDIO = "audio"
PRODJLINK = "prodjlink"
MIDICLOCK = "midiclock"
TAP = "tap"
AUTO = "auto"
# Tap runs only when chosen: Auto never picks it (it has no way to tell a
# tapped tempo is still right).
MODES = (AUDIO, PRODJLINK, MIDICLOCK, TAP, AUTO)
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
    if mode in ("taptempo", "tap"):
        return TAP
    return mode if mode in MODES else DEFAULT_MODE


def listener_wanted(mode: str) -> bool:
    """The network is only listened to when the operator asked for it."""
    return normalise_mode(mode) in (PRODJLINK, AUTO)


def midi_wanted(mode: str) -> bool:
    """A MIDI input is only opened when the operator asked for it."""
    return normalise_mode(mode) in (MIDICLOCK, AUTO)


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
    # Changes when the operator set beat one (tap, resync): the engine may
    # move its bar line on that block instead of waiting for a downbeat.
    bar_epoch: Optional[int] = None


@dataclass
class BeatFields:
    is_beat: bool
    beat_number: int
    bpm: float
    tempo_confidence: Optional[float]
    source: str  # which one actually supplied this block: audio, prodjlink, midiclock
    # Set only while the booth is in use and its grid is locked; None hands
    # the clock's phase to the audio, exactly as with no booth at all.
    phase_ref: Optional[PhaseRef] = None


class BeatSelector:
    """Turns the chosen source into one block's beat fields.

    An external beat lands between analysis blocks, so each source keeps a
    running count and a block reports a beat when the count moved since the
    last block. The count is the source's: count % 4 == beat_in_bar - 1, the
    same convention as the analyser (beat one at residue 0).

    `source` is the Pro DJ Link booth, `midi` the MIDI clock, `tap` the
    operator's tap tempo.
    """

    def __init__(
        self,
        source: Optional[ProDJLinkSource] = None,
        mode: str = DEFAULT_MODE,
        midi: Optional[MidiClockSource] = None,
        tap: Optional[TapTempo] = None,
    ):
        self.source = source if source is not None else ProDJLinkSource()
        self.midi = midi if midi is not None else MidiClockSource()
        self.tap = tap if tap is not None else TapTempo()
        self.mode = normalise_mode(mode)
        # Last count seen per source, so a switch between sources is never
        # read as a beat.
        self._seen: dict = {}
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
        """The engine's clock is being steered by an external source now."""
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

    def _external(self, now: float):
        """(source name, snapshot) for this block, or (None, None) when Auto
        has nothing external beating."""
        if self.mode == PRODJLINK:
            return PRODJLINK, self.source.snapshot(now)
        if self.mode == MIDICLOCK:
            return MIDICLOCK, self.midi.snapshot(now)
        if self.mode == TAP:
            # No tempo tapped yet (or Clear): the audio carries the beat
            # until the first taps, rather than no beats at all.
            snap = self.tap.snapshot(now)
            return (TAP, snap) if snap.active else (None, None)
        # Auto: the booth first (it knows the players' downbeat), then the
        # MIDI clock, then the audio.
        link = self.source.snapshot(now)
        if link.active:
            return PRODJLINK, link
        clock = self.midi.snapshot(now)
        if clock.active:
            return MIDICLOCK, clock
        return None, None

    def select(self, audio_beat: dict, now: float) -> BeatFields:
        if self.mode == AUDIO:
            self.last_source = AUDIO
            return self._from_audio(audio_beat)

        name, snap = self._external(now)
        if snap is None or not snap.active:
            self._phase_ref_t = None
            if name is None:
                self.last_source = AUDIO
                return self._from_audio(audio_beat)
            # A source chosen but nothing heard: no beats, hold the tempo the
            # engine already has (update_audio keeps it for a bpm of 0).
            self.last_source = name
            return BeatFields(False, max(snap.beat_count, 0), 0.0, None, name)
        if self.last_source != name:
            # Auto moved to this source: start its count afresh.
            self._seen[name] = None

        phase_ref = None
        if snap.phase_locked and snap.phase_position is not None and snap.phase_period:
            phase_ref = PhaseRef(
                position=snap.phase_position,
                period=snap.phase_period,
                at=now,
                bar_epoch=snap.bar_epoch,
            )
            self._phase_ref_t = now
        else:
            self._phase_ref_t = None

        seen = self._seen.get(name)
        if seen is None:
            # First block on this source: only a beat that just landed
            # counts, never one from before the switch.
            is_beat = snap.last_beat_t is not None and now - snap.last_beat_t < _FRESH_BEAT_S
        else:
            is_beat = snap.beat_count != seen
        self._seen[name] = snap.beat_count
        self.last_source = name
        return BeatFields(
            is_beat=is_beat,
            beat_number=snap.beat_count,
            bpm=float(snap.bpm) if snap.bpm else 0.0,
            # The players (or the clock master) know their tempo exactly;
            # that is what full confidence tells the clock (it picks the
            # metrical level from it).
            tempo_confidence=1.0,
            source=name,
            phase_ref=phase_ref,
        )


def _clean_port(port) -> str:
    return port.strip() if isinstance(port, str) else ""


async def apply_beat_source(
    state,
    mode: str,
    bind: str = DEFAULT_BIND,
    midi_port: Optional[str] = None,
    tap_bpm: Optional[float] = None,
) -> dict:
    """Make `state` (the app state) match a beat source choice.

    Keeps one selector on `state.beat_selector`, the Pro DJ Link listener on
    `state.prodjlink_listener` and the MIDI input on `state.midi_clock_input`.
    The listener runs only for Pro DJ Link or Auto, and is rebound when the
    address changes. The MIDI input is opened only for MIDI clock or Auto with
    a port chosen, and reopened when the port changes. `tap_bpm` (the saved
    tapped tempo) starts Tap at that tempo when nothing has been tapped yet.
    A change of source drops the engine's nudge and resync, which were set
    against the old source. Returns `beat_source_status`.
    """
    selector = getattr(state, "beat_selector", None)
    if selector is None:
        selector = BeatSelector()
        state.beat_selector = selector
    previous = selector.mode
    mode = selector.set_mode(mode)
    if mode != previous:
        reset = getattr(getattr(state, "effects_engine", None), "beat_adjust_reset", None)
        if callable(reset):
            reset()
    if mode == TAP and tap_bpm and not selector.tap.running:
        try:
            selector.tap.set_bpm(float(tap_bpm), time.monotonic())
        except (TypeError, ValueError):
            pass  # a saved tempo out of range: start untapped
    bind = (bind or DEFAULT_BIND).strip() or DEFAULT_BIND
    port = _clean_port(midi_port)
    state.midi_clock_port = port or None

    midi_in = getattr(state, "midi_clock_input", None)
    want_midi = midi_wanted(mode) and bool(port)
    if midi_in is not None and (not want_midi or midi_in.port != port):
        midi_in.stop()
        midi_in = None
        state.midi_clock_input = None
        selector.midi.reset()  # ticks from the old port mean nothing now
    if want_midi and midi_in is None:
        midi_in = MidiClockInput(selector.midi, port)
        state.midi_clock_input = midi_in
        midi_in.start()  # never raises; retries on its own thread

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
        "midi_clock_port": getattr(state, "midi_clock_port", None),
        "midi_clock": midi_clock_status(state, now),
        "tap": tap_status(state, now),
        "nudge_ms": nudge_ms(state),
    }


def tap_status(state, now: Optional[float] = None) -> dict:
    now = time.monotonic() if now is None else now
    selector = getattr(state, "beat_selector", None)
    tap = selector.tap if selector is not None else TapTempo()
    return tap.status(now)


def nudge_ms(state) -> float:
    """The engine clock's beat offset, in ms (positive: earlier)."""
    offset = getattr(getattr(state, "effects_engine", None), "beat_nudge_s", None)
    return round(float(offset) * 1000.0, 1) if isinstance(offset, (int, float)) else 0.0


def midi_clock_status(state, now: Optional[float] = None) -> dict:
    """The MIDI clock side of the status: ports, the chosen one, and the clock."""
    now = time.monotonic() if now is None else now
    selector = getattr(state, "beat_selector", None)
    midi_in = getattr(state, "midi_clock_input", None)
    ports, ports_error = midi_clock.list_input_ports(now)
    available = midi_clock.mido is not None
    error = midi_in.error if midi_in is not None else None
    if not available:
        error = midi_clock.MIDO_MISSING
    clock = (
        selector.midi.status(now)
        if selector is not None
        else MidiClockSource().status(now)
    )
    return {
        "available": available,
        "ports": ports,
        "ports_error": ports_error,
        "port": getattr(state, "midi_clock_port", None),
        "listening": bool(midi_in is not None and midi_in.running),
        "connected": bool(midi_in is not None and midi_in.connected),
        "error": error,
        **clock,
    }


def stop_beat_source(state) -> None:
    listener = getattr(state, "prodjlink_listener", None)
    if listener is not None:
        listener.stop()
        state.prodjlink_listener = None
    midi_in = getattr(state, "midi_clock_input", None)
    if midi_in is not None:
        midi_in.stop()
        state.midi_clock_input = None
