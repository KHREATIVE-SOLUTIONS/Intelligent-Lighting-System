"""
DMX Controller Service
======================

Controls DMX output via ArtNet protocol.
"""

import asyncio
import logging
import math
import socket
import struct
import threading
import time
from typing import Dict, List, Optional, Set, Any
from collections import defaultdict

from app.core.config import settings
from app.schemas.dmx import DMXFrame, DMXUniverse, ArtNetConfig, DMXSceneState, DMXFixtureState
from app.services.dmx.output_stage import OutputStage, StagedFrame, dark_frame


logger = logging.getLogger(__name__)


class ArtNetProtocol:
    """ArtNet protocol implementation."""

    ARTNET_HEADER = b'Art-Net\x00'
    OPCODE_DMX = 0x5000
    PROTOCOL_VERSION = 14

    @staticmethod
    def encode_port_address(universe: int, net: int = 0, subnet: int = 0) -> int:
        """Encode the Art-Net 4 15-bit Port-Address (Net << 8 | Sub-Net << 4 | Universe).

        A ``universe`` above 15 does not fit the 4-bit Universe field, so it is
        taken to already be a full Port-Address and Net/Sub-Net are ignored.
        """
        if universe > 0x0F:
            return universe & 0x7FFF
        return ((net & 0x7F) << 8) | ((subnet & 0x0F) << 4) | (universe & 0x0F)

    @staticmethod
    def create_dmx_packet(
        universe: int,
        data: bytes,
        sequence: int = 0,
        net: int = 0,
        subnet: int = 0,
    ) -> bytes:
        """Create an ArtNet DMX packet."""
        port_address = ArtNetProtocol.encode_port_address(universe, net, subnet)
        return ArtNetProtocol.packet_for_port_address(port_address, data, sequence)

    @staticmethod
    def wire_port_address(universe: int, net: int = 0, subnet: int = 0, offset: int = 0) -> Optional[int]:
        """The Port-Address an app universe goes out on, or None if the offset puts it out of range.

        The one mapping: encode as the engine always has, then add the
        universe offset. ``app_universe_for(address - offset)`` undoes it.
        """
        address = ArtNetProtocol.encode_port_address(int(universe), net, subnet) + int(offset or 0)
        if address < 0 or address > 0x7FFF:
            return None
        return address

    @staticmethod
    def packet_for_port_address(port_address: int, data: bytes, sequence: int = 0) -> bytes:
        """An ArtDmx packet for an already worked out 15-bit Port-Address."""
        if len(data) < 512:
            data = data + bytes(512 - len(data))
        elif len(data) > 512:
            data = data[:512]
        packet = bytearray(ArtNetProtocol.ARTNET_HEADER)
        packet.extend(struct.pack('<H', ArtNetProtocol.OPCODE_DMX))   # OpCode, little endian
        packet.extend(struct.pack('>H', ArtNetProtocol.PROTOCOL_VERSION))
        packet.append(sequence)   # 0 = sequencing off
        packet.append(0)          # physical port
        # Port-Address: SubUni (Sub-Net + Universe) then Net
        packet.append(port_address & 0xFF)
        packet.append((port_address >> 8) & 0x7F)

        # Length (big endian)
        packet.extend(struct.pack('>H', len(data)))

        # DMX data
        packet.extend(data)

        return bytes(packet)


class DMXController:
    """DMX controller with ArtNet output support."""

    BROADCAST_ADDRESS = '255.255.255.255'
    UNSPECIFIED_ADDRESSES = ('', '0.0.0.0')
    # Frames leave at DMX_FPS, so a gap this long means the output loop stopped.
    TRANSMIT_STALE_AFTER = 1.0
    # How long shutdown waits for the transmitter. Generous next to a frame, short
    # next to a person waiting for the process to exit.
    THREAD_JOIN_TIMEOUT = 2.0

    def __init__(self):
        """Initialize the DMX controller."""
        self.is_connected = False
        self.socket: Optional[socket.socket] = None

        # Configuration
        self.config = ArtNetConfig(
            ip_address=settings.ARTNET_IP,
            port=settings.ARTNET_PORT,
            universes=[settings.DMX_UNIVERSE],
        )

        # Universe data
        # These buffers are what the writers asked for, not what is sent. Every
        # writer - the show, a raw channel write, a fade, a test pattern, the
        # identify walkthrough - leaves its values here, and the transmitter
        # puts the whole set through the output stage on its way to the wire.
        # That is where the grand master, the blackout latch and the flash
        # limit live, so no writer can be outside them.
        self.universes: Dict[int, DMXUniverse] = {}
        self.output_stage = OutputStage()
        # If the show engine stops producing frames, the stage fades the rig
        # to black inside this many seconds rather than hold its last frame.
        self.output_stage.set_watchdog_seconds(settings.DMX_WATCHDOG_SECONDS)
        self._watchdog_tripped = False
        self.stage_failures = 0
        self.last_stage_error: Optional[str] = None
        # Universes that exist only to carry a test pattern, and the pending tasks
        # that hand them back once their blackout frame has gone out.
        self._borrowed_universes: Set[int] = set()
        self._release_tasks: Dict[int, asyncio.Task] = {}
        # Universes the show stopped driving, and how many blackout frames each
        # still has to send before it leaves the wire. The output thread counts
        # them down, so the zeros are known to have gone out before it stops.
        self._releasing: Dict[int, int] = {}
        self._release_lock = threading.Lock()
        self.pre_blackout_state: Dict[int, List[int]] = {}

        # Output state
        # ArtDmx sequence runs 1-255 per Port-Address; 0 means "sequencing off",
        # so a shared counter wrapping through 0 made nodes drop reordering checks.
        self._sequences: Dict[int, int] = {}
        # A universe offset waiting for the transmitter to switch to it between
        # two frames (see set_universe_offset). None when there is none.
        self._pending_offset: Optional[int] = None
        self.offset_switches = 0
        self._universe_errors: Dict[int, str] = {}
        self.blackout_on_stop = settings.DMX_BLACKOUT_ON_STOP
        self.target_fps = settings.DMX_FPS
        self.current_fps = 0.0
        self.frames_sent = 0
        self.send_error_count = 0
        self.last_send_error: Optional[str] = None
        self.last_send_time = 0.0
        self._send_error_logged = False

        # Fade engine
        self.fade_tasks: Dict[str, asyncio.Task] = {}

        # Subscribers for updates
        self.subscribers: Set[asyncio.Queue] = set()

        # Output loop
        # The transmitter runs on its own thread rather than the event loop. sendto
        # is blocking, and a destination that answers with ICMP port-unreachable
        # makes it stall - which on the event loop takes the HTTP API, the
        # WebSocket broadcast and the 60fps engine down with it. Observed: pointing
        # ArtNet at a port with no listener froze the whole server while the process
        # stayed alive.
        self.output_thread: Optional[threading.Thread] = None
        self._output_stop = threading.Event()
        self.test_pattern_task: Optional[asyncio.Task] = None
        self._conn_lock: Optional[asyncio.Lock] = None

    @property
    def active_universes(self) -> List[int]:
        """Get list of active universe numbers."""
        return list(self.universes.keys())

    UNIVERSE_OFFSET_MIN = -16
    UNIVERSE_OFFSET_MAX = 16

    @property
    def universe_offset(self) -> int:
        """The offset output uses, or is about to switch to on the next frame."""
        pending = self._pending_offset
        return int(pending if pending is not None else (self.config.universe_offset or 0))

    def offset_problem(self, offset: Any, universes: Optional[List[int]] = None) -> Optional[str]:
        """Why ``offset`` cannot be used, or None. Checks the range and every driven universe."""
        if isinstance(offset, bool) or not isinstance(offset, int):
            return f"The universe offset must be a whole number, not {offset!r}."
        if not self.UNIVERSE_OFFSET_MIN <= offset <= self.UNIVERSE_OFFSET_MAX:
            return (f"The universe offset must be between {self.UNIVERSE_OFFSET_MIN} and "
                    f"{self.UNIVERSE_OFFSET_MAX}, not {offset}.")
        check = self.active_universes if universes is None else universes
        for universe in sorted(set(check)):
            if ArtNetProtocol.wire_port_address(universe, self.config.net, self.config.subnet, offset) is None:
                return (f"An offset of {offset:+d} would put universe {universe} below Art-Net 0:0:0 "
                        "(or above the last Port-Address), so it cannot go out.")
        return None

    def set_universe_offset(self, offset: int, universes: Optional[List[int]] = None) -> int:
        """Move output to a new universe offset without a flash. Sends nothing itself.

        Not live: the config changes at once. Live: the transmitter makes the
        switch at the start of its next frame. It sends that frame dark on the
        old mapping (so a node left behind is not holding the last look),
        switches, and sends it dark on the new mapping too, so no node gets
        one frame of another universe's levels at full. The frame after is the
        show on the new mapping. Raises ValueError for an offset that
        ``offset_problem`` refuses.
        """
        problem = self.offset_problem(offset, universes)
        if problem:
            raise ValueError(problem)
        current = int(self.config.universe_offset or 0)
        if not self.is_connected:
            self._pending_offset = None
            self.config = self.config.model_copy(update={"universe_offset": offset})
        elif offset == current:
            self._pending_offset = None
        else:
            self._pending_offset = offset
        return offset

    def _take_pending_offset(self) -> Optional[int]:
        pending, self._pending_offset = self._pending_offset, None
        if pending is not None and pending != (self.config.universe_offset or 0):
            return pending
        return None

    @property
    def packets_sent(self) -> int:
        """Number of ArtDmx packets handed to the socket without error."""
        return self.frames_sent

    @property
    def target_ip(self) -> str:
        """Resolved destination address.

        An unset or wildcard address is not routable as a destination, so it
        falls back to limited broadcast - the standard ArtNet default.
        """
        ip_address = (self.config.ip_address or '').strip()
        if self.config.broadcast or ip_address in self.UNSPECIFIED_ADDRESSES:
            return self.BROADCAST_ADDRESS
        return ip_address

    @property
    def is_broadcast(self) -> bool:
        """Whether the resolved destination is a broadcast address."""
        target = self.target_ip
        return target == self.BROADCAST_ADDRESS or target.endswith('.255')

    def _connection_lock(self) -> asyncio.Lock:
        # Created lazily so the controller can be built before an event loop runs.
        if self._conn_lock is None:
            self._conn_lock = asyncio.Lock()
        return self._conn_lock

    async def connect(self):
        """Connect to the ArtNet interface."""
        # Serialised with disconnect/update_config. Without it a connect landing
        # while a disconnect awaited its thread join had its new socket closed by
        # the resuming disconnect: status read connected, nothing went out, and
        # every later connect returned early.
        async with self._connection_lock():
            await self._connect()

    async def _connect(self):
        if self.is_connected:
            return

        try:
            self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            if self.is_broadcast:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            # BUG-018 fix: keep socket blocking for synchronous sendto()
            self.socket.setblocking(True)
            self._send_error_logged = False

            # Universes are created on demand by whatever drives them. Pre-seeding
            # here would transmit continuous zeros on a Port-Address this box does
            # not own, which fights any other console already merging on it.
            self.is_connected = True

            # A fresh stop event per transmitter. Re-arming a shared one would wake
            # a previous thread that never finished stopping (a stalled sendto
            # outlives the join timeout) and leave two transmitters on the wire.
            self._output_stop = threading.Event()
            self.output_thread = threading.Thread(
                target=self._output_loop, args=(self._output_stop,),
                name="artnet-tx", daemon=True,
            )
            self.output_thread.start()

        except Exception as e:
            self.is_connected = False
            raise Exception(f"Failed to connect to ArtNet: {e}")

    async def disconnect(self):
        """Disconnect from the ArtNet interface."""
        async with self._connection_lock():
            await self._disconnect()

    async def _disconnect(self):
        self.is_connected = False
        self._output_stop.set()

        sock = self.socket
        thread, self.output_thread = self.output_thread, None
        if thread is not None and thread.is_alive():
            # Joined before the socket closes: a send already in flight must finish
            # against a live socket rather than a closed one. Bounded, because a
            # wedged driver must not stop the app from shutting down.
            await asyncio.get_running_loop().run_in_executor(
                None, thread.join, self.THREAD_JOIN_TIMEOUT
            )
            if thread.is_alive():
                logger.warning(
                    "ArtNet transmitter did not stop within %.1fs; leaving it to exit "
                    "on its own", self.THREAD_JOIN_TIMEOUT
                )

        # A switch the transmitter never got to: nothing is on the wire to
        # switch any more, so the config simply takes the new offset.
        pending = self._take_pending_offset()
        if pending is not None:
            self.config = self.config.model_copy(update={"universe_offset": pending})

        # Close only the socket this disconnect owned, never one a later connect made.
        if sock is not None:
            sock.close()
            if self.socket is sock:
                self.socket = None

    def _output_loop(self, stop: Optional[threading.Event] = None):
        """Send every live universe at the target frame rate, on our own thread.

        Paced against a running deadline rather than by sleeping a frame each time:
        a sleep-the-remainder loop adds its own overshoot to every frame and walks
        away from the rate, and Windows' default timer granularity is most of a
        frame at 40fps. Missed frames are dropped rather than queued - a stale
        lighting frame is worth nothing once the next one exists.
        """
        if stop is None:
            stop = self._output_stop
        sock = self.socket
        frame_time = 1.0 / self.target_fps
        fps_counter = 0
        fps_start = time.perf_counter()
        next_frame = time.perf_counter()

        while not stop.is_set() and self.is_connected:
            # perf_counter, not monotonic: on Windows monotonic ticks every
            # 15.6 ms, most of a frame, and the stage times flashes with this.
            self._transmit_frame(time.perf_counter(), stop)

            self._count_down_releases()

            # A universe that is no longer driven cannot keep the status unhealthy.
            for stale in [u for u in self._universe_errors if u not in self.universes]:
                self._universe_errors.pop(stale, None)
            if not self._universe_errors:
                self.last_send_error = None

            fps_counter += 1
            elapsed = time.perf_counter() - fps_start
            if elapsed >= 1.0:
                self.current_fps = fps_counter / elapsed
                fps_counter = 0
                fps_start = time.perf_counter()

            next_frame += frame_time
            delay = next_frame - time.perf_counter()
            if delay < -frame_time:
                # Fell far enough behind that catching up would burst frames at the
                # nodes. Give up the lost time and pace from now.
                next_frame = time.perf_counter() + frame_time
                delay = frame_time
            if delay > 0:
                stop.wait(delay)

        self.current_fps = 0.0
        if self.blackout_on_stop:
            self._send_final_blackout(sock)

    def _transmit_frame(self, now: float, stop: Optional[threading.Event] = None) -> None:
        """Put every live universe through the output stage, then on the wire.

        The stage takes the universes together because its flash limit is on
        the rig as well as on each slot. If it fails, the frame goes out dark:
        a stage that cannot vouch for a frame does not get to pass it.
        """
        requested = {number: entry.data for number, entry in list(self.universes.items())}
        switch_to = self._take_pending_offset()
        if switch_to is not None:
            self._switch_offset(switch_to, list(requested), stop)
            return
        try:
            staged = self.output_stage.process(requested, now)
        except Exception as e:
            staged = {number: dark_frame() for number in requested}
            self.stage_failures += 1
            self.last_stage_error = str(e)
            if self.stage_failures == 1:
                logger.exception("Output stage failed; sending dark (logged once)")
        self._note_watchdog()

        for universe_num, frame in staged.items():
            if stop is not None and stop.is_set():
                break
            try:
                self._send_universe(universe_num, frame)
            except Exception as e:
                # This thread is the only thing keeping the rig lit; it does not
                # get to die on one bad frame.
                self.send_error_count += 1
                self.last_send_error = str(e)
                self._universe_errors[universe_num] = str(e)
                if not self._send_error_logged:
                    logger.warning("ArtNet output error (suppressing repeats): %s", e)
                    self._send_error_logged = True

    def _switch_offset(self, offset: int, universes: List[int], stop: Optional[threading.Event]) -> None:
        """One dark frame on the old mapping, the switch, one dark frame on the new.

        Runs in the transmitter's own frame, so no show frame can go out
        between the two halves. Dark is the stage's own dark frame, the same
        one a failed stage or a final blackout sends.
        """
        dark = dark_frame()
        old = int(self.config.universe_offset or 0)
        for current in (old, offset):
            if current == offset:
                self.config = self.config.model_copy(update={"universe_offset": offset})
            for universe in universes:
                if stop is not None and stop.is_set():
                    return
                try:
                    self._send_universe(universe, dark, offset=current)
                except Exception as e:
                    self.send_error_count += 1
                    self.last_send_error = str(e)
        self.offset_switches += 1
        logger.info("Art-Net universe offset %+d -> %+d (one dark frame on each)", old, offset)

    def _note_watchdog(self) -> None:
        """Say so once when the watchdog starts fading the rig, and once when it lets go."""
        tripped = self.output_stage.watchdog_level < 1.0
        if tripped == self._watchdog_tripped:
            return
        self._watchdog_tripped = tripped
        if tripped:
            logger.error(
                "The show engine has stopped producing frames; fading output to black "
                "(black within %.1fs of its last frame)", self.output_stage.watchdog_seconds)
        else:
            logger.warning("The show engine is producing frames again; output follows it")

    def _put_on_wire(self, sock: socket.socket, universe: int, frame: StagedFrame,
                     offset: Optional[int] = None) -> None:
        """Send one ArtDmx packet. The only place in the application a packet leaves.

        It takes a frame the output stage produced and nothing else, so a new
        write path cannot reach the wire without going through the stage.
        ``universe`` is the app's; the universe offset (the config's unless
        given) is added here and nowhere else. A universe the offset would put
        out of range is refused, never wrapped onto another one.
        """
        if not isinstance(frame, StagedFrame):
            raise TypeError("only a frame from the output stage may be sent")
        config = self.config
        if offset is None:
            offset = config.universe_offset or 0
        address = ArtNetProtocol.wire_port_address(universe, config.net, config.subnet, offset)
        if address is None:
            raise ValueError(f"universe {universe} with offset {offset:+d} is not a Port-Address")
        packet = ArtNetProtocol.packet_for_port_address(address, frame, self._next_sequence(address))
        sock.sendto(packet, (self.target_ip, config.port))

    FINAL_BLACKOUT_REPEATS = 3
    RELEASE_FRAMES = 3

    def release_universe(self, universe: int) -> None:
        """Black out a universe the show no longer drives, then stop sending it.

        Writing one zero frame was not enough: the output loop transmits every
        universe it holds, so a universe dropped by a rig swap went on sending
        zeros forever, fighting any other console or node on that universe. Its
        zeros go out a few times (ArtNet is UDP), then it leaves the wire.
        """
        with self._release_lock:
            entry = self.universes.get(universe)
            if entry is None:
                return
            entry.data = [0] * 512
            thread = self.output_thread
            if not self.is_connected or thread is None or not thread.is_alive():
                # Nothing is transmitting, so nothing has to go out first.
                self.universes.pop(universe, None)
                self._releasing.pop(universe, None)
                return
            self._releasing[universe] = self.RELEASE_FRAMES

    def write_universe(self, universe: int, data: List[int]) -> None:
        """Put a rendered frame on a universe, calling off any pending release."""
        with self._release_lock:
            self._releasing.pop(universe, None)
            entry = self.universes.get(universe)
            if entry is None:
                entry = self.universes[universe] = DMXUniverse(universe=universe)
            entry.data = data

    def _count_down_releases(self) -> None:
        """After each frame, retire the released universes whose zeros have gone out."""
        if not self._releasing:
            return
        with self._release_lock:
            for universe in list(self._releasing):
                remaining = self._releasing[universe] - 1
                if remaining > 0:
                    self._releasing[universe] = remaining
                    continue
                del self._releasing[universe]
                self.universes.pop(universe, None)

    def _send_final_blackout(self, sock: Optional[socket.socket]) -> None:
        """Put zeros on every universe this box was driving, a few times over.

        Nodes hold the last frame they received, so stopping without this leaves
        the rig on - a strobe keeps strobing after the server has gone. Repeated
        because ArtNet is UDP and one lost packet would leave a universe lit.
        """
        if sock is None:
            return
        zeros = dark_frame()
        for attempt in range(self.FINAL_BLACKOUT_REPEATS):
            for universe_num in list(self.universes):
                try:
                    self._put_on_wire(sock, universe_num, zeros)
                except ValueError:
                    continue   # not a Port-Address at this offset: nothing went out there
                except OSError as e:
                    logger.warning("ArtNet blackout-on-stop failed for universe %s: %s",
                                   universe_num, e)
                    return
            if attempt + 1 < self.FINAL_BLACKOUT_REPEATS:
                time.sleep(1.0 / max(1, self.target_fps))

    @staticmethod
    def _frame_bytes(data) -> bytes:
        """A universe's values as wire bytes, whatever wrote them.

        The engine hands over clamped ints, but a manual or API write can leave a
        float (127.5) or a stray out-of-range value behind. bytes() raises on
        either, which silently took the whole universe off the wire.
        """
        try:
            return bytes(data)
        except (TypeError, ValueError):
            out = bytearray(len(data))
            for i, value in enumerate(data):
                try:
                    out[i] = max(0, min(255, int(round(float(value)))))
                except (TypeError, ValueError, OverflowError):
                    out[i] = 0
            return bytes(out)

    def _next_sequence(self, universe: int) -> int:
        seq = self._sequences.get(universe, 0) % 255 + 1
        self._sequences[universe] = seq
        return seq

    def _send_universe(self, universe: int, data: StagedFrame, offset: Optional[int] = None):
        """Send a single universe the output stage has passed."""
        sock = self.socket
        if not sock or not self.is_connected:
            return

        target = (self.target_ip, self.config.port)
        try:
            self._put_on_wire(sock, universe, data, offset)
            self.frames_sent += 1
            self.last_send_time = time.time()
            # Healthy only once every universe is: one good universe must not
            # hide another that is failing every frame.
            self._universe_errors.pop(universe, None)
            if not self._universe_errors:
                self.last_send_error = None
                self._send_error_logged = False
        except OSError as e:
            # BUG-017 fix: log send errors instead of silencing them
            self.send_error_count += 1
            self.last_send_error = str(e)
            self._universe_errors[universe] = str(e)
            if not self._send_error_logged:
                logger.warning(
                    f"ArtNet send error to {target[0]}:{target[1]} (suppressing repeats): {e}"
                )
                self._send_error_logged = True

    def get_config(self) -> ArtNetConfig:
        """Get current configuration."""
        return self.config

    def get_transmit_status(self) -> Dict[str, Any]:
        """Report actual ArtNet output health."""
        last_send_time = self.last_send_time or None
        stalled = (
            last_send_time is None
            or (time.time() - last_send_time) > self.TRANSMIT_STALE_AFTER
        )
        return {
            "connected": self.is_connected,
            "transmitting": (
                self.is_connected and not stalled and self.last_send_error is None
            ),
            "target_ip": self.target_ip,
            "port": self.config.port,
            "broadcast": self.is_broadcast,
            "universe_offset": self.universe_offset,
            "frames_sent": self.frames_sent,
            "send_error_count": self.send_error_count,
            "last_send_error": self.last_send_error,
            "failing_universes": sorted(self._universe_errors),
            "last_send_time": last_send_time,
            "output_stage": {
                **self.output_stage.status(),
                "failures": self.stage_failures,
                "last_error": self.last_stage_error,
            },
        }

    async def update_config(self, config: ArtNetConfig):
        """Update configuration."""
        async with self._connection_lock():
            was_connected = self.is_connected

            if was_connected:
                await self._disconnect()

            # A caller that did not say what offset it wants keeps the current
            # one: rebuilding the config to change the target must not move
            # every universe back by the offset.
            if "universe_offset" not in config.model_fields_set:
                config = config.model_copy(update={"universe_offset": self.universe_offset})
            self._pending_offset = None
            self.config = config

            if was_connected:
                await self._connect()

    def get_universe(self, universe: int) -> DMXUniverse:
        """Get the current state of a universe."""
        if universe not in self.universes:
            self.universes[universe] = DMXUniverse(universe=universe)
        return self.universes[universe]

    async def set_frame(self, universe: int, frame: DMXFrame):
        """Set DMX values from a frame."""
        universe = self._universe_number(universe)
        if universe not in self.universes:
            self.universes[universe] = DMXUniverse(universe=universe)

        for channel, value in frame.channels.items():
            self.universes[universe].set_channel(channel, value)

        # Notify subscribers
        await self._notify_subscribers({
            "type": "frame",
            "universe": universe,
            "channels": frame.channels,
        })

    async def set_channel(self, universe: int, channel: int, value: int):
        """Set a single DMX channel value."""
        universe = self._universe_number(universe)
        if universe not in self.universes:
            self.universes[universe] = DMXUniverse(universe=universe)

        self.universes[universe].set_channel(channel, value)

        # Notify subscribers
        await self._notify_subscribers({
            "type": "channel",
            "universe": universe,
            "channel": channel,
            "value": value,
        })

    async def blackout(self, universes: Optional[List[int]] = None, fade_time: float = 0.0):
        """Blackout specified universes."""
        # A running test pattern rewrites its universe every few ms; left going it
        # kept strobing straight through the blackout.
        await self.stop_test_pattern()
        fade_time = self._safe_duration(fade_time)
        target_universes = universes or list(self.universes.keys())

        # Save current state
        for universe in target_universes:
            if universe in self.universes:
                self.pre_blackout_state[universe] = list(self.universes[universe].data)

        if fade_time > 0:
            # Fade to black
            await self._fade_universes(target_universes, [0] * 512, fade_time)
        else:
            # Instant blackout
            for universe in target_universes:
                if universe in self.universes:
                    self.universes[universe].data = [0] * 512

        await self._notify_subscribers({
            "type": "blackout",
            "universes": target_universes,
        })

    async def restore(self, fade_time: float = 0.0):
        """Restore from blackout."""
        fade_time = self._safe_duration(fade_time)
        for universe, data in self.pre_blackout_state.items():
            if fade_time > 0:
                await self._fade_universe(universe, data, fade_time)
            else:
                if universe in self.universes:
                    self.universes[universe].data = data

        self.pre_blackout_state.clear()

        await self._notify_subscribers({"type": "restore"})

    MAX_FADE_SECONDS = 60.0

    @classmethod
    def _safe_duration(cls, value) -> float:
        """A fade length that cannot overflow or hang the caller (inf, NaN, -1)."""
        try:
            value = float(value)
        except (TypeError, ValueError):
            return 0.0
        if not math.isfinite(value) or value <= 0:
            return 0.0
        return min(value, cls.MAX_FADE_SECONDS)

    @staticmethod
    def _universe_number(universe) -> int:
        """A universe key as an int in the Art-Net range.

        A WebSocket client sending "1" used to create a string key the
        transmitter then failed on every frame, silently dropping that universe.
        """
        if isinstance(universe, bool):
            raise ValueError("universe must be an integer 0-32767")
        try:
            number = int(universe)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("universe must be an integer 0-32767")
        if number != universe and not isinstance(universe, str):
            raise ValueError("universe must be an integer 0-32767")
        if not 0 <= number <= 32767:
            raise ValueError("universe must be an integer 0-32767")
        return number

    async def _fade_universes(
        self,
        universes: List[int],
        target_data: List[int],
        duration: float
    ):
        """Fade multiple universes to target values."""
        tasks = [
            self._fade_universe(universe, target_data, duration)
            for universe in universes
        ]
        await asyncio.gather(*tasks)

    async def _fade_universe(
        self,
        universe: int,
        target_data: List[int],
        duration: float
    ):
        """Fade a single universe to target values."""
        if universe not in self.universes:
            return

        start_data = list(self.universes[universe].data)
        steps = int(duration * self.target_fps)

        if steps <= 0:
            # Duration too short for any intermediate steps - apply immediately
            for i in range(512):
                self.universes[universe].data[i] = target_data[i]
            return

        for step in range(steps + 1):
            progress = step / steps
            for i in range(512):
                current = int(start_data[i] + (target_data[i] - start_data[i]) * progress)
                self.universes[universe].data[i] = current
            await asyncio.sleep(1.0 / self.target_fps)

    async def execute_cue(self, cue, fade_time: float = 0.0, delay: float = 0.0):
        """Execute a show cue."""
        if delay > 0:
            await asyncio.sleep(delay)

        # Apply DMX values from cue
        for channel_str, value in cue.dmx_values.items():
            # Parse channel string (format: "universe:channel" or just "channel")
            if ':' in channel_str:
                universe, channel = map(int, channel_str.split(':'))
            else:
                universe = 0
                channel = int(channel_str)

            if fade_time > 0:
                # Start fade (BUG-011 fix: store task reference for cleanup)
                task_key = f"cue_{universe}_{channel}"
                # Cancel any existing fade on this channel
                if task_key in self.fade_tasks:
                    self.fade_tasks[task_key].cancel()
                task = asyncio.create_task(
                    self._fade_channel(universe, channel, value, fade_time)
                )
                self.fade_tasks[task_key] = task
                task.add_done_callback(lambda t, k=task_key: self.fade_tasks.pop(k, None))
            else:
                await self.set_channel(universe, channel, value)

    async def _fade_channel(
        self,
        universe: int,
        channel: int,
        target: int,
        duration: float
    ):
        """Fade a single channel to target value."""
        if universe not in self.universes:
            return

        start_value = self.universes[universe].get_channel(channel)
        steps = int(duration * self.target_fps)

        if steps <= 0:
            # Duration too short for any intermediate steps - apply immediately
            self.universes[universe].set_channel(channel, target)
            return

        for step in range(steps + 1):
            progress = step / steps
            value = int(start_value + (target - start_value) * progress)
            self.universes[universe].set_channel(channel, value)
            await asyncio.sleep(1.0 / self.target_fps)

    async def set_fixture_state(self, rig_fixture_id: int, state: DMXFixtureState):
        """Set the state of a specific fixture.

        BUG-044 fix: actually write channel values to DMX universe instead of no-op.
        Maps channel_values dict entries to sequential DMX channels starting at start_address.
        """
        universe = state.universe
        start_address = state.start_address

        if universe not in self.universes:
            self.universes[universe] = DMXUniverse(universe=universe)

        # Map channel names to sequential offsets from start_address
        for offset, (channel_name, value) in enumerate(state.channel_values.items()):
            channel = start_address + offset
            if 1 <= channel <= 512:
                self.universes[universe].set_channel(channel, value)

        # Notify subscribers
        await self._notify_subscribers({
            "type": "fixture",
            "rig_fixture_id": rig_fixture_id,
            "universe": universe,
            "start_address": start_address,
        })

    def get_scene_state(self) -> DMXSceneState:
        """Get the current scene state.

        BUG-045 fix: return actual universe data as fixture states instead of empty list.
        """
        fixtures = []
        for universe_num, universe in self.universes.items():
            fixtures.append(DMXFixtureState(
                fixture_id=universe_num,
                rig_fixture_id=universe_num,
                universe=universe_num,
                start_address=1,
                channel_values={str(i + 1): universe.data[i] for i in range(512) if universe.data[i] > 0},
            ))
        return DMXSceneState(
            timestamp=time.time(),
            fixtures=fixtures,
            master_intensity=1.0,
        )

    async def run_test_pattern(self, universe: int, pattern: str, max_duration: float = 60.0):
        """Run a test pattern on a universe.

        BUG-034 fix: patterns auto-stop after max_duration to prevent unbounded tasks.
        """
        # Cancel any existing test pattern
        await self.stop_test_pattern()

        # A release from a previous run on this universe may still be pending. Let it
        # fire and it would pop the entry out from under this run mid-pattern.
        pending_release = self._release_tasks.pop(universe, None)
        if pending_release is not None:
            pending_release.cancel()
        # Likewise a universe a rig swap is retiring: borrow it instead, so it is
        # handed back once the pattern ends rather than popped mid-pattern.
        with self._release_lock:
            if self._releasing.pop(universe, None) is not None:
                self._borrowed_universes.add(universe)

        if universe not in self.universes:
            self.universes[universe] = DMXUniverse(universe=universe)
            self._borrowed_universes.add(universe)
        borrowed = universe in self._borrowed_universes

        async def bounded_pattern():
            try:
                await asyncio.wait_for(
                    self._run_pattern(universe, pattern),
                    timeout=max_duration
                )
            except asyncio.TimeoutError:
                pass
            finally:
                # Every pattern can end on a full-on frame - by operator stop, by the
                # duration timeout firing unattended, or by simply running to
                # completion. Nothing else writes this universe, so without an
                # explicit blackout the rig stays latched at 255 forever.
                entry = self.universes.get(universe)
                if entry is not None:
                    entry.data = [0] * 512
                if borrowed:
                    try:
                        self._release_tasks[universe] = asyncio.get_running_loop().create_task(
                            self._release_borrowed_universe(universe)
                        )
                    except RuntimeError:
                        self.universes.pop(universe, None)
                        self._borrowed_universes.discard(universe)

        self.test_pattern_task = asyncio.create_task(bounded_pattern())

    async def _release_borrowed_universe(self, universe: int):
        """Stop transmitting a universe that only existed to carry a test pattern.

        Delayed so the blackout frame actually reaches the wire first; a fixture left
        holding its last value is exactly what the blackout is there to prevent.
        """
        try:
            await asyncio.sleep(0.25)
            entry = self.universes.get(universe)
            if entry is not None and not any(entry.data):
                self.universes.pop(universe, None)
                self._borrowed_universes.discard(universe)
        finally:
            self._release_tasks.pop(universe, None)

    async def _run_pattern(self, universe: int, pattern: str):
        """Internal pattern runner."""
        try:
            if pattern == "chase":
                await self._chase_pattern(universe)
            elif pattern == "rainbow":
                await self._rainbow_pattern(universe)
            elif pattern == "strobe":
                await self._strobe_pattern(universe)
            elif pattern == "fade":
                await self._fade_pattern(universe)
            elif pattern == "all_on":
                self.universes[universe].data = [255] * 512
                # Hold rather than return, so max_duration bounds how long the rig
                # sits at full and the caller's cleanup gets to run afterwards.
                while True:
                    await asyncio.sleep(0.1)
            elif pattern == "all_off":
                self.universes[universe].data = [0] * 512
        except asyncio.CancelledError:
            pass

    async def _chase_pattern(self, universe: int):
        """Chase pattern across all channels."""
        while True:
            for i in range(512):
                self.universes[universe].data = [0] * 512
                self.universes[universe].data[i] = 255
                await asyncio.sleep(0.02)

    async def _rainbow_pattern(self, universe: int):
        """Rainbow color cycle (assumes RGB fixtures)."""
        import math
        hue = 0.0
        while True:
            # 510 is the last start that fits a whole RGB triple in 512 slots.
            for i in range(0, 510, 3):
                # Simple HSV to RGB
                h = (hue + i / 512) % 1.0
                r, g, b = self._hsv_to_rgb(h, 1.0, 1.0)
                self.universes[universe].data[i] = int(r * 255)
                self.universes[universe].data[i + 1] = int(g * 255)
                self.universes[universe].data[i + 2] = int(b * 255)
            hue = (hue + 0.01) % 1.0
            await asyncio.sleep(0.03)

    def _hsv_to_rgb(self, h: float, s: float, v: float):
        """Convert HSV to RGB."""
        import colorsys
        return colorsys.hsv_to_rgb(h, s, v)

    async def _strobe_pattern(self, universe: int):
        """Strobe pattern, held to the show's three-flashes-a-second limit.

        It used to flash every channel at 10 Hz, inside the photosensitive range,
        bypassing the strobe cap the engine keeps for a venue crowd.
        """
        while True:
            self.universes[universe].data = [255] * 512
            await asyncio.sleep(0.1)
            self.universes[universe].data = [0] * 512
            await asyncio.sleep(0.24)

    async def _fade_pattern(self, universe: int):
        """Fade up/down pattern."""
        while True:
            # Fade up
            for v in range(0, 256, 5):
                self.universes[universe].data = [v] * 512
                await asyncio.sleep(0.02)
            # Fade down
            for v in range(255, -1, -5):
                self.universes[universe].data = [v] * 512
                await asyncio.sleep(0.02)

    async def stop_test_pattern(self):
        """Stop any running test pattern."""
        if self.test_pattern_task:
            self.test_pattern_task.cancel()
            try:
                await self.test_pattern_task
            except asyncio.CancelledError:
                pass
            self.test_pattern_task = None

    def subscribe(self, queue: asyncio.Queue):
        """Subscribe to DMX updates."""
        self.subscribers.add(queue)

    def unsubscribe(self, queue: asyncio.Queue):
        """Unsubscribe from DMX updates."""
        self.subscribers.discard(queue)

    async def _notify_subscribers(self, update: Dict[str, Any]):
        """Notify all subscribers of an update."""
        for queue in self.subscribers:
            try:
                queue.put_nowait(update)
            except asyncio.QueueFull:
                pass  # Skip if queue is full
