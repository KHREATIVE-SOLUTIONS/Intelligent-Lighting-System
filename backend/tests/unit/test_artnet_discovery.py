"""
Art-Net node discovery
======================

ArtPoll bytes, ArtPollReply parsing against byte-exact fixtures laid out from
the Art-Net 4 ArtPollReply table, the mapping from a node's Port-Addresses to
this app's universe numbers, and the two endpoints. No real network: the
socket layer is a fake.
"""

import socket
import struct

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.endpoints import dmx as dmx_endpoints
from app.schemas.dmx import ArtNetConfig
from app.services.dmx import artnet_discovery as disco
from app.services.dmx.dmx_controller import ArtNetProtocol


# --------------------------------------------------------------------------
# Fixtures: ArtPollReply packets built field by field from the spec table
# --------------------------------------------------------------------------

def _pad(text: str, size: int) -> bytes:
    raw = text.encode("ascii")[: size - 1]
    return raw + b"\x00" * (size - len(raw))


def artpoll_reply(
    *,
    ip=(2, 0, 0, 10),
    firmware=0x0102,
    net=0,
    sub=0,
    oem=0x2C00,
    status1=0xD2,
    esta=0x414D,  # "MA" little-endian: 'M'=0x4D lo, 'A'=0x41 hi
    short="NODE",
    long="Node",
    report="#0001 [0001] Power On Tests successful",
    num_ports=1,
    port_types=(0x80, 0, 0, 0),
    good_input=(0, 0, 0, 0),
    good_output=(0x80, 0, 0, 0),
    sw_in=(0, 0, 0, 0),
    sw_out=(0, 0, 0, 0),
    mac=(0x00, 0x0A, 0x9C, 0x01, 0x02, 0x03),
    bind_ip=None,
    bind_index=1,
    status2=0x0E,
) -> bytes:
    """A full 239-byte Art-Net 4 ArtPollReply."""
    pkt = bytearray()
    pkt += b"Art-Net\x00"                       # 0  ID
    pkt += struct.pack("<H", 0x2100)            # 8  OpCode, low byte first
    pkt += bytes(ip)                            # 10 IP
    pkt += struct.pack("<H", 6454)              # 14 Port, low byte first
    pkt += struct.pack(">H", firmware)          # 16 VersInfoH, VersInfoL
    pkt += bytes([net, sub])                    # 18 NetSwitch, 19 SubSwitch
    pkt += struct.pack(">H", oem)               # 20 OemHi, Oem
    pkt += bytes([0])                           # 22 Ubea
    pkt += bytes([status1])                     # 23 Status1
    pkt += struct.pack("<H", esta)              # 24 EstaManLo, EstaManHi
    pkt += _pad(short, 18)                      # 26 ShortName
    pkt += _pad(long, 64)                       # 44 LongName
    pkt += _pad(report, 64)                     # 108 NodeReport
    pkt += struct.pack(">H", num_ports)         # 172 NumPortsHi, NumPortsLo
    pkt += bytes(port_types)                    # 174 PortTypes
    pkt += bytes(good_input)                    # 178 GoodInput
    pkt += bytes(good_output)                   # 182 GoodOutput
    pkt += bytes(sw_in)                         # 186 SwIn
    pkt += bytes(sw_out)                        # 190 SwOut
    pkt += bytes([0, 0, 0])                     # 194 AcnPriority, SwMacro, SwRemote
    pkt += bytes(3)                             # 197 Spare
    pkt += bytes([0])                           # 200 Style (StNode)
    pkt += bytes(mac)                           # 201 MAC
    pkt += bytes(bind_ip or ip)                 # 207 BindIp
    pkt += bytes([bind_index])                  # 211 BindIndex
    pkt += bytes([status2])                     # 212 Status2
    pkt += bytes(4)                             # 213 GoodOutputB
    pkt += bytes([0])                           # 217 Status3
    pkt += bytes(6)                             # 218 DefaultRespUID
    pkt += bytes(15)                            # 224 Filler to 239
    assert len(pkt) == 239
    return bytes(pkt)


# What a grandMA2 NODE4 on the classic 2.x range reports: four DMX output
# ports on Net 0, Sub-Net 1, universes 0-3 (MA's universes 17-20).
GRANDMA2_NODE4 = artpoll_reply(
    ip=(2, 0, 0, 50),
    firmware=0x0305,
    net=0,
    sub=1,
    oem=0x0BFF,
    short="MA NODE4",
    long="MA Lighting grandMA2 NODE4 1K",
    report="#0001 [0042] OK",
    num_ports=4,
    port_types=(0x80, 0x80, 0x80, 0x80),
    good_output=(0x80, 0x80, 0x80, 0x00),
    sw_out=(0, 1, 2, 3),
    mac=(0x00, 0x0C, 0x1D, 0xAA, 0xBB, 0xCC),
)

ENTTEC_ODE = artpoll_reply(
    ip=(10, 0, 0, 20),
    short="ODE Mk2",
    long="ENTTEC ODE Mk2",
    esta=0x454E,
    num_ports=2,
    port_types=(0x80, 0xC0, 0, 0),
    sw_out=(0, 1, 0, 0),
    sw_in=(0, 5, 0, 0),
)


# --------------------------------------------------------------------------
# ArtPoll
# --------------------------------------------------------------------------

def test_artpoll_is_the_exact_fourteen_bytes():
    assert disco.build_artpoll() == bytes([
        0x41, 0x72, 0x74, 0x2D, 0x4E, 0x65, 0x74, 0x00,  # "Art-Net\0"
        0x00, 0x20,                                      # OpCode 0x2000, low byte first
        0x00, 0x0E,                                      # ProtVer 14, high byte first
        0x00,                                            # Flags: one reply, no subscription
        0x00,                                            # DiagPriority
    ])


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

def test_grandma2_node4_reply_reads_every_field():
    node = disco.parse_artpoll_reply(GRANDMA2_NODE4, ("2.0.0.50", 6454))
    assert node is not None
    assert node.ip == "2.0.0.50" and node.reported_ip == "2.0.0.50"
    assert node.port == 6454
    assert node.firmware == 0x0305 and node.to_dict()["firmware_text"] == "3.5"
    assert (node.net_switch, node.sub_switch) == (0, 1)
    assert node.oem == 0x0BFF
    assert node.esta == 0x414D
    assert node.short_name == "MA NODE4"
    assert node.long_name == "MA Lighting grandMA2 NODE4 1K"
    assert node.node_report == "#0001 [0042] OK"
    assert node.num_ports == 4
    assert node.port_types == [0x80] * 4
    assert node.good_output == [0x80, 0x80, 0x80, 0x00]
    assert node.sw_out == [0, 1, 2, 3]
    assert node.mac == "00:0c:1d:aa:bb:cc"
    assert node.bind_ip == "2.0.0.50" and node.bind_index == 1
    assert node.status1 == 0xD2 and node.status2 == 0x0E
    assert [p.port_address for p in node.output_ports] == [16, 17, 18, 19]
    assert [p.label for p in node.ports] == ["0:1:0", "0:1:1", "0:1:2", "0:1:3"]
    assert [p.outputting for p in node.ports] == [True, True, True, False]
    assert all(p.protocol == "DMX512" for p in node.ports)
    assert node.to_dict()["supports_15bit"] is True


def test_input_only_ports_are_not_counted_as_outputs():
    node = disco.parse_artpoll_reply(ENTTEC_ODE, ("10.0.0.20", 6454))
    assert node.num_ports == 2
    assert node.ports[1].can_input and node.ports[1].can_output
    assert node.ports[1].sw_in == 5
    input_only = artpoll_reply(num_ports=2, port_types=(0x80, 0x40, 0, 0), sw_out=(0, 1, 0, 0))
    parsed = disco.parse_artpoll_reply(input_only, ("2.0.0.10", 6454))
    assert [p.port_address for p in parsed.output_ports] == [0]


def test_source_address_is_the_target_even_if_the_packet_says_otherwise():
    node = disco.parse_artpoll_reply(artpoll_reply(ip=(192, 168, 1, 99)), ("192.168.1.42", 6454))
    assert node.ip == "192.168.1.42"
    assert node.reported_ip == "192.168.1.99"


@pytest.mark.parametrize("packet", [
    b"",
    b"Art-Net\x00",
    GRANDMA2_NODE4[:100],                                # cut off mid-name
    GRANDMA2_NODE4[:193],                                # one byte short of SwOut
    b"Art-Nyt\x00" + GRANDMA2_NODE4[8:],                 # foreign header
    GRANDMA2_NODE4[:8] + b"\x00\x50" + GRANDMA2_NODE4[10:],  # ArtDmx OpCode
    bytes(range(256)) * 2,
])
def test_short_or_malformed_packets_are_skipped(packet):
    assert disco.parse_artpoll_reply(packet, ("2.0.0.1", 6454)) is None


def test_an_old_node_without_the_tail_fields_still_counts():
    node = disco.parse_artpoll_reply(GRANDMA2_NODE4[:200], ("2.0.0.50", 6454))
    assert node is not None
    assert node.mac is None and node.bind_ip is None and node.status2 is None
    assert node.bind_index == 1
    assert len(node.output_ports) == 4
    assert node.to_dict()["dhcp"] is None


def test_num_ports_above_four_is_capped():
    node = disco.parse_artpoll_reply(artpoll_reply(num_ports=9), ("2.0.0.10", 6454))
    assert node.num_ports == 4 and len(node.ports) == 4


# --------------------------------------------------------------------------
# Universe mapping
# --------------------------------------------------------------------------

@pytest.mark.parametrize("pa,net,sub,expected", [
    (0, 0, 0, 0),
    (3, 0, 0, 3),
    (16, 0, 0, 16),       # Sub-Net 1 universe 0, engine on 0:0 -> full address
    (16, 0, 1, 0),        # same port, engine on 0:1 -> its universe 0
    (19, 0, 1, 3),
    (0x123, 1, 2, 3),
    (0x123, 0, 0, 0x123),
    (5, 0, 1, None),      # 0:0:5 cannot be reached while the engine is on 0:1
    (5, 1, 0, None),
])
def test_app_universe_is_the_inverse_of_the_engines_encoding(pa, net, sub, expected):
    got = disco.app_universe_for(pa, net, sub)
    assert got == expected
    if got is not None:
        assert ArtNetProtocol.encode_port_address(got, net, sub) == pa


def test_map_universes_fills_ports_and_warns_about_unreachable_ones():
    ma = disco.parse_artpoll_reply(GRANDMA2_NODE4, ("2.0.0.50", 6454))
    low = disco.parse_artpoll_reply(artpoll_reply(short="Low"), ("2.0.0.10", 6454))
    warnings = disco.map_universes([ma, low], net=0, subnet=1)
    assert [p.app_universe for p in ma.ports] == [0, 1, 2, 3]
    assert low.ports[0].app_universe is None
    assert len(warnings) == 1 and "Low" in warnings[0] and "0:0:0" in warnings[0]

    assert disco.map_universes([ma, low], net=0, subnet=0) == []
    assert [p.app_universe for p in ma.ports] == [16, 17, 18, 19]


# --------------------------------------------------------------------------
# Dedupe and timeout
# --------------------------------------------------------------------------

def test_dedupe_keeps_one_per_ip_and_bind_index():
    a1 = disco.parse_artpoll_reply(artpoll_reply(bind_index=1, short="A1"), ("2.0.0.10", 6454))
    a1_again = disco.parse_artpoll_reply(artpoll_reply(bind_index=1, short="A1b"), ("2.0.0.10", 6454))
    a0 = disco.parse_artpoll_reply(artpoll_reply(bind_index=0, short="A0"), ("2.0.0.10", 6454))
    a2 = disco.parse_artpoll_reply(artpoll_reply(bind_index=2, short="A2"), ("2.0.0.10", 6454))
    b = disco.parse_artpoll_reply(artpoll_reply(short="B"), ("2.0.0.9", 6454))
    nodes = disco.dedupe_nodes([a1, a2, a1_again, a0, b])
    assert [(n.ip, n.short_name) for n in nodes] == [
        ("2.0.0.9", "B"), ("2.0.0.10", "A0"), ("2.0.0.10", "A2"),
    ], "BindIndex 0 and 1 are both the root; the last reply wins; sorted by IP"


@pytest.mark.parametrize("given,expected", [
    (None, 2.0), (2, 2.0), (0, 0.5), (-3, 0.5), (0.2, 0.5), (5, 5.0),
    (60, 5.0), (1.25, 1.25), ("x", 2.0), (float("nan"), 2.0),
])
def test_timeout_is_clamped(given, expected):
    assert disco.clamp_timeout(given) == expected


# --------------------------------------------------------------------------
# Where the poll goes
# --------------------------------------------------------------------------

def test_broadcast_targets_from_interfaces():
    targets, local, warnings = disco.broadcast_targets([
        ("127.0.0.1", "255.0.0.0"),
        ("2.0.0.5", "255.0.0.0"),
        ("192.168.1.20", "255.255.255.0"),
        ("10.1.2.3", None),          # guessed /8
        ("192.168.1.21", "255.255.255.0"),
    ])
    assert targets == ["255.255.255.255", "2.255.255.255", "192.168.1.255", "10.255.255.255"]
    assert "127.0.0.1" in local and "2.0.0.5" in local
    assert warnings == []


# --------------------------------------------------------------------------
# The socket layer, faked
# --------------------------------------------------------------------------

class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class FakeSocket:
    """Plays a queue of datagrams; each recv with nothing left burns its timeout."""

    def __init__(self, clock, inbox, busy_ports=(), send_error=None):
        self.clock = clock
        self.inbox = list(inbox)
        self.busy_ports = set(busy_ports)
        self.send_error = send_error
        self.sent = []
        self.bound = None
        self.sockopts = []
        self.timeout = None
        self.closed = False

    def setsockopt(self, level, opt, value):
        self.sockopts.append((level, opt, value))

    def bind(self, addr):
        if addr[1] in self.busy_ports:
            raise OSError(10048, "Only one usage of each socket address")
        self.bound = (addr[0], addr[1] or 50123)

    def getsockname(self):
        return self.bound

    def sendto(self, data, addr):
        if self.send_error:
            raise self.send_error
        self.sent.append((data, addr))

    def settimeout(self, t):
        self.timeout = t

    def recvfrom(self, size):
        if self.inbox:
            item = self.inbox.pop(0)
            self.clock.now += 0.01
            if isinstance(item, BaseException):
                raise item
            return item
        self.clock.now += self.timeout
        raise socket.timeout()

    def close(self):
        self.closed = True


def _run(inbox, **kwargs):
    clock = FakeClock()
    made = []
    sock_kwargs = {k: kwargs.pop(k) for k in ("busy_ports", "send_error") if k in kwargs}

    def factory(*_):
        s = FakeSocket(clock, inbox, **sock_kwargs)
        made.append(s)
        return s

    result = disco.discover_nodes(
        kwargs.pop("timeout", 2.0),
        socket_factory=factory,
        targets=kwargs.pop("targets", ["255.255.255.255", "2.255.255.255"]),
        local_ips=kwargs.pop("local_ips", ["2.0.0.5"]),
        clock=clock,
    )
    return result, made[0], clock


def test_discovery_polls_every_target_listens_and_dedupes():
    inbox = [
        (disco.build_artpoll(), ("2.0.0.5", 6454)),           # our own poll looping back
        (GRANDMA2_NODE4, ("2.0.0.50", 6454)),
        # Broadcast ArtDmx (the engine's own, or a console's) on 6454: not junk.
        (b"Art-Net\x00\x00\x50\x00\x0e\x01\x00\x00\x00\x02\x00" + bytes(512), ("2.0.0.5", 6454)),
        ConnectionResetError(10054, "reset"),                  # Windows ICMP noise
        (b"garbage", ("2.0.0.77", 6454)),
        (GRANDMA2_NODE4[:120], ("2.0.0.78", 6454)),
        (ENTTEC_ODE, ("10.0.0.20", 6454)),
        (GRANDMA2_NODE4, ("2.0.0.50", 6454)),                 # same node answered twice
        (artpoll_reply(short="Previs"), ("2.0.0.5", 6454)),   # a program on this computer
    ]
    result, sock, clock = _run(inbox)
    assert [d for d, _ in sock.sent] == [disco.build_artpoll()] * 2
    assert [a for _, a in sock.sent] == [("255.255.255.255", 6454), ("2.255.255.255", 6454)]
    assert sock.bound == ("", 6454)
    assert (socket.SOL_SOCKET, socket.SO_BROADCAST, 1) in sock.sockopts
    assert all(opt != getattr(socket, "SO_REUSEADDR", -1) for _, opt, _ in sock.sockopts)
    assert sock.closed
    assert [n.ip for n in result.nodes] == ["2.0.0.5", "2.0.0.50", "10.0.0.20"]
    assert [n.is_local for n in result.nodes] == [True, False, False]
    assert result.skipped_packets == 2
    assert result.listen_port == 6454
    assert clock.now >= 102.0, "listened for the whole timeout"
    assert any("Ignored 2" in w for w in result.warnings)


def test_busy_6454_falls_back_to_a_spare_port_and_says_so():
    result, sock, _ = _run([(GRANDMA2_NODE4, ("2.0.0.50", 6454))], busy_ports={6454})
    assert sock.bound == ("", 50123)
    assert result.listen_port == 50123
    assert len(result.nodes) == 1
    assert any("6454" in w and "missed" in w for w in result.warnings)


def test_timeout_is_clamped_in_the_scan():
    result, _, clock = _run([], timeout=60)
    assert result.timeout == 5.0
    assert 105.0 <= clock.now < 105.5


def test_a_scan_that_cannot_send_reports_it():
    result, sock, _ = _run([], send_error=OSError(10051, "Network is unreachable"))
    assert result.nodes == []
    assert any("could not be sent" in w for w in result.warnings)
    assert sock.closed


def test_the_scan_never_sends_anything_but_artpoll():
    inbox = [(GRANDMA2_NODE4, ("2.0.0.50", 6454))]
    _, sock, _ = _run(inbox)
    for data, _ in sock.sent:
        assert data[8:10] == b"\x00\x20"


# --------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------

class StubController:
    def __init__(self, net=0, subnet=0, ip="255.255.255.255", universes=(0, 1)):
        self.config = ArtNetConfig(ip_address=ip, broadcast=ip == "255.255.255.255",
                                   net=net, subnet=subnet, universes=[0])
        self.universes = {u: None for u in universes}
        self.updates = []
        self.is_connected = True

    @property
    def active_universes(self):
        return list(self.universes)

    @property
    def target_ip(self):
        return "255.255.255.255" if self.config.broadcast else self.config.ip_address

    async def update_config(self, config):
        self.updates.append(config)
        self.config = config

    def get_transmit_status(self):
        return {"connected": self.is_connected, "target_ip": self.target_ip,
                "port": self.config.port, "broadcast": self.config.broadcast}


def _client(controller, **state):
    app = FastAPI()
    app.include_router(dmx_endpoints.router, prefix="/api/dmx")
    app.state.dmx_controller = controller
    for k, v in state.items():
        setattr(app.state, k, v)
    return TestClient(app)


def _fake_scan(monkeypatch, nodes, warnings=(), seen=None):
    def fake(timeout):
        if seen is not None:
            seen.append(timeout)
        parsed = [disco.parse_artpoll_reply(p, a) for p, a in nodes]
        return disco.DiscoveryResult(parsed, list(warnings), 6454, ["255.255.255.255"], timeout)

    monkeypatch.setattr(disco, "discover_nodes", fake)


def test_discover_endpoint_lists_nodes_in_app_universes(monkeypatch):
    seen = []
    _fake_scan(monkeypatch, [
        (GRANDMA2_NODE4, ("2.0.0.50", 6454)),
        (artpoll_reply(short="Low"), ("2.0.0.10", 6454)),
    ], seen=seen)
    controller = StubController(net=0, subnet=1, ip="2.0.0.50", universes=(0, 1, 7))
    res = _client(controller).get("/api/dmx/artnet/discover", params={"timeout": 30})
    assert res.status_code == 200
    body = res.json()
    assert seen == [5.0]
    assert body["timeout"] == 5.0
    assert body["current_target"] == "2.0.0.50"
    by_name = {n["short_name"]: n for n in body["nodes"]}
    ma, low = by_name["MA NODE4"], by_name["Low"]
    assert ma["short_name"] == "MA NODE4"
    assert ma["universes_out"] == [0, 1, 2, 3]
    assert ma["port_addresses_out"] == [16, 17, 18, 19]
    assert ma["drives_live_universes"] == [0, 1]
    assert ma["is_current_target"] is True
    assert [p["app_universe"] for p in ma["ports"]] == [0, 1, 2, 3]
    assert low["universes_out"] == [] and low["is_current_target"] is False
    assert any("Low" in w for w in body["warnings"])
    assert controller.updates == [], "discovery changes nothing"


def test_discover_endpoint_with_nothing_found(monkeypatch):
    _fake_scan(monkeypatch, [])
    body = _client(StubController()).get("/api/dmx/artnet/discover").json()
    assert body["nodes"] == [] and body["timeout"] == 2.0


def test_discover_endpoint_reports_a_socket_failure(monkeypatch):
    def broken(timeout):
        raise OSError(10013, "access denied")

    monkeypatch.setattr(disco, "discover_nodes", broken)
    res = _client(StubController()).get("/api/dmx/artnet/discover")
    assert res.status_code == 503 and "access denied" in res.json()["detail"]


def test_use_node_points_output_at_the_node_and_keeps_net_and_universes():
    controller = StubController(net=0, subnet=1)
    controller.config.universes = [0, 1, 2]
    res = _client(controller, dmx_output_held=False).post(
        "/api/dmx/artnet/use-node", json={"ip": " 2.0.0.50 "})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["target"] == "2.0.0.50" and body["mode"] == "unicast"
    assert body["port"] == 6454 and body["output_held"] is False
    cfg = controller.updates[-1]
    assert (cfg.ip_address, cfg.broadcast, cfg.net, cfg.subnet) == ("2.0.0.50", False, 0, 1)
    assert cfg.universes == [0, 1, 2]


@pytest.mark.parametrize("ip", [
    "", "node", "2.0.0", "2.0.0.256", "::1", "fe80::1",
    "0.0.0.0", "255.255.255.255", "239.255.0.1", "2.255.255.255", "192.168.1.255",
    "240.0.0.1",
])
def test_use_node_rejects_anything_but_one_ipv4_unicast_address(ip):
    controller = StubController()
    res = _client(controller).post("/api/dmx/artnet/use-node", json={"ip": ip})
    assert res.status_code == 400, ip
    assert controller.updates == []


def test_use_node_reports_a_held_output():
    res = _client(StubController(), dmx_output_held=True).post(
        "/api/dmx/artnet/use-node", json={"ip": "10.0.0.20"})
    assert res.json()["output_held"] is True


def test_configure_unicast_still_goes_through_the_same_path():
    controller = StubController(net=0, subnet=2)
    res = _client(controller).post("/api/dmx/previs/configure-unicast",
                                   params={"target_ip": "192.168.1.30"})
    assert res.status_code == 200
    cfg = controller.updates[-1]
    assert (cfg.ip_address, cfg.net, cfg.subnet, cfg.universes) == ("192.168.1.30", 0, 2, [0])
