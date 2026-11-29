"""
Art-Net node discovery (ArtPoll)
================================

Finds the Art-Net nodes on the network - a venue's grandMA2 NODE, an Enttec
or DMXking box, a previs program - so the operator can pick one as the output
target instead of typing an IP.

This is receive-and-poll only. It sends one ArtPoll per broadcast address and
listens for ArtPollReply. It never sends ArtDmx, ArtAddress, ArtIpProg or
anything else that changes a node.

The packet building, reply parsing, universe mapping and de-duplication are
pure functions; ``discover_nodes`` is the only part that touches a socket, and
it is blocking, so callers on the event loop run it in a thread.

Port 6454: the engine's own Art-Net socket sends from an ephemeral port and
never binds 6454, so discovery normally gets it. Another Art-Net program on
this computer (previs, a console's onPC) may hold it. Discovery then listens
on an ephemeral port and says so: the Art-Net spec has nodes reply to port
6454, so a node that follows it to the letter will not be heard; many reply
to the sender's port and will be.
"""

from __future__ import annotations

import ipaddress
import logging
import socket
import time
from dataclasses import asdict, dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

ARTNET_PORT = 6454
ARTNET_ID = b"Art-Net\x00"
PROTOCOL_VERSION = 14
OP_POLL = 0x2000
OP_POLL_REPLY = 0x2100

DEFAULT_TIMEOUT = 2.0
MIN_TIMEOUT = 0.5
MAX_TIMEOUT = 5.0

# Through SwOut (bytes 190-193): everything needed to say what the node outputs.
# Older nodes stop before MAC / BindIp / Status2; those default rather than
# throwing the node away.
MIN_REPLY_LENGTH = 194
LIMITED_BROADCAST = "255.255.255.255"

PORT_PROTOCOLS = {
    0: "DMX512", 1: "MIDI", 2: "Avab", 3: "Colortran CMX", 4: "ADB 62.5",
    5: "Art-Net", 6: "DALI",
}


def clamp_timeout(timeout: Optional[float]) -> float:
    """A listening time inside 0.5-5 s; anything unusable becomes the default."""
    try:
        value = float(timeout) if timeout is not None else DEFAULT_TIMEOUT
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT
    if value != value:  # NaN
        return DEFAULT_TIMEOUT
    return min(MAX_TIMEOUT, max(MIN_TIMEOUT, value))


def build_artpoll() -> bytes:
    """The 14-byte ArtPoll: ID, OpCode 0x2000 (low byte first), ProtVer 14
    (high byte first), Flags 0 and DiagPriority 0.

    Flags 0 asks for one reply to this poll only: no diagnostics, no
    "tell me whenever you change" subscription, nothing that leaves the node
    in a different state.
    """
    return ARTNET_ID + bytes([
        OP_POLL & 0xFF, OP_POLL >> 8,
        PROTOCOL_VERSION >> 8, PROTOCOL_VERSION & 0xFF,
        0x00,  # Flags
        0x00,  # DiagPriority
    ])


def _text(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()


@dataclass
class ArtNetPort:
    index: int
    port_address: int
    net: int
    subnet: int
    universe: int
    can_output: bool
    can_input: bool
    protocol: str
    good_output: int
    good_input: int
    sw_out: int
    sw_in: int
    # Filled in by ``map_universes`` against the engine's Net/Sub-Net.
    app_universe: Optional[int] = None

    @property
    def label(self) -> str:
        return f"{self.net}:{self.subnet}:{self.universe}"

    @property
    def outputting(self) -> bool:
        """GoodOutput bit 7: the node says DMX is going out of this port now."""
        return bool(self.good_output & 0x80)


@dataclass
class ArtNetNode:
    ip: str                    # where the reply came from: what to unicast to
    reported_ip: str           # the IP the node wrote in its reply
    port: int
    firmware: int
    net_switch: int
    sub_switch: int
    oem: int
    esta: int
    short_name: str
    long_name: str
    node_report: str
    num_ports: int
    port_types: List[int]
    good_input: List[int]
    good_output: List[int]
    sw_in: List[int]
    sw_out: List[int]
    mac: Optional[str]
    bind_ip: Optional[str]
    bind_index: int
    status1: int
    status2: Optional[int]
    ports: List[ArtNetPort] = field(default_factory=list)
    is_local: bool = False     # replied from this computer (previs, onPC)

    @property
    def key(self) -> Tuple[str, int]:
        # BindIndex 0 and 1 both mean "the root device".
        return (self.ip, self.bind_index or 1)

    @property
    def output_ports(self) -> List[ArtNetPort]:
        return [p for p in self.ports if p.can_output]

    def to_dict(self) -> Dict:
        data = asdict(self)
        data["ports"] = [
            {**asdict(p), "label": p.label, "outputting": p.outputting}
            for p in self.ports
        ]
        data["firmware_text"] = f"{self.firmware >> 8}.{self.firmware & 0xFF}"
        data["oem_hex"] = f"0x{self.oem:04X}"
        data["esta_hex"] = f"0x{self.esta:04X}"
        data["port_addresses_out"] = [p.port_address for p in self.output_ports]
        data["dhcp"] = None if self.status2 is None else bool(self.status2 & 0x02)
        data["supports_15bit"] = None if self.status2 is None else bool(self.status2 & 0x08)
        data["rdm_capable"] = bool(self.status1 & 0x02)
        return data


def parse_artpoll_reply(data: bytes, addr: Optional[Tuple[str, int]] = None) -> Optional[ArtNetNode]:
    """Read one ArtPollReply, or None for anything that is not a usable one.

    Never raises on bad input: a short packet, another OpCode or a foreign
    header is skipped, because one broken node must not hide all the others.
    """
    try:
        if len(data) < MIN_REPLY_LENGTH or not data.startswith(ARTNET_ID):
            return None
        opcode = data[8] | (data[9] << 8)
        if opcode != OP_POLL_REPLY:
            return None

        reported_ip = ".".join(str(b) for b in data[10:14])
        port = data[14] | (data[15] << 8)
        firmware = (data[16] << 8) | data[17]
        net_switch = data[18] & 0x7F
        sub_switch = data[19] & 0x0F
        oem = (data[20] << 8) | data[21]
        status1 = data[23]
        esta = data[24] | (data[25] << 8)
        short_name = _text(data[26:44])
        long_name = _text(data[44:108])
        node_report = _text(data[108:172])
        num_ports = min(4, (data[172] << 8) | data[173])
        port_types = list(data[174:178])
        good_input = list(data[178:182])
        good_output = list(data[182:186])
        sw_in = list(data[186:190])
        sw_out = list(data[190:194])

        mac = ":".join(f"{b:02x}" for b in data[201:207]) if len(data) >= 207 else None
        bind_ip = ".".join(str(b) for b in data[207:211]) if len(data) >= 211 else None
        bind_index = data[211] if len(data) >= 212 else 1
        status2 = data[212] if len(data) >= 213 else None

        ports: List[ArtNetPort] = []
        for i in range(num_ports):
            ptype = port_types[i]
            low_out = sw_out[i] & 0x0F
            ports.append(ArtNetPort(
                index=i,
                port_address=(net_switch << 8) | (sub_switch << 4) | low_out,
                net=net_switch,
                subnet=sub_switch,
                universe=low_out,
                can_output=bool(ptype & 0x80),
                can_input=bool(ptype & 0x40),
                protocol=PORT_PROTOCOLS.get(ptype & 0x3F, f"type {ptype & 0x3F}"),
                good_output=good_output[i],
                good_input=good_input[i],
                sw_out=sw_out[i],
                sw_in=sw_in[i],
            ))

        source_ip = addr[0] if addr else reported_ip
        return ArtNetNode(
            ip=source_ip, reported_ip=reported_ip, port=port, firmware=firmware,
            net_switch=net_switch, sub_switch=sub_switch, oem=oem, esta=esta,
            short_name=short_name, long_name=long_name, node_report=node_report,
            num_ports=num_ports, port_types=port_types, good_input=good_input,
            good_output=good_output, sw_in=sw_in, sw_out=sw_out, mac=mac,
            bind_ip=bind_ip, bind_index=bind_index, status1=status1,
            status2=status2, ports=ports,
        )
    except Exception:  # pragma: no cover - belt and braces, never crash a scan
        logger.debug("Skipped an unreadable ArtPollReply from %s", addr, exc_info=True)
        return None


def app_universe_for(port_address: int, net: int, subnet: int) -> Optional[int]:
    """The app universe number that lands on ``port_address``, or None.

    The inverse of ``ArtNetProtocol.encode_port_address``: app universes 0-15
    are combined with the configured Net and Sub-Net, and an app universe
    above 15 is itself the full 15-bit Port-Address. So a node port on the
    engine's Net/Sub-Net is app universe 0-15; any other port above 15 is its
    own Port-Address; and a Port-Address 0-15 is out of reach while the
    engine's Net or Sub-Net is not zero.
    """
    port_address &= 0x7FFF
    if (port_address >> 4) == (((net & 0x7F) << 4) | (subnet & 0x0F)):
        return port_address & 0x0F
    if port_address > 0x0F:
        return port_address
    return None


def map_universes(nodes: Iterable[ArtNetNode], net: int, subnet: int, offset: int = 0) -> List[str]:
    """Fill every port's ``app_universe``; warn about output ports out of reach.

    ``offset`` is the output's universe offset: the sender adds it after
    encoding, so it comes off the node's Port-Address first.
    """
    warnings: List[str] = []
    for node in nodes:
        unreachable = []
        for port in node.ports:
            unshifted = port.port_address - int(offset or 0)
            port.app_universe = app_universe_for(unshifted, net, subnet) if unshifted >= 0 else None
            if port.can_output and port.app_universe is None:
                unreachable.append(port.label)
        if unreachable:
            warnings.append(
                f"{node.short_name or node.ip} outputs Art-Net {', '.join(unreachable)}, "
                f"which this box cannot reach while its Net/Sub-Net is {net}:{subnet}"
                + (f" and its universe offset {offset:+d}." if offset else ".")
            )
    return warnings


def dedupe_nodes(nodes: Iterable[ArtNetNode]) -> List[ArtNetNode]:
    """One entry per IP and BindIndex; the latest reply wins. Sorted by IP."""
    seen: Dict[Tuple[str, int], ArtNetNode] = {}
    for node in nodes:
        seen[node.key] = node
    return sorted(
        seen.values(),
        key=lambda n: (_ip_sort_key(n.ip), n.bind_index or 1),
    )


def _ip_sort_key(ip: str):
    try:
        return (0, int(ipaddress.IPv4Address(ip)))
    except ValueError:
        return (1, ip)


# --------------------------------------------------------------------------
# Where to poll
# --------------------------------------------------------------------------

def local_ipv4_interfaces() -> Tuple[List[Tuple[str, Optional[str]]], bool]:
    """(ip, netmask) for each local IPv4 address, and whether netmasks are real.

    psutil (already a backend dependency) gives netmasks. Without it the
    standard library only gives addresses, and the netmask is a guess.
    """
    try:
        import psutil  # type: ignore

        found: List[Tuple[str, Optional[str]]] = []
        for addrs in psutil.net_if_addrs().values():
            for a in addrs:
                if a.family == socket.AF_INET and a.address:
                    found.append((a.address, a.netmask))
        return found, True
    except Exception:
        pass
    try:
        _, _, ips = socket.gethostbyname_ex(socket.gethostname())
        return [(ip, None) for ip in ips], False
    except OSError:
        return [], False


def _guess_netmask(ip: str) -> str:
    # The two classic Art-Net ranges are /8; most venue LANs are /24.
    if ip.startswith("2.") or ip.startswith("10."):
        return "255.0.0.0"
    return "255.255.255.0"


def broadcast_targets(
    interfaces: Optional[List[Tuple[str, Optional[str]]]] = None,
) -> Tuple[List[str], List[str], List[str]]:
    """(broadcast addresses, local IPs, warnings). The limited broadcast first."""
    warnings: List[str] = []
    if interfaces is None:
        interfaces, real_masks = local_ipv4_interfaces()
        if not real_masks and interfaces:
            warnings.append(
                "Netmasks could not be read; subnet broadcasts are guessed "
                "(/8 for 2.x and 10.x, /24 otherwise)."
            )
    targets = [LIMITED_BROADCAST]
    local_ips: List[str] = []
    for ip, mask in interfaces:
        try:
            addr = ipaddress.IPv4Address(ip)
        except ValueError:
            continue
        local_ips.append(ip)
        if addr.is_loopback or addr.is_unspecified:
            continue
        try:
            network = ipaddress.IPv4Network(f"{ip}/{mask or _guess_netmask(ip)}", strict=False)
        except ValueError:
            continue
        if network.prefixlen >= 31:
            continue
        bcast = str(network.broadcast_address)
        if bcast not in targets:
            targets.append(bcast)
    return targets, local_ips, warnings


# --------------------------------------------------------------------------
# The socket part
# --------------------------------------------------------------------------

@dataclass
class DiscoveryResult:
    nodes: List[ArtNetNode]
    warnings: List[str]
    listen_port: int
    polled: List[str]
    timeout: float
    skipped_packets: int = 0


def _open_socket(socket_factory: Callable[..., socket.socket], warnings: List[str]):
    sock = socket_factory(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    # No SO_REUSEADDR: on Windows that would let discovery take datagrams away
    # from whatever else already listens on 6454. Exclusive use makes the bind
    # fail instead, and discovery falls back to an ephemeral port.
    exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
    if exclusive is not None:
        try:
            sock.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        except OSError:
            pass
    try:
        sock.bind(("", ARTNET_PORT))
    except OSError:
        sock.bind(("", 0))
        warnings.append(
            "Port 6454 is in use by another program on this computer, so discovery "
            "listened on a spare port. Nodes that reply only to port 6454 (as the "
            "Art-Net spec asks) will be missed; close the other Art-Net program "
            "and scan again to see every node."
        )
    try:
        listen_port = sock.getsockname()[1]
    except OSError:
        listen_port = 0
    return sock, listen_port


def discover_nodes(
    timeout: float = DEFAULT_TIMEOUT,
    *,
    socket_factory: Callable[..., socket.socket] = socket.socket,
    targets: Optional[List[str]] = None,
    local_ips: Optional[List[str]] = None,
    clock: Callable[[], float] = time.monotonic,
) -> DiscoveryResult:
    """Broadcast one ArtPoll and gather ArtPollReply for ``timeout`` seconds.

    Blocking. Run it in a thread from async code.
    """
    timeout = clamp_timeout(timeout)
    warnings: List[str] = []
    if targets is None:
        targets, found_ips, target_warnings = broadcast_targets()
        warnings.extend(target_warnings)
        if local_ips is None:
            local_ips = found_ips
    local = set(local_ips or [])

    sock, listen_port = _open_socket(socket_factory, warnings)
    replies: List[ArtNetNode] = []
    skipped = 0
    try:
        packet = build_artpoll()
        sent = 0
        for target in targets:
            try:
                sock.sendto(packet, (target, ARTNET_PORT))
                sent += 1
            except OSError as e:
                logger.debug("ArtPoll to %s failed: %s", target, e)
        if not sent:
            warnings.append(
                "The ArtPoll could not be sent on any network. Check this computer "
                "is connected to the lighting network."
            )
            return DiscoveryResult([], warnings, listen_port, list(targets), timeout)

        deadline = clock() + timeout
        while True:
            remaining = deadline - clock()
            if remaining <= 0:
                break
            try:
                sock.settimeout(min(remaining, 0.25))
                data, addr = sock.recvfrom(2048)
            except (socket.timeout, TimeoutError, BlockingIOError):
                continue
            except ConnectionResetError:
                # Windows reports an ICMP unreachable from an earlier send here.
                continue
            except OSError as e:
                warnings.append(f"Listening stopped early: {e}")
                break
            if len(data) >= 10 and data.startswith(ARTNET_ID):
                opcode = data[8] | (data[9] << 8)
                if opcode != OP_POLL_REPLY:
                    # Our own poll looping back, another controller's poll, or
                    # ArtDmx (ours or a console's broadcast) landing on 6454:
                    # normal traffic, not a broken reply worth a warning.
                    continue
            node = parse_artpoll_reply(data, addr)
            if node is None:
                skipped += 1
                continue
            node.is_local = node.ip in local
            replies.append(node)
    finally:
        try:
            sock.close()
        except OSError:
            pass

    if skipped:
        warnings.append(f"Ignored {skipped} packet(s) that were not a readable ArtPollReply.")
    return DiscoveryResult(dedupe_nodes(replies), warnings, listen_port, list(targets), timeout, skipped)
