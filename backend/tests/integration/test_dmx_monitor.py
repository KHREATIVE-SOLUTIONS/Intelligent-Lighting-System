"""
DMX Output Monitor
==================

The monitor must show what actually left, not what a writer asked for. So the
captured frame is compared with the bytes a fake socket was handed, under
grand master and blackout. The channel map is read for multi-mode fixtures and
for a fixture running past channel 512. The websocket push is throttled and
runs only while someone is subscribed.

No real socket is opened: the controller gets a recorder and its transmitter
is stepped by hand.
"""

import asyncio
from types import SimpleNamespace

import numpy as np
import pytest
from starlette.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.services.dmx.dmx_controller import DMXController
from app.services.dmx.monitor import (
    WireCapture, attribute_label, build_channel_map, push_monitor_frames,
)
from app.services.dmx.output_stage import ROLE_FIXED, ROLE_INTENSITY
from app.services.effects.fixture_groups import Fixture, FixtureGroupManager
from app.services.rig.rig_loader import build_manager_from_rig


class Recorder:
    """Stands in for the UDP socket. Keeps what it was asked to send."""

    def __init__(self):
        self.packets = []

    def sendto(self, packet, target):
        universe = packet[14] | (packet[15] << 8)
        self.packets.append((universe, bytes(packet[18:])))

    def last(self, universe=0):
        return [data for u, data in self.packets if u == universe][-1]

    def close(self):
        pass


class Refusing(Recorder):
    def sendto(self, packet, target):
        raise OSError("network unreachable")


@pytest.fixture
def controller():
    ctrl = DMXController()
    ctrl.config.ip_address = "127.0.0.1"
    ctrl.config.broadcast = False
    ctrl.socket = Recorder()
    ctrl.is_connected = True   # no thread: the tests step the transmitter
    return ctrl


def drive(controller, universe, values):
    controller.write_universe(universe, list(values) + [0] * (512 - len(values)))


# ---------------------------------------------------------------------------
# Capture
# ---------------------------------------------------------------------------


def test_the_captured_frame_is_what_went_on_the_wire(controller):
    drive(controller, 0, [10, 20, 30, 40])
    controller._transmit_frame(1.0)
    snap = controller.wire_capture.snapshot(0)
    assert bytes(snap["values"]) == controller.socket.last(0)
    assert snap["frame_count"] == 1


def test_the_capture_shows_the_grand_master_applied(controller):
    # Slot 0 a dimmer, slot 1 a pan: the master scales one and not the other.
    controller.output_stage.set_patch({0: [{0: ROLE_INTENSITY, 1: ROLE_FIXED}]})
    controller.output_stage.set_master(0.5)
    drive(controller, 0, [40, 200])
    for step in range(3):
        controller._transmit_frame(1.0 + step * 0.025)
    values = controller.wire_capture.snapshot(0)["values"]
    assert bytes(values) == controller.socket.last(0)
    assert values[0] == 20          # 40 at half master
    assert values[1] == 200         # position is never mastered
    assert controller.universes[0].data[0] == 40   # the buffer still holds the request


def test_the_capture_shows_the_blackout_not_the_buffer(controller):
    controller.output_stage.set_patch({0: [{0: ROLE_INTENSITY, 1: ROLE_FIXED}]})
    drive(controller, 0, [255, 128, 77])
    controller.output_stage.blackout()
    controller._transmit_frame(1.0)
    values = controller.wire_capture.snapshot(0)["values"]
    assert bytes(values) == controller.socket.last(0)
    assert values[0] == 0           # dimmer dark
    assert values[2] == 0           # unpatched counts as light, dark too
    assert values[1] == 128         # position left where it was
    assert values != controller.universes[0].data


def test_a_send_that_failed_is_not_shown_as_sent(controller):
    controller.socket = Refusing()
    drive(controller, 0, [255])
    controller._transmit_frame(1.0)
    assert controller.wire_capture.snapshot(0) is None
    assert controller.wire_capture.frame_count(0) == 0


def test_a_failed_stage_shows_the_dark_frame_it_sent(controller, monkeypatch):
    drive(controller, 0, [255] * 8)

    def broken(frames, now):
        raise RuntimeError("stage broke")

    monkeypatch.setattr(controller.output_stage, "process", broken)
    controller._transmit_frame(1.0)
    assert controller.wire_capture.snapshot(0)["values"] == [0] * 512


def test_the_final_blackout_on_stop_is_captured(controller):
    drive(controller, 0, [255] * 4)
    controller._transmit_frame(1.0)
    controller._send_final_blackout(controller.socket)
    snap = controller.wire_capture.snapshot(0)
    assert snap["values"] == [0] * 512
    assert snap["frame_count"] == 1 + controller.FINAL_BLACKOUT_REPEATS


def test_capture_keeps_a_reference_not_a_copy(controller):
    drive(controller, 0, [1, 2, 3])
    controller._transmit_frame(1.0)
    stored = controller.wire_capture._universes[0].frame
    assert isinstance(stored, bytes) and len(stored) == 512


def test_the_rate_is_measured_and_falls_to_zero_when_sending_stops():
    clock = SimpleNamespace(t=0.0)
    capture = WireCapture(clock=lambda: clock.t, wall=lambda: clock.t)
    for _ in range(81):
        capture.note(0, bytes(512))
        clock.t += 0.025
    snap = capture.snapshot(0)
    assert 38.0 <= snap["fps"] <= 42.0
    assert snap["live"]
    clock.t += 5.0
    assert capture.snapshot(0)["fps"] == 0.0
    assert not capture.snapshot(0)["live"]


# ---------------------------------------------------------------------------
# Channel map
# ---------------------------------------------------------------------------


def _profile_with_two_modes():
    profile = SimpleNamespace(
        id=1, manufacturer="Acme", model="Wash 7", fixture_type="wash",
        pan_range=540.0, tilt_range=270.0, modes=[],
    )

    def mode(mode_id, name, types):
        return SimpleNamespace(
            id=mode_id, fixture_id=1, name=name, channel_count=len(types),
            channels=[
                SimpleNamespace(
                    id=mode_id * 100 + n, channel_number=n, channel_type=t, name=t.title(),
                    default_value=0, min_value=0, max_value=255,
                    is_fine=False, coarse_channel=None, value_ranges=None,
                )
                for n, t in enumerate(types, start=1)
            ],
        )

    basic = mode(1, "4ch", ["red", "green", "blue", "white"])
    extended = mode(2, "8ch", ["dimmer", "red", "green", "blue", "white", "strobe", "pan", "tilt"])
    profile.modes.extend([basic, extended])
    return profile, basic, extended


def _patch(rf_id, profile, mode, address, universe=0):
    return SimpleNamespace(
        id=rf_id, name=f"Wash {rf_id}", fixture=profile, mode=mode, mode_id=mode.id,
        dmx_address=address, universe=universe, is_active=True, group_name=None, zone=None,
        position_x=0.0, position_y=0.0, position_z=0.0,
    )


def test_the_map_follows_each_fixtures_mode():
    profile, basic, extended = _profile_with_two_modes()
    rig = SimpleNamespace(id=1, name="Two modes", fixtures=[
        _patch(1, profile, basic, 1),
        _patch(2, profile, extended, 11),
    ])
    manager = build_manager_from_rig(rig)
    patch = build_channel_map(manager.fixtures.values(), 0)

    first, second = patch["fixtures"]
    assert (first["start"], first["end"], first["mode"]) == (1, 4, "4ch")
    assert (second["start"], second["end"], second["mode"]) == (11, 18, "8ch")
    assert second["profile"] == "Acme Wash 7"

    channels = patch["channels"]
    assert channels[0]["attribute"] == "Red"
    assert channels[3]["attribute"] == "White"
    assert channels[4] is None                       # nothing patched at 5
    assert channels[10]["attribute"] == "Dimmer"
    assert channels[10]["fixture"] == 1
    assert channels[16]["attribute"] == "Pan"
    assert patch["patched_channels"] == 12
    assert not any(f["overflow"] for f in patch["fixtures"])


def test_the_map_uses_the_profiles_own_channel_names():
    profile, _, extended = _profile_with_two_modes()
    extended.channels[5].channel_type = "other"
    extended.channels[5].name = "Macro"
    rig = SimpleNamespace(id=1, name="Named", fixtures=[_patch(1, profile, extended, 1)])
    manager = build_manager_from_rig(rig)
    channels = build_channel_map(manager.fixtures.values(), 0)["channels"]
    assert channels[5]["attribute"] == "Macro"     # not "Other"
    assert channels[0]["attribute"] == "Dimmer"


def test_a_fixture_running_past_512_is_flagged_overflow():
    profile, _, extended = _profile_with_two_modes()
    rig = SimpleNamespace(id=1, name="Edge", fixtures=[_patch(1, profile, extended, 509)])
    manager = build_manager_from_rig(rig)
    patch = build_channel_map(manager.fixtures.values(), 0)

    (entry,) = patch["fixtures"]
    assert entry["overflow"] is True
    assert entry["overflow_channels"] == 4           # 509..516, four lost
    assert entry["end"] == 512
    assert [c["attribute"] for c in patch["channels"][508:]] == ["Dimmer", "Red", "Green", "Blue"]


def test_unnamed_slots_in_the_span_still_belong_to_the_fixture():
    fixture = Fixture(id="f1", name="Spot", dmx_address=20, channels={"dimmer": 0, "pan": 2})
    fixture.channel_span = 5
    patch = build_channel_map([fixture], 0)
    labels = [c and c["attribute"] for c in patch["channels"][19:25]]
    assert labels == ["Dimmer", "Ch 2", "Pan", "Ch 4", "Ch 5", None]


def test_a_double_patch_is_reported_not_hidden():
    a = Fixture(id="a", name="A", dmx_address=1, channels={"red": 0, "green": 1, "blue": 2})
    b = Fixture(id="b", name="B", dmx_address=3, channels={"dimmer": 0})
    patch = build_channel_map([b, a], 0)
    assert patch["channels"][2]["fixture"] == 0      # lower address owns the cell
    assert patch["channels"][2]["also"] == [1]
    assert patch["conflicts"] == [3]


def test_only_fixtures_on_the_universe_are_mapped():
    a = Fixture(id="a", name="A", dmx_address=1, universe=0, channels={"dimmer": 0})
    b = Fixture(id="b", name="B", dmx_address=1, universe=2, channels={"dimmer": 0})
    assert [f["id"] for f in build_channel_map([a, b], 2)["fixtures"]] == ["b"]


def test_attribute_labels_read_like_a_console():
    assert attribute_label("pan_fine") == "Pan Fine"
    assert attribute_label("red_2") == "Red 2"
    assert attribute_label("uv") == "UV"
    assert attribute_label("color_wheel") == "Color Wheel"


# ---------------------------------------------------------------------------
# HTTP routes
# ---------------------------------------------------------------------------


@pytest.fixture
def client(monkeypatch, controller):
    monkeypatch.setattr(settings, "AUTH_ENABLED", False)
    manager = FixtureGroupManager()
    manager.add_fixtures([
        Fixture(id="mh1", name="MH 1", dmx_address=1, universe=0,
                channels={"pan": 0, "tilt": 1, "dimmer": 2}),
        Fixture(id="par1", name="Par 1", dmx_address=1, universe=3,
                channels={"red": 0, "green": 1, "blue": 2}),
    ])
    engine = SimpleNamespace(fixtures=manager, _output_held=False)
    monkeypatch.setattr(app.state, "dmx_controller", controller, raising=False)
    monkeypatch.setattr(app.state, "effects_engine", engine, raising=False)
    monkeypatch.setattr(app.state, "dmx_output_held", False, raising=False)
    return TestClient(app)


def test_the_monitor_route_returns_values_rate_and_map(client, controller):
    drive(controller, 0, [1, 2, 3])
    controller._transmit_frame(1.0)
    body = client.get("/api/dmx/monitor", params={"universe": 0}).json()
    assert body["sent"] is True
    assert len(body["values"]) == 512
    assert bytes(body["values"]) == controller.socket.last(0)
    assert body["frame_count"] == 1
    assert "fps" in body and "last_send_time" in body
    assert body["patch"]["channels"][2]["attribute"] == "Dimmer"
    assert body["patch"]["fixtures"][0]["name"] == "MH 1"


def test_asking_about_an_unknown_universe_creates_nothing(client, controller):
    before = dict(controller.universes)
    body = client.get("/api/dmx/monitor", params={"universe": 9}).json()
    assert body["sent"] is False
    assert body["values"] == [0] * 512
    assert controller.universes == before
    client.get("/api/dmx/monitor/universes")
    assert controller.universes == before


def test_universe_listing_names_patched_and_sent(client, controller):
    drive(controller, 5, [9])
    controller._transmit_frame(1.0)
    rows = {r["universe"]: r for r in client.get("/api/dmx/monitor/universes").json()["universes"]}
    assert set(rows) == {0, 3, 5}
    assert rows[0]["patched"] and not rows[0]["sent"]
    assert rows[3]["fixtures"] == 1
    assert rows[5]["sent"] and not rows[5]["patched"]


def test_a_bad_universe_is_refused(client):
    assert client.get("/api/dmx/monitor", params={"universe": 40000}).status_code == 422


# ---------------------------------------------------------------------------
# Websocket push
# ---------------------------------------------------------------------------


class _Stop(Exception):
    pass


def test_the_push_is_throttled_to_ten_a_second():
    """The transmitter sends at 40 fps; one client hears at most 10 of them a second."""
    clock = SimpleNamespace(t=0.0)
    capture = WireCapture(clock=lambda: clock.t, wall=lambda: clock.t)
    sent = []

    async def send(message):
        sent.append((clock.t, message))

    async def sleep(delay):
        # Four wire frames go out in each 100 ms the pusher sleeps.
        end = clock.t + delay
        while clock.t + 0.025 <= end + 1e-9:
            clock.t += 0.025
            capture.note(1, bytes([int(clock.t * 40) % 256]) + bytes(511))
        clock.t = end
        if clock.t >= 2.0 - 1e-9:
            raise _Stop()

    with pytest.raises(_Stop):
        asyncio.run(push_monitor_frames(send, capture, 1, clock=lambda: clock.t, sleep=sleep))

    assert len(sent) <= 21                     # 2 s at 10 Hz, plus the first
    assert capture.frame_count(1) == 80        # while 80 frames went out
    times = [t for t, _ in sent]
    assert all(b - a >= 0.1 - 1e-6 for a, b in zip(times, times[1:]))
    assert sent[-1][1]["type"] == "dmx_monitor"
    assert sent[-1][1]["data"]["universe"] == 1


def test_an_idle_universe_is_still_heard_once_a_second():
    clock = SimpleNamespace(t=0.0)
    capture = WireCapture(clock=lambda: clock.t, wall=lambda: clock.t)
    capture.note(0, bytes(512))
    sent = []

    async def send(message):
        sent.append(clock.t)

    async def sleep(delay):
        clock.t += delay
        if clock.t >= 3.0 - 1e-9:
            raise _Stop()

    with pytest.raises(_Stop):
        asyncio.run(push_monitor_frames(send, capture, 0, clock=lambda: clock.t, sleep=sleep))
    assert 3 <= len(sent) <= 4


def test_the_socket_pushes_only_while_subscribed(client, controller, monkeypatch):
    from app.services.dmx import monitor

    started = []
    real = monitor.push_monitor_frames

    async def counting(*args, **kwargs):
        started.append(args[2])
        return await real(*args, **kwargs)

    monkeypatch.setattr(monitor, "push_monitor_frames", counting)
    drive(controller, 2, [7, 8, 9])
    controller._transmit_frame(1.0)

    with client.websocket_connect("/ws/dmx") as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"
        assert started == []                   # nobody asked, nothing runs

        ws.send_json({"type": "monitor_subscribe", "universe": 2})
        seen = {}
        for _ in range(4):
            message = ws.receive_json()
            seen[message["type"]] = message
            if "dmx_monitor" in seen and "monitor_subscribed" in seen:
                break
        assert seen["monitor_subscribed"]["universe"] == 2
        frame = seen["dmx_monitor"]["data"]
        assert frame["universe"] == 2
        assert frame["values"][:3] == [7, 8, 9]
        assert started == [2]

        ws.send_json({"type": "monitor_unsubscribe"})
        for _ in range(4):
            if ws.receive_json()["type"] == "monitor_unsubscribed":
                break
        else:
            pytest.fail("no unsubscribe acknowledgement")


def test_a_bad_subscribe_does_not_end_the_connection(client):
    with client.websocket_connect("/ws/dmx") as ws:
        ws.send_json({"type": "monitor_subscribe", "universe": "nope"})
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"
