"""
Pro DJ Link Beat Source (receive only)
======================================

Club booths run Pioneer CDJ/XDJ players and DJM mixers on a Pro DJ Link
network. Every playing deck broadcasts a beat packet on UDP port 50001 on each
beat: its exact BPM (track tempo times the pitch fader), where the beat falls
in the bar, and how long until the next one. That is the tempo the DJ is
actually playing, with no detector in between.

This module only listens. It never sends a packet, never announces itself and
never joins the network as a virtual CDJ, so the booth cannot see it and
nothing it does can disturb the players. What a passive listener can hear:

- Beat packets (type 0x28, port 50001), broadcast by every playing deck and
  by the mixer. This is the whole beat source.
- Status packets on port 50002 (type 0x0a from players, 0x29 from the mixer),
  which carry the tempo-master flag. Some hardware sends these to every
  device, some only to devices that announced themselves. When none arrive,
  the master is unknown and the most recent beat sender is followed instead.

Packet layouts follow the Deep Symmetry "DJ Link Ecosystem Analysis".

Everything here takes `now` as an argument (seconds, monotonic), so the
selection, the stale drop and the smoothing are testable with no sleeping.
"""

from __future__ import annotations

import asyncio
import logging
import socket
import struct
import time
from dataclasses import dataclass, field
from typing import Dict, Optional

logger = logging.getLogger(__name__)

MAGIC = b"Qspt1WmJOL"
BEAT_PORT = 50001
STATUS_PORT = 50002

TYPE_BEAT = 0x28
TYPE_CDJ_STATUS = 0x0A
TYPE_MIXER_STATUS = 0x29

# Beat packet layout (port 50001, type 0x28).
BEAT_PACKET_LEN = 0x60
_OFF_TYPE = 0x0A
_OFF_NAME = 0x0B
_NAME_LEN = 20
_OFF_DEVICE = 0x21
_OFF_NEXT_BEAT = 0x24
_OFF_NEXT_BAR = 0x2C
_OFF_PITCH = 0x54
_OFF_BPM = 0x5A
_OFF_BEAT_IN_BAR = 0x5C

# Pitch is a fixed point multiplier: 0x100000 is normal speed.
PITCH_NORMAL = 0x100000
# BPM field meaning "no track loaded".
BPM_NONE = 0xFFFF

# CDJ status (port 50002, type 0x0a).
CDJ_STATUS_MIN_LEN = 0xA0
_CDJ_OFF_FLAGS = 0x89
# Mixer status (port 50002, type 0x29).
MIXER_STATUS_MIN_LEN = 0x38
_MIXER_OFF_FLAGS = 0x27
FLAG_MASTER = 0x20

# A source with no beat for this long is gone: the deck stopped, or the cable.
STALE_S = 2.0
# Without a master flag, a deck that has missed this many of its own beats
# hands the follow to one that is still beating (well before STALE_S).
_HANDOVER_BEATS = 2.2
# Device numbers from 33 up are mixers (DJM); players are 1 to 32.
MIXER_DEVICE_MIN = 33
# Two beats from one deck closer than this are one beat seen twice (some
# setups deliver the broadcast on two interfaces).
_DUPLICATE_S = 0.08
# Tempo moves smaller than this are fader wobble and get smoothed; anything
# larger is the DJ (or a new master) and is taken at once.
_BPM_SNAP_RATIO = 0.03
_BPM_SMOOTHING = 0.35

# Phase lock. Each followed beat's arrival time is compared with where the
# beat grid said it would land. A miss this small is network and scheduler
# jitter: the grid moves a share of the way towards it, so a few ms of jitter
# never reaches the lights. A bigger miss is the DJ (a jog nudge, a hot cue, a
# new master deck) and the grid re-anchors on that beat at once.
_PHASE_JITTER_S = 0.035
_PHASE_SMOOTHING = 0.3
# The deck's own next-beat timing is used for the grid period when it agrees
# with BPM x pitch this closely; otherwise (a beat grid oddity, a stale field)
# BPM x pitch is.
_NEXT_BEAT_AGREE = 0.04


@dataclass(frozen=True)
class BeatPacket:
    device: int
    name: str
    track_bpm: Optional[float]
    pitch: float
    beat_in_bar: int
    next_beat_ms: Optional[int]
    next_bar_ms: Optional[int]

    @property
    def bpm(self) -> Optional[float]:
        """The tempo actually playing: track BPM times the pitch fader."""
        if self.track_bpm is None:
            return None
        return self.track_bpm * self.pitch


@dataclass(frozen=True)
class StatusPacket:
    device: int
    name: str
    is_master: bool


def _name(data: bytes) -> str:
    raw = data[_OFF_NAME:_OFF_NAME + _NAME_LEN]
    return raw.split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()


def _timing(value: int) -> Optional[int]:
    # 0xffffffff means "no such beat" (the end of the track is closer).
    return None if value == 0xFFFFFFFF else value


def parse_beat_packet(data: bytes) -> Optional[BeatPacket]:
    """A beat packet, or None for anything else (wrong magic, type, length)."""
    if len(data) < BEAT_PACKET_LEN or not data.startswith(MAGIC):
        return None
    if data[_OFF_TYPE] != TYPE_BEAT:
        return None
    device = data[_OFF_DEVICE]
    beat_in_bar = data[_OFF_BEAT_IN_BAR]
    if device == 0 or not (1 <= beat_in_bar <= 4):
        return None
    (pitch_raw,) = struct.unpack_from(">I", data, _OFF_PITCH)
    (bpm_raw,) = struct.unpack_from(">H", data, _OFF_BPM)
    (next_beat,) = struct.unpack_from(">I", data, _OFF_NEXT_BEAT)
    (next_bar,) = struct.unpack_from(">I", data, _OFF_NEXT_BAR)
    track_bpm = None if bpm_raw in (0, BPM_NONE) else bpm_raw / 100.0
    return BeatPacket(
        device=device,
        name=_name(data),
        track_bpm=track_bpm,
        pitch=pitch_raw / PITCH_NORMAL,
        beat_in_bar=beat_in_bar,
        next_beat_ms=_timing(next_beat),
        next_bar_ms=_timing(next_bar),
    )


def parse_status_packet(data: bytes) -> Optional[StatusPacket]:
    """A player or mixer status packet with its master flag, or None."""
    if len(data) < 0x22 or not data.startswith(MAGIC):
        return None
    kind = data[_OFF_TYPE]
    if kind == TYPE_CDJ_STATUS and len(data) >= CDJ_STATUS_MIN_LEN:
        flags = data[_CDJ_OFF_FLAGS]
    elif kind == TYPE_MIXER_STATUS and len(data) >= MIXER_STATUS_MIN_LEN:
        flags = data[_MIXER_OFF_FLAGS]
    else:
        return None
    device = data[_OFF_DEVICE]
    if device == 0:
        return None
    return StatusPacket(device=device, name=_name(data), is_master=bool(flags & FLAG_MASTER))


@dataclass
class _Device:
    device: int
    name: str
    last_beat_t: float
    bpm: Optional[float]
    beat_in_bar: int
    next_beat_ms: Optional[int]
    master_t: Optional[float] = None  # when a status packet last said "master"
    pitch: float = 1.0


@dataclass
class LinkSnapshot:
    """What the selector needs from the network at one moment."""

    active: bool  # a fresh beat source is being followed
    device: Optional[int]
    bpm: Optional[float]
    beat_in_bar: Optional[int]
    beat_count: int  # monotonic; count % 4 == beat_in_bar - 1
    last_beat_t: Optional[float]
    # The booth's beat grid, when it is good enough to steer the engine's
    # clock: `phase_position` is the running count at `now` with its fraction
    # (count % 4 == 0 on beat one), `phase_period` seconds per beat.
    phase_locked: bool = False
    phase_position: Optional[float] = None
    phase_period: Optional[float] = None
    phase_epoch: int = 0  # bumped by every re-anchor (new deck, tempo, jump)


@dataclass
class ProDJLinkSource:
    """Everything heard from the booth, and which deck is being followed."""

    stale_s: float = STALE_S
    _devices: Dict[int, _Device] = field(default_factory=dict)
    _followed: Optional[int] = None
    _beat_count: int = -1  # the first beat lands on its own residue
    _bpm: Optional[float] = None
    _last_beat_t: Optional[float] = None
    _packets: int = 0
    _ignored: int = 0
    # Beat grid: beat `_grid_n` of the running count fell at `_grid_t`, and
    # beats are `_grid_period` apart. Only ever from the followed deck.
    _grid_device: Optional[int] = None
    _grid_t: Optional[float] = None
    _grid_n: int = 0
    _grid_period: float = 0.5
    _epoch: int = 0

    # --- intake -----------------------------------------------------------

    def ingest(self, data: bytes, now: float) -> bool:
        """Feed one datagram from either port. True when it was understood."""
        beat = parse_beat_packet(data)
        if beat is not None:
            self.ingest_beat(beat, now)
            return True
        status = parse_status_packet(data)
        if status is not None:
            self.ingest_status(status, now)
            return True
        self._ignored += 1
        return False

    def ingest_status(self, status: StatusPacket, now: float) -> None:
        dev = self._devices.get(status.device)
        if status.is_master:
            # Only one master at a time: a handoff clears the others.
            for other in self._devices.values():
                if other.device != status.device:
                    other.master_t = None
        if dev is not None:
            dev.master_t = now if status.is_master else None
        elif status.is_master:
            # Master announced before its first beat; remember it for then.
            self._devices[status.device] = _Device(
                device=status.device, name=status.name, last_beat_t=float("-inf"),
                bpm=None, beat_in_bar=1, next_beat_ms=None, master_t=now,
            )

    def ingest_beat(self, beat: BeatPacket, now: float) -> None:
        self._packets += 1
        dev = self._devices.get(beat.device)
        if dev is not None and now - dev.last_beat_t < _DUPLICATE_S:
            return
        if dev is None:
            dev = _Device(
                device=beat.device, name=beat.name, last_beat_t=now,
                bpm=beat.bpm, beat_in_bar=beat.beat_in_bar, next_beat_ms=beat.next_beat_ms,
                pitch=beat.pitch,
            )
            self._devices[beat.device] = dev
        else:
            dev.name = beat.name or dev.name
            dev.last_beat_t = now
            dev.bpm = beat.bpm
            dev.beat_in_bar = beat.beat_in_bar
            dev.next_beat_ms = beat.next_beat_ms
            dev.pitch = beat.pitch

        self._drop_stale(now)
        self._choose(now)
        if self._followed == beat.device:
            self._take_beat(dev, now)

    # --- selection --------------------------------------------------------

    def _fresh(self, dev: _Device, now: float) -> bool:
        return now - dev.last_beat_t <= self.stale_s

    def _drop_stale(self, now: float) -> None:
        for number in list(self._devices):
            dev = self._devices[number]
            beat_stale = not self._fresh(dev, now)
            master_stale = dev.master_t is None or now - dev.master_t > self.stale_s
            if beat_stale and master_stale:
                del self._devices[number]
            elif master_stale:
                dev.master_t = None
        if self._followed is not None and (
            self._followed not in self._devices
            or not self._fresh(self._devices[self._followed], now)
        ):
            self._followed = None

    def _master(self, now: float) -> Optional[_Device]:
        for dev in self._devices.values():
            if dev.master_t is not None and now - dev.master_t <= self.stale_s:
                return dev
        return None

    def _missed_beats(self, dev: _Device, now: float) -> bool:
        """The deck has let about two of its own beats go by: it stopped."""
        period = 60.0 / dev.bpm if dev.bpm else 0.5
        return now - dev.last_beat_t > _HANDOVER_BEATS * period

    def _choose(self, now: float) -> None:
        """Follow the tempo master when it is beating. Otherwise hold the
        current deck while it keeps beating, and hand over to the deck that
        beat most recently once it stops. Players come before the mixer: a
        mixer's beat in the bar does not follow the players' downbeat."""
        master = self._master(now)
        if master is not None and self._fresh(master, now):
            self._followed = master.device
            return
        fresh = [d for d in self._devices.values() if self._fresh(d, now)]
        players = [d for d in fresh if d.device < MIXER_DEVICE_MIN]
        candidates = players or fresh
        if not candidates:
            return
        newest = max(candidates, key=lambda d: d.last_beat_t)
        current = self._devices.get(self._followed) if self._followed is not None else None
        if current is None:
            self._followed = newest.device
        elif current.device >= MIXER_DEVICE_MIN and players:
            self._followed = newest.device
        elif newest.device != current.device and self._missed_beats(current, now):
            self._followed = newest.device

    def _take_beat(self, dev: _Device, now: float) -> None:
        # Next count with the bar position this deck reports, never backwards.
        residue = dev.beat_in_bar - 1
        nxt = self._beat_count + 1
        nxt += (residue - nxt) % 4
        self._beat_count = nxt
        self._last_beat_t = now
        tempo_jump = False
        if dev.bpm is not None and dev.bpm > 0:
            if self._bpm is None or abs(dev.bpm / self._bpm - 1.0) > _BPM_SNAP_RATIO:
                tempo_jump = self._bpm is not None
                self._bpm = dev.bpm
            else:
                self._bpm += (dev.bpm - self._bpm) * _BPM_SMOOTHING
        self._update_grid(dev, nxt, now, tempo_jump)

    def _period_target(self, dev: _Device) -> Optional[float]:
        """Seconds to the next beat, from the deck's own next-beat timing when
        it agrees with BPM x pitch, else from BPM x pitch.

        Whether the next-beat field is at the playing speed or at normal
        speed (pitch 0 %) has not been checked against hardware, so both
        readings are tried and the one nearer BPM x pitch is used. Without
        that, a pitch fader a couple of percent off zero would make the grid
        land late or re-anchor every few beats."""
        from_bpm = 60.0 / dev.bpm if dev.bpm else None
        raw = dev.next_beat_ms / 1000.0 if dev.next_beat_ms else None
        readings = []
        if raw is not None:
            readings.append(raw)
            if dev.pitch and 0.1 < dev.pitch < 3.0:
                readings.append(raw / dev.pitch)
        readings = [r for r in readings if 0.2 <= r <= 2.0]
        if from_bpm is None:
            return readings[0] if readings else None
        if readings:
            nxt = min(readings, key=lambda r: abs(r / from_bpm - 1.0))
            if abs(nxt / from_bpm - 1.0) <= _NEXT_BEAT_AGREE:
                return nxt
        return from_bpm

    def _update_grid(self, dev: _Device, count: int, now: float, tempo_jump: bool) -> None:
        """Fold one followed beat's arrival into the beat grid."""
        target = self._period_target(dev)
        if target is None:
            return  # no track loaded: no tempo to build a grid from
        fresh_grid = (
            self._grid_t is None
            or self._grid_device != dev.device
            or tempo_jump
            or abs(target / self._grid_period - 1.0) > _BPM_SNAP_RATIO
            # The deck stopped and started again: the old grid means nothing.
            or now - self._grid_t > _HANDOVER_BEATS * self._grid_period
        )
        if not fresh_grid:
            period = self._grid_period
            predicted = self._grid_t + (count - self._grid_n) * period
            # Against the nearest grid beat, so a dropped packet or a bar
            # count that moved is not a timing miss.
            miss = now - predicted
            miss = ((miss / period + 0.5) % 1.0 - 0.5) * period
            if abs(miss) <= _PHASE_JITTER_S:
                self._grid_t = (now - miss) + miss * _PHASE_SMOOTHING
                self._grid_n = count
                self._grid_period = period + (target - period) * _BPM_SMOOTHING
                return
        # A new deck, a real tempo change, or the beat landed somewhere the
        # grid did not expect: take this beat as the grid at once.
        if self._grid_t is not None:
            self._epoch += 1
        self._grid_device = dev.device
        self._grid_t = now
        self._grid_n = count
        self._grid_period = target

    # --- readout ----------------------------------------------------------

    def snapshot(self, now: float) -> LinkSnapshot:
        self._drop_stale(now)
        self._choose(now)
        dev = self._devices.get(self._followed) if self._followed is not None else None
        active = dev is not None and self._fresh(dev, now) and self._beat_count >= 0
        # Locked while the followed deck keeps beating on its grid. A deck
        # that let about two of its beats go by has stopped: the phase goes
        # back to the audio then, well before the 2 s stale drop. Judged here
        # because a stopped deck sends nothing that could trigger it.
        locked = (
            active
            and self._grid_t is not None
            and self._grid_device == dev.device
            and now - dev.last_beat_t <= _HANDOVER_BEATS * self._grid_period
        )
        position = (
            self._grid_n + (now - self._grid_t) / self._grid_period if locked else None
        )
        return LinkSnapshot(
            active=active,
            device=dev.device if active else None,
            bpm=self._bpm if active else None,
            beat_in_bar=dev.beat_in_bar if active else None,
            beat_count=self._beat_count,
            last_beat_t=self._last_beat_t,
            phase_locked=bool(locked),
            phase_position=position,
            phase_period=self._grid_period if locked else None,
            phase_epoch=self._epoch,
        )

    def status(self, now: float) -> dict:
        """For the dashboard: every deck heard recently and who is followed."""
        snap = self.snapshot(now)
        master = self._master(now)
        return {
            "active": snap.active,
            "following": snap.device,
            "master": master.device if master is not None else None,
            "bpm": round(snap.bpm, 2) if snap.bpm is not None else None,
            "beat_in_bar": snap.beat_in_bar,
            "phase_locked": snap.phase_locked,
            "devices": [
                {
                    "device": d.device,
                    "name": d.name,
                    "bpm": round(d.bpm, 2) if d.bpm is not None else None,
                    "beat_in_bar": d.beat_in_bar,
                    "is_master": master is not None and master.device == d.device,
                    "age_s": round(now - d.last_beat_t, 2) if self._fresh(d, now) else None,
                }
                for d in sorted(self._devices.values(), key=lambda d: d.device)
            ],
            "packets": self._packets,
            "ignored": self._ignored,
        }


class _Receiver(asyncio.DatagramProtocol):
    def __init__(self, source: ProDJLinkSource, clock):
        self._source = source
        self._clock = clock

    def datagram_received(self, data: bytes, addr) -> None:
        try:
            self._source.ingest(data, self._clock())
        except Exception:  # a malformed packet must never stop the listener
            logger.debug("Ignoring a Pro DJ Link packet that failed to parse", exc_info=True)


def _listen_socket(bind: str, port: int) -> socket.socket:
    """A receive-only UDP socket. SO_BROADCAST is never set: it is only needed
    to send to a broadcast address, and this never sends anything."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    # Share the port with rekordbox or another listener on the same machine.
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((bind, port))
    sock.setblocking(False)
    return sock


class ProDJLinkListener:
    """Binds the beat port (and the status port, best effort) and feeds a
    ProDJLinkSource. Receive only: no method here can send."""

    def __init__(
        self,
        source: ProDJLinkSource,
        bind: str = "0.0.0.0",
        beat_port: int = BEAT_PORT,
        status_port: Optional[int] = STATUS_PORT,
        clock=time.monotonic,
    ):
        self.source = source
        self.bind = bind
        self.beat_port = beat_port
        self.status_port = status_port
        self._clock = clock
        self._transports: list = []
        self.error: Optional[str] = None
        self.status_error: Optional[str] = None

    @property
    def running(self) -> bool:
        return bool(self._transports)

    async def start(self) -> bool:
        """Start listening. False (with `error` set) when the beat port cannot
        be bound; never raises, so a busy port cannot stop the show booting."""
        if self.running:
            return True
        loop = asyncio.get_running_loop()
        self.error = None
        self.status_error = None
        try:
            sock = _listen_socket(self.bind, self.beat_port)
            transport, _ = await loop.create_datagram_endpoint(
                lambda: _Receiver(self.source, self._clock), sock=sock
            )
            self._transports.append(transport)
        except Exception as e:
            self.error = f"Could not listen on {self.bind}:{self.beat_port}: {e}"
            logger.warning("Pro DJ Link: %s", self.error)
            return False
        if self.status_port:
            try:
                sock = _listen_socket(self.bind, self.status_port)
                transport, _ = await loop.create_datagram_endpoint(
                    lambda: _Receiver(self.source, self._clock), sock=sock
                )
                self._transports.append(transport)
            except Exception as e:
                # Beats still work; only the master flag is lost.
                self.status_error = f"Status port {self.status_port} unavailable: {e}"
                logger.info("Pro DJ Link: %s", self.status_error)
        logger.info("Pro DJ Link: listening on %s (receive only)", self.bind)
        return True

    def stop(self) -> None:
        for transport in self._transports:
            try:
                transport.close()
            except Exception:
                pass
        self._transports = []
