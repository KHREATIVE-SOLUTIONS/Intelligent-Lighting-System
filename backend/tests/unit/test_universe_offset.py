"""
Universe offset at the wire
===========================

The output's universe offset is added in one place, the single sender, and
undone in one place, the universe check. These pin the mapping both ways,
the refusal of an address below 0:0:0 (never wrapped onto universe 15), and
the switch while live: one dark frame on the old mapping and on the new, so
no node is handed another universe's levels straight from a lit frame.

No socket: the controller gets a recorder and its transmitter is stepped.
"""

import asyncio

import pytest

from app.schemas.dmx import ArtNetConfig
from app.services.dmx import artnet_discovery as disco
from app.services.dmx.dmx_controller import ArtNetProtocol, DMXController
from app.services.dmx.output_stage import StagedFrame
from app.services.dmx.universe_check import app_universe_on, art_net_label
from tests.integration.test_output_stage_wire import Recorder


@pytest.fixture
def controller():
    ctrl = DMXController()
    ctrl.config = ctrl.config.model_copy(update={"ip_address": "127.0.0.1", "broadcast": False})
    ctrl.socket = Recorder()
    ctrl.is_connected = True
    return ctrl


@pytest.mark.parametrize("net,subnet", [(0, 0), (0, 1), (1, 0), (3, 7)])
@pytest.mark.parametrize("offset", [-1, 0, 1, 16, -16])
def test_the_check_undoes_exactly_what_the_sender_does(net, subnet, offset):
    # Above 15 only on Net/Sub-Net 0:0, where a full Port-Address cannot be
    # read back as one of the engine's own 0-15 (an old ambiguity, not this one).
    extra = [16, 17, 300] if (net, subnet) == (0, 0) else []
    for universe in list(range(16)) + extra:
        address = ArtNetProtocol.wire_port_address(universe, net, subnet, offset)
        if address is None:
            assert offset < 0 and (net, subnet) == (0, 0) and universe < -offset
            continue
        assert app_universe_on(address, net, subnet, offset) == universe


def test_fifteen_plus_one_carries_into_the_next_sub_net():
    assert ArtNetProtocol.wire_port_address(15, 0, 0, 1) == 0x10
    assert art_net_label(15, 0, 0, 1) == "0:1:0"
    assert art_net_label(15, 1, 2, 1) == "1:3:0"
    assert app_universe_on(0x130, 1, 2, 1) == 15
    assert art_net_label(0, 0, 0, 1) == "0:0:1" and art_net_label(1, 0, 0, -1) == "0:0:0"


def test_discovery_maps_node_ports_through_the_offset():
    from tests.unit.test_universe_check import node

    reply = node(sw_out=(1, 2))
    disco.map_universes([reply], 0, 0, offset=1)
    assert [p.app_universe for p in reply.output_ports] == [0, 1]
    disco.map_universes([reply], 0, 0, offset=0)
    assert [p.app_universe for p in reply.output_ports] == [1, 2]


def test_an_offset_below_0_0_0_is_refused_never_wrapped(controller):
    controller.write_universe(0, [255] * 512)
    assert "below Art-Net 0:0:0" in controller.offset_problem(-1)
    with pytest.raises(ValueError):
        controller.set_universe_offset(-1)
    assert controller.universe_offset == 0

    # Even if the config were forced there, the sender refuses the packet.
    with pytest.raises(ValueError):
        controller._put_on_wire(controller.socket, 0, StagedFrame(bytes(512)), offset=-1)
    assert controller.socket.packets == []


@pytest.mark.parametrize("bad", [17, -17, True, 1.0, "1"])
def test_the_offset_range_is_minus_16_to_16(controller, bad):
    assert controller.offset_problem(bad) is not None
    with pytest.raises(ValueError):
        controller.set_universe_offset(bad)
    assert controller.universe_offset == 0


@pytest.mark.parametrize("bad", [17, -17])
def test_the_config_refuses_an_offset_out_of_range(bad):
    with pytest.raises(ValueError):
        ArtNetConfig(universe_offset=bad)


def test_not_live_the_offset_applies_at_once(controller):
    controller.is_connected = False
    controller.set_universe_offset(1)
    assert controller.config.universe_offset == 1 and controller.universe_offset == 1


def test_live_the_switch_has_a_dark_frame_on_the_old_and_the_new_mapping(controller):
    """Universe 0 is lit at 255, universe 1 at 100. Offset +1 puts app 0 on wire 1."""
    controller.write_universe(0, [255] * 512)
    controller.write_universe(1, [100] * 512)

    controller._transmit_frame(0.0)
    before = list(controller.socket.packets)
    assert sorted((u, d[0]) for u, d in before) == [(0, 255), (1, 100)]

    controller.set_universe_offset(1)
    assert controller.socket.packets == before, "asking for the switch sends nothing"
    assert controller.config.universe_offset == 0 and controller.universe_offset == 1

    controller._transmit_frame(10.0)
    switch = controller.socket.packets[len(before):]
    assert all(not any(data) for _, data in switch), "the switch frame is dark everywhere"
    assert sorted(u for u, _ in switch) == [0, 1, 1, 2], "dark on the old mapping, then on the new"
    assert controller.config.universe_offset == 1 and controller.offset_switches == 1

    controller._transmit_frame(20.0)
    after = controller.socket.packets[len(before) + len(switch):]
    assert sorted((u, d[0]) for u, d in after) == [(1, 255), (2, 100)]

    # Wire universe 1 carried app 1 (100), then dark, then app 0 (255): never one straight after the other.
    on_wire_1 = [data[0] for u, data in controller.socket.packets if u == 1]
    assert on_wire_1 == [100, 0, 0, 255]


def test_a_latched_blackout_still_holds_across_the_switch(controller):
    controller.write_universe(0, [255] * 512)
    controller.output_stage.blackout()
    controller.set_universe_offset(2)
    for n in range(4):
        controller._transmit_frame(float(n))
    assert controller.socket.packets and all(not any(d) for _, d in controller.socket.packets)
    assert {u for u, _ in controller.socket.packets[-1:]} == {2}


def test_the_offset_is_read_once_per_frame(controller, monkeypatch):
    """A switch asked for mid-frame waits for the next frame; one frame never mixes two mappings."""
    controller.write_universe(0, [255] * 512)
    controller.write_universe(1, [255] * 512)
    sent = controller._send_universe

    def ask_midway(universe, data, offset=None):
        sent(universe, data, offset)
        if universe == 0 and controller._pending_offset is None and controller.config.universe_offset == 0:
            controller.set_universe_offset(1)

    monkeypatch.setattr(controller, "_send_universe", ask_midway)
    controller._transmit_frame(0.0)
    assert sorted(u for u, _ in controller.socket.packets) == [0, 1]
    assert controller.config.universe_offset == 0, "the switch waits for the next frame"


def test_a_pending_switch_is_kept_by_disconnect_and_update_config(controller):
    controller.set_universe_offset(1)
    asyncio.run(controller.disconnect())
    assert controller.config.universe_offset == 1 and controller._pending_offset is None

    # A rebuilt config that does not mention the offset keeps it ...
    asyncio.run(controller.update_config(ArtNetConfig(ip_address="2.0.0.9")))
    assert controller.config.universe_offset == 1
    # ... and one that says so changes it.
    asyncio.run(controller.update_config(ArtNetConfig(ip_address="2.0.0.9", universe_offset=0)))
    assert controller.config.universe_offset == 0


def test_the_final_blackout_goes_out_on_the_mapping_in_use(controller):
    controller.is_connected = False
    controller.set_universe_offset(3)
    controller.write_universe(0, [255] * 512)
    controller._send_final_blackout(controller.socket)
    assert {u for u, _ in controller.socket.packets} == {3}
    assert all(not any(d) for _, d in controller.socket.packets)


def test_transmit_status_reports_the_offset(controller):
    controller.set_universe_offset(1)
    assert controller.get_transmit_status()["universe_offset"] == 1
