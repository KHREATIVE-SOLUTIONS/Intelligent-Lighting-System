"""
MIDI controller busking
=======================

A pad controller played with fake messages. mido is replaced by a fake (or
by None): no real MIDI port is listed or opened, and the fake has no
open_output, so nothing can ever be sent. Time is a fake clock shared by the
engine, the busking state and the MIDI side; frames are read from the
engine's DMX callback. Nothing is sent anywhere.
"""

import json
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.endpoints import busking as busking_endpoints
from app.services.audio import midi_clock
from app.services.audio.midi_clock import CLOCK, MidiClockInput, MidiClockSource
from app.services.effects import midi_busking as MB
from app.services.effects.busking import DEADMAN_S
from app.services.effects.effects_engine import EffectsConfig, EffectsEngine
from app.services.effects.fixture_groups import Fixture, FixtureGroupManager
from app.services.effects.midi_busking import (
    DEBOUNCE_S, GM_FULL_TRAVEL_S, KEEPALIVE_S, Mapping, MidiBusking,
    MidiBuskingInput, MidiBuskingMapper, decode, parse_mapping,
)

MOVER = {'pan': 0, 'pan_fine': 1, 'tilt': 2, 'tilt_fine': 3, 'dimmer': 4,
         'red': 5, 'green': 6, 'blue': 7}
PAR_NO_DIMMER = {'red': 0, 'green': 1, 'blue': 2}
DIM = 4
PAR_B = 102

T0 = 100.0


class Clock:
    def __init__(self, now=T0):
        self.now = now

    def __call__(self):
        return self.now


def note_on(n, vel=127, ch=1):
    return [0x90 | (ch - 1), n, vel]


def note_off(n, ch=1):
    return [0x80 | (ch - 1), n, 0]


def cc(n, value, ch=1):
    return [0xB0 | (ch - 1), n, value]


class FakeMsg:
    def __init__(self, raw):
        self._raw = list(raw)

    def bytes(self):
        return list(self._raw)


class FakePort:
    def __init__(self, name, callback):
        self.name, self.callback = name, callback
        self.closed = False

    def close(self):
        self.closed = True


class FakeMido:
    """Inputs only: there is no open_output to call."""

    def __init__(self, names=("APC MINI 0",)):
        self.names = list(names)
        self.opened = []

    def get_input_names(self):
        return list(self.names)

    def open_input(self, name, callback=None):
        if name not in self.names:
            raise OSError(f"cannot open {name}")
        if any(p.name == name and not p.closed for p in self.opened):
            raise OSError(f"{name} is already open")  # as WinMM
        port = FakePort(name, callback)
        self.opened.append(port)
        return port


@pytest.fixture
def fake_mido(monkeypatch):
    fake = FakeMido()
    monkeypatch.setattr(midi_clock, "mido", fake)
    monkeypatch.setattr(midi_clock, "_ports_cache", (-1.0e9, [], None))
    return fake


@pytest.fixture
def no_mido(monkeypatch):
    monkeypatch.setattr(midi_clock, "mido", None)


@pytest.fixture
def engine():
    eng = EffectsEngine(EffectsConfig(
        strobe_enabled=True, accessibility_mode="conservative", strobe_hz_cap=3.0))
    manager = FixtureGroupManager()
    mover = Fixture(id="mh1", name="MH 1", dmx_address=1, channels=dict(MOVER),
                    fixture_type="mover", x=-2.0)
    par = Fixture(id="par1", name="Par 1", dmx_address=101,
                  channels=dict(PAR_NO_DIMMER), fixture_type="par", x=2.0)
    manager.add_fixtures([mover, par])
    eng.set_fixture_manager(manager)
    frames = {}
    eng.set_dmx_callback(lambda universe, frame: frames.__setitem__(universe, list(frame)))
    eng.clock = Clock()
    eng.busking._clock = eng.clock
    eng.test_frames = frames
    for fixture in (mover, par):
        fixture.dimmer = 0.5
        fixture.red, fixture.green, fixture.blue = 0.0, 0.0, 1.0
    return eng


def wait_for(cond, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def frame(engine, at=None):
    if at is not None:
        engine.clock.now = at
    engine._emit_dmx()
    return engine.test_frames[0]


def mapper_for(engine, *mappings, **kw):
    return MidiBuskingMapper(lambda: engine, mappings=list(mappings), **kw)


def m(action, number, kind="note", channel=1, **params):
    return Mapping(channel, kind, number, action, params)


# ---------------------------------------------------------------------------
# Mappings and messages
# ---------------------------------------------------------------------------

def test_a_saved_mapping_parses_and_round_trips():
    raw = {"channel": 2, "type": "NOTE", "number": 56, "action": "Flash",
           "params": {"group": "left", "stray": 1}}
    mapping = parse_mapping(raw)
    assert mapping == Mapping(2, "note", 56, "flash", {"group": "left"})
    assert parse_mapping(mapping.to_dict()) == mapping
    # "all" is the whole rig, the same as no group.
    assert parse_mapping({**raw, "params": {"group": "all"}}).params == {}
    colour = parse_mapping({"channel": 1, "type": "note", "number": 0, "action": "colour",
                            "params": {"name": "Red"}})
    assert colour.params == {"name": "red"}


@pytest.mark.parametrize("raw, problem", [
    ({"channel": 0, "type": "note", "number": 1, "action": "flash"}, "channel"),
    ({"channel": 17, "type": "note", "number": 1, "action": "flash"}, "channel"),
    ({"channel": 1, "type": "note", "number": 128, "action": "flash"}, "number"),
    ({"channel": 1, "type": "note", "number": 1.5, "action": "flash"}, "number"),
    ({"channel": True, "type": "note", "number": 1, "action": "flash"}, "channel"),
    ({"channel": 1, "type": "pitch", "number": 1, "action": "flash"}, "type"),
    ({"channel": 1, "type": "note", "number": 1, "action": "smoke"}, "action"),
    ({"channel": 1, "type": "note", "number": 48, "action": "grandmaster"}, "fader"),
    ({"channel": 1, "type": "note", "number": 1, "action": "colour"}, "palette"),
    ({"channel": 1, "type": "note", "number": 1, "action": "colour",
      "params": {"name": "plaid"}}, "palette"),
    ("flash", "object"),
])
def test_a_bad_mapping_is_refused(raw, problem):
    with pytest.raises(ValueError, match=problem):
        parse_mapping(raw)


def test_messages_decode_with_note_on_velocity_zero_as_a_release():
    assert decode(note_on(60, 100, ch=3)).on and decode(note_on(60, ch=3)).channel == 3
    assert not decode(note_on(60, 0)).on, "APC mini and Launchpad release with velocity 0"
    assert not decode(note_off(60)).on
    assert decode(cc(7, 64)).on and not decode(cc(7, 63)).on
    for raw in ([CLOCK], [0xFA], [0xF2, 0, 0], [0xE0, 0, 64], [0xC0, 5], [], [60, 1, 2]):
        assert decode(raw) is None


# ---------------------------------------------------------------------------
# Learn
# ---------------------------------------------------------------------------

def test_learn_binds_the_next_press_without_acting_on_it(engine):
    saves = []
    mapper = mapper_for(engine, on_mappings_changed=lambda: saves.append(1))
    mapper.start_learn("flash", {"group": "left"}, T0)
    assert mapper.learn_status(T0)["learning"]

    # A clock tick, a release and a CC button's release do not bind.
    mapper.feed([CLOCK], T0)
    mapper.feed(note_off(53), T0)
    mapper.feed(cc(20, 0), T0)
    assert mapper.learn_status(T0)["learning"] and not mapper.mappings
    assert mapper.activity(T0)["messages"] == 2, "a clock tick is not activity"

    mapper.feed(note_on(53, 100, ch=1), T0 + 0.1)
    status = mapper.learn_status(T0 + 0.1)
    assert not status["learning"]
    assert status["learned"] == {"channel": 1, "type": "note", "number": 53,
                                 "action": "flash", "params": {"group": "left"}}
    assert not engine.busking.flash_held, "the learned press must not flash"
    mapper.feed(note_off(53), T0 + 0.2)
    assert not engine.busking.flash_held

    # Saved from the thread's tick, never from the MIDI callback.
    assert saves == []
    mapper.tick(T0 + 0.3)
    assert saves == [1]

    mapper.feed(note_on(53), T0 + 0.5)
    assert engine.busking.flash_held
    assert engine.busking.status()["flash"]["group"] == "left"


def test_grand_master_learn_waits_for_a_fader(engine):
    mapper = mapper_for(engine)
    mapper.start_learn("grandmaster", None, T0)
    mapper.feed(note_on(10), T0)
    assert mapper.learn_status(T0)["learning"], "a pad cannot be a fader"
    mapper.feed(cc(48, 0), T0 + 0.1)  # a fader at the bottom still binds
    assert mapper.mappings == [Mapping(1, "cc", 48, "grandmaster", {})]


def test_a_release_during_learn_still_lets_go_and_other_pads_still_work(engine):
    mapper = mapper_for(engine, m("flash", 56), m("strobe", 41, "cc"), m("freeze", 60))
    mapper.feed(note_on(56), T0)
    mapper.feed(cc(41, 127), T0)
    mapper.start_learn("blackout", None, T0 + 0.1)
    mapper.feed(note_off(56), T0 + 0.2)
    mapper.feed(cc(41, 0), T0 + 0.2)
    assert not engine.busking.flash_held, "a flash stuck on through a learn"
    assert not engine.busking.strobe_held, "a CC button's release was swallowed"
    assert not mapper.holding
    assert mapper.learn_status(T0 + 0.2)["learning"], "a release must not bind"

    # A pad cannot bind to the grand master, so it does its own job.
    mapper.start_learn("grandmaster", None, T0 + 0.3)
    mapper.feed(note_on(60), T0 + 0.3)
    assert engine.busking.frozen
    assert mapper.learn_status(T0 + 0.3)["learning"]


def test_learn_replaces_a_control_cancels_and_times_out(engine):
    mapper = mapper_for(engine, m("blackout", 64))
    mapper.start_learn("freeze", None, T0)
    mapper.feed(note_on(64), T0)
    assert mapper.mappings == [Mapping(1, "note", 64, "freeze", {})]

    mapper.start_learn("flash", None, T0)
    mapper.cancel_learn()
    mapper.feed(note_on(65), T0)
    assert len(mapper.mappings) == 1

    mapper.start_learn("flash", None, T0)
    assert not mapper.learn_status(T0 + MB.LEARN_TIMEOUT_S + 1)["learning"]

    with pytest.raises(ValueError):
        mapper.start_learn("smoke", None, T0)
    with pytest.raises(ValueError):
        mapper.start_learn("colour", {"name": "plaid"}, T0)


# ---------------------------------------------------------------------------
# Grand master
# ---------------------------------------------------------------------------

def _run_slew(mapper, start, seconds, step=0.01):
    """Tick the mapper like its thread; the levels the engine saw on each tick."""
    levels, now = [], start
    while now < start + seconds:
        mapper.tick(now)
        levels.append(mapper._engine().grand_master)
        now += step
    return levels


def test_a_fader_scales_to_the_grand_master_through_a_slew(engine, tmp_path):
    mapper = mapper_for(engine, m("grandmaster", 48, "cc"),
                        save_grand_master=lambda level: saved.append(level))
    saved = []
    assert engine.grand_master == 1.0

    mapper.feed(cc(48, 0), T0)  # slammed to the bottom
    assert engine.grand_master == 1.0, "no jump on the message itself"
    levels = _run_slew(mapper, T0, GM_FULL_TRAVEL_S + 0.1)
    steps = [a - b for a, b in zip([1.0] + levels, levels)]
    assert max(steps) <= 0.05, "the grand master must fade, not jump"
    assert levels[-1] == 0.0
    assert saved == [0.0], "saved once, when it settled"

    mapper.feed(cc(48, 64), T0 + 1)
    _run_slew(mapper, T0 + 1, GM_FULL_TRAVEL_S + 0.1)
    assert engine.grand_master == pytest.approx(64 / 127)
    assert engine.busking_status()["grand_master_percent"] == 50

    mapper.feed(cc(48, 127), T0 + 2)
    _run_slew(mapper, T0 + 2, GM_FULL_TRAVEL_S + 0.1)
    assert engine.grand_master == 1.0
    assert frame(engine)[DIM] == 127, "full again: the look at half"


def test_the_grand_master_save_lands_in_busking_json(engine, tmp_path):
    from app.services.effects.busking_settings import save_grand_master

    mapper = mapper_for(engine, m("grandmaster", 48, "cc"), save_grand_master=save_grand_master)
    mapper.feed(cc(48, 0), T0)
    _run_slew(mapper, T0, 1.0)
    assert json.loads((tmp_path / "busking.json").read_text())["grand_master"] == 0.0


# ---------------------------------------------------------------------------
# Held flash and strobe
# ---------------------------------------------------------------------------

def test_a_held_pad_flashes_its_group_until_note_off(engine):
    mapper = mapper_for(engine, m("flash", 56, group="left"))
    assert frame(engine)[DIM] == 127
    mapper.feed(note_on(56), T0)
    out = frame(engine)
    assert out[DIM] == 255 and out[PAR_B] == 127, "only the left group flashes"
    assert mapper.held() == {"flash": True, "strobe": False}

    mapper.feed(note_on(56, 0), T0 + 0.5)  # velocity 0: let go
    assert not engine.busking.flash_held
    assert frame(engine, T0 + 0.5)[DIM] == 127


def test_a_cc_button_holds_like_a_pad(engine):
    mapper = mapper_for(engine, m("flash", 41, "cc"))
    mapper.feed(cc(41, 127), T0)
    assert engine.busking.flash_held
    mapper.feed(cc(41, 0), T0 + 0.3)
    assert not engine.busking.flash_held


def test_midi_strobe_obeys_the_venue_strobe_switch(engine):
    engine.config.accessibility_mode = "no_strobe"
    mapper = mapper_for(engine, m("strobe", 57))
    mapper.feed(note_on(57), T0)
    assert engine.busking.strobe_held
    for k in range(100):
        assert frame(engine, T0 + k * 0.01)[DIM] == 127, "strobed with strobing off"


def test_another_note_off_does_not_release_a_flash(engine):
    mapper = mapper_for(engine, m("flash", 56), m("flash", 57, group="left"))
    mapper.feed(note_on(56), T0)
    mapper.feed(note_on(57), T0 + 0.1)  # the left pad takes the flash over
    mapper.feed(note_off(56), T0 + 0.2)
    assert engine.busking.flash_held
    mapper.feed(note_off(57), T0 + 0.3)
    assert not engine.busking.flash_held


# ---------------------------------------------------------------------------
# Dead-man
# ---------------------------------------------------------------------------

def _input(engine, mapper, port="APC MINI 0", shared=lambda: None):
    return MidiBuskingInput(mapper, port, shared=shared, retry_s=3.0, clock=engine.clock)


def test_the_thread_keeps_a_held_flash_alive_while_the_device_is_there(engine, fake_mido):
    mapper = mapper_for(engine, m("flash", 56))
    inp = _input(engine, mapper)
    inp.step(T0)
    assert inp.connected
    fake_mido.opened[-1].callback(FakeMsg(note_on(56)))
    t = T0
    while t < T0 + 3 * DEADMAN_S:
        t += KEEPALIVE_S
        engine.clock.now = t
        inp.step(t)
        assert frame(engine, t)[DIM] == 255, f"let go at {t - T0:.1f} s while held"
    inp.stop()
    assert not engine.busking.flash_held, "stopping lets go"


def test_a_device_unplugged_mid_hold_lets_go_within_the_dead_man(engine, fake_mido):
    mapper = mapper_for(engine, m("flash", 56), m("strobe", 57))
    inp = _input(engine, mapper)
    inp.step(T0)
    port = fake_mido.opened[-1]
    port.callback(FakeMsg(note_on(56)))
    port.callback(FakeMsg(note_on(57)))
    engine.clock.now = T0 + 0.5
    inp.step(T0 + 0.5)
    assert engine.busking.flash_held and engine.busking.strobe_held

    fake_mido.names = []  # pulled out mid-hold; no note off ever comes
    t = T0 + 0.5
    released_at = None
    while t < T0 + 0.5 + DEADMAN_S + 0.5:
        t += 0.05
        engine.clock.now = t
        inp.step(t)
        if released_at is None and frame(engine, t)[DIM] == 127:
            released_at = t
    assert released_at is not None and released_at - (T0 + 0.5) <= DEADMAN_S
    assert not engine.busking.flash_held and not engine.busking.strobe_held
    assert not mapper.holding


def test_a_dead_thread_lets_go_through_the_render_path_alone(engine, fake_mido):
    """The thread stops refreshing (hung, crashed, killed): the engine's own
    dead-man drops the flash with no MIDI code running at all."""
    mapper = mapper_for(engine, m("flash", 56))
    inp = _input(engine, mapper)
    inp.step(T0)
    fake_mido.opened[-1].callback(FakeMsg(note_on(56)))
    assert frame(engine, T0 + DEADMAN_S - 0.1)[DIM] == 255
    assert frame(engine, T0 + DEADMAN_S + 0.1)[DIM] == 127


def test_a_real_thread_that_ends_lets_go(engine, fake_mido):
    mapper = mapper_for(engine, m("flash", 56))
    inp = MidiBuskingInput(mapper, "APC MINI 0", retry_s=0.02)
    engine.busking._clock = time.monotonic
    assert inp.start()
    assert wait_for(lambda: inp.connected)
    assert inp.connected
    fake_mido.opened[-1].callback(FakeMsg(note_on(56)))
    assert engine.busking.flash_held
    inp.stop()
    assert not inp.running and not engine.busking.flash_held
    assert fake_mido.opened[-1].closed


# ---------------------------------------------------------------------------
# Debounce
# ---------------------------------------------------------------------------

def test_a_bouncing_pad_toggles_once(engine):
    mapper = mapper_for(engine, m("freeze", 60))
    mapper.feed(note_on(60), T0)
    mapper.feed(note_off(60), T0 + 0.004)
    mapper.feed(note_on(60), T0 + 0.008)
    mapper.tick(T0 + DEBOUNCE_S + 0.01)
    assert engine.busking.frozen
    # A repeated note on without a release is not a second press.
    mapper.feed(note_on(60), T0 + 0.1)
    assert engine.busking.frozen
    # A real second press, well apart, toggles back.
    mapper.feed(note_off(60), T0 + 0.2)
    mapper.feed(note_on(60), T0 + 0.4)
    assert not engine.busking.frozen


def test_a_quick_tap_never_leaves_a_flash_stuck_on(engine):
    mapper = mapper_for(engine, m("flash", 56))
    mapper.feed(note_on(56), T0)
    mapper.feed(note_off(56), T0 + 0.010)  # inside the bounce window
    assert engine.busking.flash_held, "the release is held back for the window"
    assert mapper.tick(T0 + 0.015) == MB.BUSY_WAIT_S, "the thread wakes soon for it"
    mapper.tick(T0 + DEBOUNCE_S + 0.001)
    assert not engine.busking.flash_held


def test_a_bounce_on_release_does_not_press_again(engine):
    mapper = mapper_for(engine, m("blackout", 64))
    mapper.feed(note_on(64), T0)
    mapper.tick(T0 + 0.1)
    assert engine.busking.blackout
    mapper.feed(note_off(64), T0 + 0.2)
    mapper.feed(note_on(64), T0 + 0.205)
    mapper.feed(note_off(64), T0 + 0.21)
    mapper.tick(T0 + 0.3)
    assert engine.busking.blackout, "a release bounce toggled blackout off"


# ---------------------------------------------------------------------------
# Toggles and presses
# ---------------------------------------------------------------------------

def test_blackout_toggles_and_latches_when_faded(engine):
    mapper = mapper_for(engine, m("blackout", 64))
    mapper.feed(note_on(64), T0)
    assert engine.busking.blackout and not engine.blackout_active
    engine.clock.now = T0 + 0.3
    mapper.tick(T0 + 0.3)  # lands the latch with no engine loop running
    assert engine.blackout_active
    mapper.feed(note_off(64), T0 + 0.4)
    mapper.feed(note_on(64), T0 + 0.6)
    assert not engine.busking.blackout and not engine.blackout_active


def test_colour_pad_picks_a_swatch_and_reset_clears(engine):
    mapper = mapper_for(engine, m("colour", 0, name="red", group="left"),
                        m("colour_clear", 1), m("reset_all", 2), m("flash", 3))
    mapper.feed(note_on(0), T0)
    status = engine.busking.status()["colour"]
    assert status["active"] and status["name"] == "red" and status["group"] == "left"
    mapper.feed(note_on(1), T0 + 0.1)
    assert not engine.busking.status()["colour"]["active"]

    mapper.feed(note_on(3), T0 + 0.2)
    mapper.feed(note_on(2), T0 + 0.3)
    assert not engine.busking.flash_held and not mapper.holding


def test_actions_run_through_the_dispatcher(engine):
    queued = []
    mapper = mapper_for(engine, m("freeze", 60), m("flash", 56), dispatch=queued.append)
    mapper.feed(note_on(60), T0)
    assert not engine.busking.frozen and len(queued) == 1, "freeze waits for the event loop"
    queued.pop()()
    assert engine.busking.frozen
    mapper.feed(note_on(56), T0)
    assert engine.busking.flash_held and not queued, "a flash is never queued behind the loop"


# ---------------------------------------------------------------------------
# Sharing the MIDI clock's port
# ---------------------------------------------------------------------------

def test_a_controller_on_the_clock_device_shares_its_port(engine, fake_mido):
    src = MidiClockSource()
    clock_in = MidiClockInput(src, "APC MINI 0", retry_s=0.02)
    try:
        clock_in.start()
        assert wait_for(lambda: clock_in.connected)

        mapper = mapper_for(engine, m("flash", 56))
        inp = _input(engine, mapper, port="APC MINI 3", shared=lambda: clock_in)
        inp.step(T0)
        assert inp.shared_with_clock and inp.connected
        assert len(fake_mido.opened) == 1, "one port, opened once"

        port = fake_mido.opened[0]
        for _ in range(48):
            port.callback(FakeMsg([CLOCK]))
        assert src.status(time.monotonic())["messages"] == 48
        port.callback(FakeMsg(note_on(56)))
        assert engine.busking.flash_held
        assert mapper.activity(T0)["messages"] == 1, "clock ticks are not busking activity"

        # The clock reader goes: busking opens the port itself.
        clock_in.stop()
        inp.step(T0 + 0.25)
        assert not inp.shared_with_clock and inp.connected
        assert fake_mido.opened[-1] is not port and not fake_mido.opened[-1].closed
        inp.stop()
    finally:
        clock_in.stop()


def test_a_broken_tap_never_stops_the_clock(fake_mido):
    src = MidiClockSource()
    clock_in = MidiClockInput(src, "APC MINI 0")

    def broken(msg, now):
        raise RuntimeError("busking bug")

    seen = []
    clock_in.add_tap(broken)
    clock_in.add_tap(lambda msg, now: seen.append(msg.bytes()))
    clock_in.add_tap(broken)  # once only
    for _ in range(3):
        clock_in._on_message(FakeMsg([CLOCK]))
    assert src.status(time.monotonic())["messages"] == 3
    assert seen == [[CLOCK]] * 3
    clock_in.remove_tap(broken)
    assert len(clock_in._taps) == 1


def test_a_controller_on_another_device_opens_its_own(engine, fake_mido):
    fake_mido.names = ["DJM-900NXS2 0", "APC MINI 1"]
    clock_in = MidiClockInput(MidiClockSource(), "DJM-900NXS2 0")
    clock_in._thread = type("T", (), {"is_alive": lambda self: True})()
    inp = _input(engine, mapper_for(engine), port="APC MINI 1", shared=lambda: clock_in)
    inp.step(T0)
    assert not inp.shared_with_clock and inp.opened_name == "APC MINI 1"


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

def test_mappings_port_and_switch_survive_a_restart(engine, tmp_path, no_mido):
    service = MidiBusking(lambda: engine, data_dir=tmp_path, clock=engine.clock)
    service.configure(port="APC MINI 0", enabled=True)
    service.mapper.start_learn("strobe", {"group": "right"}, T0)
    service.mapper.feed(note_on(57), T0)
    service.mapper.tick(T0)

    saved = json.loads((tmp_path / "midi_busking.json").read_text())
    assert saved["enabled"] is True and saved["port"] == "APC MINI 0"
    assert saved["mappings"] == [{"channel": 1, "type": "note", "number": 57,
                                  "action": "strobe", "params": {"group": "right"}}]

    reborn = MidiBusking(lambda: engine, data_dir=tmp_path, autostart=False)
    assert reborn.enabled and reborn.port == "APC MINI 0"
    assert reborn.mapper.mappings == [Mapping(1, "note", 57, "strobe", {"group": "right"})]


def test_a_damaged_settings_file_keeps_what_it_can(tmp_path):
    path = tmp_path / "midi_busking.json"
    path.write_text(json.dumps({"enabled": "yes", "port": 5, "mappings": [
        {"channel": 1, "type": "note", "number": 1, "action": "flash"},
        {"channel": 1, "type": "note", "number": 1, "action": "freeze"},  # same control
        {"channel": 99, "type": "note", "number": 2, "action": "flash"},
        "junk",
    ]}))
    loaded = MB.load_settings(tmp_path)
    assert loaded["enabled"] is False and loaded["port"] is None
    assert loaded["mappings"] == [Mapping(1, "note", 1, "flash", {})]
    path.write_text("{not json")
    assert MB.load_settings(tmp_path) == {"enabled": False, "port": None, "mappings": []}


# ---------------------------------------------------------------------------
# API, with mido missing
# ---------------------------------------------------------------------------

def _client(engine, tmp_path):
    app = FastAPI()
    app.include_router(busking_endpoints.router, prefix="/api/busking")
    app.state.effects_engine = engine
    app.state.midi_busking = MidiBusking(lambda: engine, data_dir=tmp_path, clock=engine.clock)
    return TestClient(app), app


def test_endpoints_answer_sensibly_without_mido(engine, tmp_path, no_mido):
    client, app = _client(engine, tmp_path)
    body = client.get("/api/busking/midi").json()
    assert body["available"] is False and body["error"] == midi_clock.MIDO_MISSING
    assert body["ports"] == [] and body["receive_only"] is True
    assert body["enabled"] is False and not body["listening"] and not body["connected"]
    assert [a["action"] for a in body["actions"]][:3] == ["grandmaster", "blackout", "freeze"]

    body = client.post("/api/busking/midi", json={"port": "APC MINI 0", "enabled": True}).json()
    assert body["enabled"] and body["port"] == "APC MINI 0"
    assert not body["listening"], "nothing to listen with"

    # Only what was sent changes.
    body = client.post("/api/busking/midi", json={"enabled": False}).json()
    assert body["port"] == "APC MINI 0" and not body["enabled"]

    body = client.post("/api/busking/midi/learn", json={"action": "flash", "params": {"group": "left"}}).json()
    assert body["learn"]["learning"] and body["learn"]["action"] == "flash"
    assert client.get("/api/busking/midi/learn").json()["params"] == {"group": "left"}
    body = client.post("/api/busking/midi/learn/cancel").json()
    assert not body["learn"]["learning"]

    assert client.post("/api/busking/midi/learn", json={"action": "smoke"}).status_code == 422
    assert client.post("/api/busking/midi/learn",
                       json={"action": "colour", "params": {"name": "plaid"}}).status_code == 422
    assert client.post("/api/busking/midi/learn",
                       json={"action": "flash", "params": {"group": "nowhere"}}).status_code == 404


def test_mappings_can_be_posted_listed_and_deleted(engine, tmp_path, no_mido):
    client, app = _client(engine, tmp_path)
    layout = [
        {"channel": 1, "type": "cc", "number": 56, "action": "grandmaster"},
        {"channel": 1, "type": "note", "number": 64, "action": "blackout"},
        {"channel": 1, "type": "note", "number": 0, "action": "colour", "params": {"name": "blue"}},
    ]
    body = client.post("/api/busking/midi", json={"mappings": layout}).json()
    assert len(body["mappings"]) == 3
    bad = layout + [{"channel": 1, "type": "note", "number": 9, "action": "grandmaster"}]
    assert client.post("/api/busking/midi", json={"mappings": bad}).status_code == 422
    assert len(client.get("/api/busking/midi").json()["mappings"]) == 3

    body = client.post("/api/busking/midi/mappings/delete",
                       json={"channel": 1, "type": "note", "number": 64}).json()
    # Listed by channel, then CCs before notes, then number.
    assert [x["action"] for x in body["mappings"]] == ["grandmaster", "colour"]
    assert client.post("/api/busking/midi/mappings/delete",
                       json={"channel": 1, "type": "note", "number": 64}).status_code == 404
    saved = json.loads((tmp_path / "midi_busking.json").read_text())
    assert len(saved["mappings"]) == 2


def test_deleting_a_held_pad_lets_go(engine, tmp_path, no_mido):
    client, app = _client(engine, tmp_path)
    service = app.state.midi_busking
    service.configure(mappings=[Mapping(1, "note", 56, "flash", {})])
    service.mapper.feed(note_on(56), T0)
    assert engine.busking.flash_held
    client.post("/api/busking/midi/mappings/delete", json={"channel": 1, "type": "note", "number": 56})
    assert not engine.busking.flash_held


def test_the_service_is_made_on_first_use_with_no_engine(tmp_path, no_mido):
    app = FastAPI()
    app.include_router(busking_endpoints.router, prefix="/api/busking")
    client = TestClient(app)
    body = client.get("/api/busking/midi").json()
    assert body["available"] is False and body["mappings"] == []
    assert client.post("/api/busking/midi/learn", json={"action": "blackout"}).json()["learn"]["learning"]


def test_activity_is_reported_for_the_dot(engine, tmp_path, no_mido):
    client, app = _client(engine, tmp_path)
    app.state.midi_busking.mapper.feed(cc(7, 10), T0)
    engine.clock.now = T0 + 0.2
    activity = client.get("/api/busking/midi").json()["activity"]
    assert activity["messages"] == 1 and activity["unmapped"] == 1
    assert activity["last_age_ms"] == 200
    assert activity["last"] == {"channel": 1, "type": "cc", "number": 7, "value": 10}
