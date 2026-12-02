"""D8 strobe and flash safety: off by default, a real strobe on the shutter
channel, a clamped rate, the dimmer fallback under the stage's flash limit,
and Stop All FX. docs/DIMMER_EFFECTS.md."""

import json
import random
import time

import numpy as np
import pytest

from app.services.dmx.channel_ranges import (
    ASSUMED_STROBE_HZ, conventional_ranges, resolve_channel_ranges,
)
from app.services.dmx.output_stage import OutputStage
from app.services.effects import strobe_safety
from app.services.effects.effects_engine import EffectsConfig, EffectsEngine
from app.services.effects.fixture_groups import (
    Fixture, FixtureGroupManager, strobe_drive_channel,
)
from app.services.effects.group_dimmer import BumpSettings
from app.services.effects.strobe_controller import StrobeMode
from app.services.effects.strobe_safety import StrobeSafety
from app.services.lighting.pro_effects import ProStrobeMode

FPS = 60.0
DT = 1.0 / FPS

# A mover's shutter as a profile states it: closed, open, a plain strobe with
# its rates, a random strobe, open again.
SHUTTER_RANGES = [
    {"name": "Closed", "min_value": 0, "max_value": 31},
    {"name": "Open", "min_value": 32, "max_value": 63},
    {"name": "Strobe 1Hz -> 20Hz", "min_value": 64, "max_value": 95},
    {"name": "Random strobe", "min_value": 96, "max_value": 127},
    {"name": "Open", "min_value": 128, "max_value": 255},
]
SHUTTER = resolve_channel_ranges("shutter", SHUTTER_RANGES)
OPEN = SHUTTER.open_byte()

# 0-based slots.
MOVER_DIMMER, MOVER_SHUTTER = 4, 5
BAT_DIMMER, BAT_STROBE = 20, 21
PAR_RED = 30
PLAIN_DIMMER, PLAIN_SHUTTER = 40, 41


def _rig() -> FixtureGroupManager:
    manager = FixtureGroupManager()
    mover = Fixture(id="mh", name="Mover", dmx_address=1, fixture_type="mover",
                    channels={"pan": 0, "tilt": 2, "dimmer": 4, "shutter": 5,
                              "red": 6, "green": 7, "blue": 8})
    mover.range_values = {"shutter": SHUTTER}
    manager.add_fixtures([
        mover,
        # A batten whose profile says nothing about its strobe channel.
        Fixture(id="bat", name="Batten", dmx_address=21, fixture_type="bar", pan_range=0.0, tilt_range=0.0,
                channels={"dimmer": 0, "strobe": 1, "red": 2, "green": 3, "blue": 4}),
        # No strobe channel at all: the dimmer fallback.
        Fixture(id="par", name="Par", dmx_address=31, fixture_type="par", pan_range=0.0, tilt_range=0.0,
                channels={"red": 0, "green": 1, "blue": 2}),
        # A shutter with no ranges: nothing says which bytes strobe.
        Fixture(id="plain", name="Plain", dmx_address=41, fixture_type="wash", pan_range=0.0, tilt_range=0.0,
                channels={"dimmer": 0, "shutter": 1}),
    ])
    return manager


def _engine(arm=False, auto=False, **config):
    """An engine on the rig with a real output stage. Returns (engine, stage, sent)."""
    settings = dict(fps=FPS, auto_mode=auto, strobe_enabled=True,
                    accessibility_mode="performance", strobe_hz_cap=18.0)
    settings.update(config)
    engine = EffectsEngine(EffectsConfig(**settings))
    # The section templates stop the manual strobe on every frame (they did
    # before D8). Off here, so a strobe asked for by hand actually runs.
    engine._section_templates_enabled = False
    engine.set_fixture_manager(_rig())
    stage = OutputStage()
    sent = {}
    engine.set_dmx_callback(lambda universe, frame: sent.__setitem__(universe, list(frame)))
    engine.attach_output_stage(stage)
    if arm:
        engine.set_strobe_safety(enabled=True)
    return engine, stage, sent


def _run(engine, stage, sent, seconds, each_frame=None, start=0):
    """Step the engine and stage the frame it wrote. Returns the staged frames."""
    out = []
    for i in range(start, start + int(seconds * FPS)):
        engine.update_audio(energy=0.8, bass=0.6, mid=0.5, high=0.4, bpm=120.0)
        if each_frame is not None:
            each_frame(i)
        engine.update(DT)
        out.append(np.frombuffer(stage.process({0: sent[0]}, now=i * DT)[0], dtype=np.uint8).copy())
    return np.asarray(out)


def _ask_for_every_strobe(engine):
    """Every strobe request the engine has: the manual strobe, a burst, the pro strobe."""
    engine.set_strobe(StrobeMode.CONTINUOUS, frequency=4.0)
    engine.trigger_strobe_burst(duration=4.0, frequency=15.0)
    engine.pro_effects.strobe.set_mode(ProStrobeMode.CONTINUOUS, frequency=8.0, intensity=1.0)


def _flashes_in_worst_second(levels, fps=FPS):
    """Most rises of a quarter of full scale inside 75 ms, in any one second."""
    levels = np.asarray(levels, dtype=float) / 255.0
    back = max(1, int(round(0.075 * fps)))
    onsets = []
    rising = False
    for n in range(len(levels)):
        jumped = levels[n] - levels[max(0, n - back):n + 1].min() >= 0.25
        if jumped and not rising:
            onsets.append(n)
        rising = jumped
    return max((sum(1 for m in onsets[i:] if m < n + fps) for i, n in enumerate(onsets)), default=0)


# --- the profile: a rate in Hz to a byte ------------------------------------


def test_a_profile_that_states_its_rates_maps_hz_onto_its_strobe_range():
    assert SHUTTER.strobe == (64, 95) and SHUTTER.strobe_hz == (1.0, 20.0)
    assert SHUTTER.strobe_byte_for_hz(1.0) == 64
    assert SHUTTER.strobe_byte_for_hz(20.0) == 95
    assert SHUTTER.strobe_byte_for_hz(99.0) == 95, "a rate above the fastest is the fastest byte"
    assert SHUTTER.strobe_byte_for_hz(0.5) is None, "below the slowest it cannot run it"
    assert SHUTTER.strobe_byte_for_hz(0.0) is None and SHUTTER.strobe_byte_for_hz(float("nan")) is None
    # Rounded toward the slow end: the byte's own rate is never above the one asked.
    for hz in (2.0, 3.3, 7.0, 10.0, 15.5):
        byte = SHUTTER.strobe_byte_for_hz(hz)
        assert 64 <= byte <= 95 and SHUTTER.strobe_hz_of_byte(byte) <= hz + 1e-9


def test_a_profile_with_no_hz_info_is_mapped_linearly_across_an_assumed_span():
    ranges = resolve_channel_ranges("strobe", [
        {"name": "No function", "min_value": 0, "max_value": 9},
        {"name": "Strobe slow -> fast", "min_value": 10, "max_value": 255},
    ])
    assert ranges.strobe_hz is None and ranges.strobe_hz_assumed
    slow_hz, fast_hz = ASSUMED_STROBE_HZ
    assert ranges.strobe_hz_span() == (slow_hz, fast_hz)
    assert ranges.strobe_byte_for_hz(slow_hz) == 10 and ranges.strobe_byte_for_hz(fast_hz) == 255
    middle = (slow_hz + fast_hz) / 2.0
    assert ranges.strobe_byte_for_hz(middle) == 10 + int((255 - 10) / 2)


def test_a_reversed_range_and_a_hz_pair_are_read():
    reverse = resolve_channel_ranges("shutter", [
        {"name": "Open", "min_value": 0, "max_value": 9},
        {"name": "Strobe fast -> slow", "min_value": 10, "max_value": 110},
    ])
    assert reverse.strobe == (110, 10)
    assert reverse.strobe_byte_for_hz(ASSUMED_STROBE_HZ[0]) == 110
    assert reverse.strobe_byte_for_hz(ASSUMED_STROBE_HZ[1]) == 10
    byte = reverse.strobe_byte_for_hz(8.0)
    assert reverse.strobe_hz_of_byte(byte) <= 8.0 + 1e-9

    pair = resolve_channel_ranges("strobe", [{"name": "Strobe 2-12Hz", "min_value": 16, "max_value": 255}])
    assert pair.strobe_hz == (2.0, 12.0)


def test_the_guard_table_opens_every_flashing_byte_or_holds_it_to_the_rate():
    off = SHUTTER.guard_table(None)
    assert all(off[b] == OPEN for b in range(64, 128)), "strobe and random strobe both open"
    assert all(off[b] == b for b in list(range(0, 64)) + list(range(128, 256)))

    capped = SHUTTER.guard_table(10.0)
    cap_byte = SHUTTER.strobe_byte_for_hz(10.0)
    assert all(capped[b] == b for b in range(64, cap_byte + 1))
    assert all(capped[b] == cap_byte for b in range(cap_byte + 1, 96))
    assert all(capped[b] == OPEN for b in range(96, 128)), "a random strobe has no rate to hold"

    # A cap below the range's slowest: it cannot strobe that slowly, so it does not strobe.
    assert all(SHUTTER.guard_table(0.5)[b] == OPEN for b in range(64, 96))


def test_channels_with_no_ranges_are_read_by_convention():
    strobe = conventional_ranges("strobe")
    assert strobe.open_byte() == 0 and strobe.strobe == (1, 255)
    assert all(strobe.guard_table(None)[b] == 0 for b in range(256))
    shutter = conventional_ranges("shutter")
    assert shutter.strobe is None and shutter.strobe_byte_for_hz(5.0) is None
    off = shutter.guard_table(None)
    assert off[0] == 0 and off[255] == 255 and all(off[b] == 255 for b in range(1, 255))
    assert shutter.guard_table(10.0) == bytes(range(256)), "unknown bytes cannot be rated: left alone when on"

    rig = _rig().fixtures
    assert strobe_drive_channel(rig["mh"], 5.0) == "shutter"
    assert strobe_drive_channel(rig["bat"], 5.0) == "strobe"
    assert strobe_drive_channel(rig["par"], 5.0) is None
    assert strobe_drive_channel(rig["plain"], 5.0) is None
    assert strobe_drive_channel(rig["mh"], 0.5) is None, "slower than its shutter can go"


# --- the settings -----------------------------------------------------------


def test_strobe_is_off_by_default_with_a_conservative_cap():
    safety = StrobeSafety()
    assert safety.enabled is False and safety.cap_hz == 10.0
    engine, _, _ = _engine()
    status = engine.strobe_safety_status()
    assert status["enabled"] is False and status["armed"] is False and status["state"] == "off"
    assert status["cap_hz"] == 10.0 and status["blocked_by"] == "strobe is switched off"
    assert engine.strobe_armed() is False and engine.flash_policy()[0] is False


def test_the_rate_is_the_lowest_of_the_cap_the_hard_max_half_the_tick_and_the_venue():
    safety = StrobeSafety(cap_hz=20.0, tick_hz=44.0)
    assert safety.effective_max_hz() == 20.0
    safety.set_tick_hz(30.0)
    assert safety.effective_max_hz() == 15.0 and safety.clamp(18.0) == 15.0
    safety.set_cap_hz(10.0)
    assert safety.clamp(18.0) == 10.0 and safety.clamp(4.0) == 4.0
    assert safety.clamp(18.0, venue_cap_hz=3.0) == 3.0
    assert safety.effective_max_hz(venue_cap_hz=0.0) == 0.0 and safety.clamp(5.0, venue_cap_hz=0.0) == 0.0
    for bad in (0.0, -3.0, float("nan"), float("inf"), "fast", None):
        assert safety.clamp(bad) == 0.0
    for tick in (30.0, 36.0, 40.0, 44.0):
        safety.set_tick_hz(tick)
        for asked in (1.0, 9.0, 14.0, 19.0, 25.0, 500.0):
            assert safety.clamp(asked) <= tick / 2.0
            assert safety.clamp(asked) <= safety.cap_hz


@pytest.mark.parametrize("bad", [0.0, 0.4, 20.5, 50.0, -1.0, float("nan"), float("inf"), "fast", None])
def test_a_cap_outside_the_hard_range_is_refused_not_clipped(bad):
    safety = StrobeSafety()
    with pytest.raises(ValueError):
        safety.set_cap_hz(bad)
    assert safety.cap_hz == 10.0


def test_the_settings_are_remembered_and_anything_unreadable_is_off(tmp_path):
    safety = StrobeSafety()
    safety.load(tmp_path)                      # nothing there yet: the safe default
    assert safety.enabled is False and safety.cap_hz == 10.0
    safety.set_enabled(True)
    safety.set_cap_hz(6.0)
    assert json.loads((tmp_path / strobe_safety.FILENAME).read_text()) == {"enabled": True, "cap_hz": 6.0}

    again = StrobeSafety()
    again.load(tmp_path)
    assert again.enabled is True and again.cap_hz == 6.0

    for junk in ("not json", '{"enabled": "yes", "cap_hz": 500}', '{"enabled": 1}', "[]"):
        (tmp_path / strobe_safety.FILENAME).write_text(junk)
        fresh = StrobeSafety()
        fresh.load(tmp_path)
        assert fresh.enabled is False and fresh.cap_hz == 10.0, junk

    # An engine nobody pointed at a directory writes nowhere.
    assert StrobeSafety().persist_dir is None


# --- disabled: no path strobes ----------------------------------------------


def test_while_disabled_no_request_changes_a_single_byte_on_the_wire():
    """Two seconds, the same show twice: once left alone, once with every strobe asked for."""
    runs = []
    for ask in (False, True):
        random.seed(8)          # the movement layer draws from it; both runs get the same draws
        engine, stage, sent = _engine(arm=False)
        if ask:
            _ask_for_every_strobe(engine)
        frames = _run(engine, stage, sent, 2.0,
                      each_frame=(lambda i: _ask_for_every_strobe(engine) if i % 30 == 0 else None)
                      if ask else None)
        assert engine.strobe_safety_status()["state"] == "off"
        runs.append(frames)
    quiet, asked = runs
    assert len(quiet) == 120
    assert np.array_equal(quiet, asked), "a strobe request reached the wire with strobes off"
    # The shutter sits at its open value and the strobe channel rests.
    assert set(np.unique(asked[:, MOVER_SHUTTER])) == {OPEN}
    assert not asked[:, BAT_STROBE].any()
    assert _flashes_in_worst_second(asked[:, PAR_RED]) == 0
    assert _flashes_in_worst_second(asked[:, MOVER_DIMMER]) == 0


def test_while_disabled_the_autopilot_drop_and_the_automatic_layer_never_strobe():
    engine, stage, sent = _engine(arm=False, auto=True)
    assert engine.config.auto_dimmer_effects, "D5 is on, as it is by default"
    whites = []

    def drop(i):
        if i == 10:
            engine.trigger_drop_strobe()
        if i >= 10:
            engine._rebuild_drop_until = engine.time + 1.0   # the strobe window, held open
        engine.update_audio(energy=0.9, bass=0.9, mid=0.7, high=0.8, spectral_flux=0.5,
                            is_beat=i % 30 == 0, beat_number=i // 30, bpm=120.0)

    def note_whites():
        par = engine.fixtures.fixtures["par"]
        whites.append(par.red == par.green == par.blue == 1.0 and par.dimmer > 0.9)

    frames = []
    for i in range(int(2.0 * FPS)):
        drop(i)
        engine.update(DT)
        note_whites()
        frames.append(np.frombuffer(stage.process({0: sent[0]}, now=i * DT)[0], dtype=np.uint8).copy())
    frames = np.asarray(frames)

    assert engine._rebuild_section == "drop"
    assert set(np.unique(frames[:, MOVER_SHUTTER])) == {OPEN}
    assert not frames[:, BAT_STROBE].any()
    assert not any(whites), "the drop flicked a dimmer to white with strobes off"
    assert all(f.strobe_hz == 0.0 for f in engine.fixtures.fixtures.values())
    assert stage.flash_limit_hz <= 3.0, "strobes off never leaves more than the general limit"


def test_while_disabled_a_raw_write_to_a_shutter_is_sent_as_open():
    engine, stage, sent = _engine(arm=False)
    engine.update(DT)
    raw = list(sent[0])
    for byte in (64, 80, 95, 100, 127):            # plain strobe and random strobe
        raw[MOVER_SHUTTER] = byte
        raw[BAT_STROBE] = 200
        raw[PLAIN_SHUTTER] = 128
        out = stage.process({0: raw}, now=1.0)[0]
        assert out[MOVER_SHUTTER] == OPEN and out[BAT_STROBE] == 0 and out[PLAIN_SHUTTER] == 255
    raw[MOVER_SHUTTER] = 10                         # closed is not a strobe: as written
    assert stage.process({0: raw}, now=2.0)[0][MOVER_SHUTTER] == 10
    assert stage.status()["shutter_strobe_max_hz"] is None
    assert stage.status()["shutter_guarded_slots"] == 3


def test_a_fixture_state_someone_set_by_hand_is_not_a_way_round():
    engine, stage, sent = _engine(arm=False)
    for fixture in engine.fixtures.fixtures.values():
        fixture.strobe_hz = 12.0
        fixture.strobe = 1.0
    engine._emit_dmx()
    out = stage.process({0: sent[0]}, now=0.0)[0]
    assert out[MOVER_SHUTTER] == OPEN and out[BAT_STROBE] == 0
    assert all(f.strobe_hz == 0.0 and f.strobe == 0.0 for f in engine.fixtures.fixtures.values())

    # Armed, a rate nobody asked `_drive_strobe` for is still not a strobe.
    engine.set_strobe_safety(enabled=True)
    engine.fixtures.fixtures["mh"].strobe_hz = 12.0
    engine._emit_dmx()
    assert stage.process({0: sent[0]}, now=1.0)[0][MOVER_SHUTTER] == OPEN


@pytest.mark.parametrize("block, why", [
    (dict(accessibility_mode="no_strobe"), "profile is no_strobe"),
    (dict(strobe_enabled=False), "strobe layer"),
    (dict(camera_mode=True), "camera mode"),
    (dict(venue_mode="theatre"), "venue mode is theatre"),
])
def test_switching_it_on_never_overrides_the_venue(block, why):
    engine, stage, sent = _engine(arm=True, **block)
    status = engine.strobe_safety_status()
    assert status["enabled"] is True and status["armed"] is False and status["state"] == "off"
    assert why in status["blocked_by"]
    _ask_for_every_strobe(engine)
    frames = _run(engine, stage, sent, 1.0)
    assert set(np.unique(frames[:, MOVER_SHUTTER])) == {OPEN} and not frames[:, BAT_STROBE].any()


def test_under_the_accent_governor_the_status_stays_armed_between_accents():
    """The governor holds the strobe layer off between accents, frame by frame.
    That is not the operator switching it off, and the status must not say so."""
    from app.services.lighting.pro_effects import attach_accent_governor

    engine, stage, sent = _engine(arm=True, auto=True)
    governor = attach_accent_governor(engine)
    states, armed_frames = set(), []
    for i in range(int(10.0 * FPS)):
        engine.update_audio(energy=0.9, bass=0.95 if (i // 30) % 2 == 0 else 0.12, mid=0.6, high=0.7,
                            spectral_flux=0.3, is_beat=i % 30 == 0, beat_number=i // 30, bpm=120.0)
        engine.update(DT)
        status = engine.strobe_safety_status()
        states.add(status["state"])
        assert status["armed"] is True and status["blocked_by"] is None
        armed_frames.append(engine.strobe_armed())
    assert "off" not in states
    assert not all(armed_frames), "the governor never held the layer off; this test proves nothing"
    assert engine.strobe_ready()

    # The operator switching the layer off through the governor is standing, and is reported.
    engine.set_strobe_layer_enabled(False)
    assert governor._master_enable is False
    status = engine.strobe_safety_status()
    assert status["armed"] is False and "strobe layer" in status["blocked_by"]
    # And D8's own switch off is off, governor or not.
    engine.set_strobe_layer_enabled(True)
    engine.set_strobe_safety(enabled=False)
    for i in range(int(4.0 * FPS)):
        engine.update_audio(energy=0.9, bass=0.95, mid=0.6, high=0.7, spectral_flux=0.3,
                            is_beat=i % 30 == 0, beat_number=i // 30, bpm=120.0)
        engine.update(DT)
        assert not engine.strobe_armed() and not engine.strobe_ready()
        assert all(f.strobe_hz == 0.0 for f in engine.fixtures.fixtures.values())


def test_the_transmitter_stopping_mid_strobe_leaves_the_shutters_open_on_the_wire():
    """Nodes hold the last frame they got. A shutter byte left in its strobe
    range would go on flashing with no server left to stop it."""
    from app.services.dmx.dmx_controller import DMXController
    from tests.integration.test_output_stage_wire import Recorder

    controller = DMXController()
    controller.config.ip_address = "127.0.0.1"
    controller.config.broadcast = False
    controller.socket = Recorder()
    controller.is_connected = True
    controller.blackout_on_stop = False

    engine = EffectsEngine(EffectsConfig(fps=FPS, auto_mode=False, strobe_enabled=True,
                                         accessibility_mode="performance", strobe_hz_cap=18.0))
    engine._section_templates_enabled = False
    engine.set_fixture_manager(_rig())
    engine.set_dmx_callback(controller.write_universe)
    engine.attach_output_stage(controller.output_stage)
    engine.set_strobe_safety(enabled=True)
    engine.set_strobe(StrobeMode.CONTINUOUS, frequency=4.0)
    for i in range(30):
        engine.update_audio(energy=0.8, bass=0.6, bpm=120.0)
        engine.update(DT)
        controller._transmit_frame(i * DT)
    strobing = controller.socket.frames()[-1]
    assert strobing[MOVER_SHUTTER] == SHUTTER.strobe_byte_for_hz(4.0) and strobing[BAT_STROBE] > 0

    sent_before = len(controller.socket.frames())
    controller._send_final_shutters_open(controller.socket)
    last = controller.socket.frames()[-1]
    assert len(controller.socket.frames()) > sent_before
    assert last[MOVER_SHUTTER] == OPEN and last[BAT_STROBE] == 0
    assert last[MOVER_DIMMER] == strobing[MOVER_DIMMER] > 0, "the look is held, not blacked out"

    # A frame with nothing strobing in it is left exactly as it was: nothing more is sent.
    engine.strobe.stop()
    engine.update_audio(energy=0.8, bass=0.6, bpm=120.0)
    engine.update(DT)
    count = len(controller.socket.frames())
    controller._send_final_shutters_open(controller.socket)
    assert len(controller.socket.frames()) == count


# --- enabled: a real strobe on the shutter channel ---------------------------


def test_enabled_a_strobe_runs_on_the_shutter_inside_the_profiles_strobe_range():
    engine, stage, sent = _engine(arm=True)
    assert engine.strobe_armed()
    engine.set_strobe(StrobeMode.CONTINUOUS, frequency=4.0)
    frames = _run(engine, stage, sent, 2.0)

    expected = SHUTTER.strobe_byte_for_hz(4.0)
    assert 64 <= expected <= 95
    assert set(np.unique(frames[5:, MOVER_SHUTTER])) == {expected}
    # The batten's strobe channel, by convention, at the same rate.
    assert set(np.unique(frames[5:, BAT_STROBE])) == {conventional_ranges("strobe").strobe_byte_for_hz(4.0)}
    # Its dimmer is held, not flicked: the shutter is what strobes.
    assert _flashes_in_worst_second(frames[30:, MOVER_DIMMER]) == 0
    assert frames[30:, MOVER_DIMMER].min() > 0
    assert engine.fixtures.fixtures["mh"].strobe_hz == 4.0

    status = engine.strobe_safety_status()
    assert status["state"] == "strobing" and status["active_hz"] == 4.0
    # The mover and the batten on their own channels; the par (no strobe channel)
    # and the wash (a shutter nothing can read) on their dimmers.
    assert status["shutter_fixtures"] == 2 and status["dimmer_fixtures"] == 2


def test_strobe_off_is_the_open_value_on_the_very_next_frame():
    engine, stage, sent = _engine(arm=True)
    engine.set_strobe(StrobeMode.CONTINUOUS, frequency=4.0)
    frames = _run(engine, stage, sent, 0.5)
    assert frames[-1][MOVER_SHUTTER] != OPEN

    engine.strobe.stop()
    after = _run(engine, stage, sent, 0.5, start=30)
    assert set(np.unique(after[:, MOVER_SHUTTER])) == {OPEN} and not after[:, BAT_STROBE].any()

    # Switching strobes off mid-strobe does the same without waiting for a frame from the show.
    engine.set_strobe(StrobeMode.CONTINUOUS, frequency=4.0)
    assert _run(engine, stage, sent, 0.2, start=60)[-1][MOVER_SHUTTER] != OPEN
    engine.set_strobe_safety(enabled=False)
    assert stage.process({0: sent[0]}, now=10.0)[0][MOVER_SHUTTER] == OPEN


def test_stopping_the_engine_mid_strobe_does_not_leave_a_shutter_strobing():
    engine, stage, sent = _engine(arm=True)
    engine.set_strobe(StrobeMode.CONTINUOUS, frequency=4.0)
    assert _run(engine, stage, sent, 0.5)[-1][MOVER_SHUTTER] != OPEN
    engine.stop()
    held = stage.process({0: sent[0]}, now=5.0)[0]
    assert held[MOVER_SHUTTER] == OPEN and held[BAT_STROBE] == 0


def test_a_blackout_opens_the_shutters_too():
    engine, stage, sent = _engine(arm=True)
    engine.set_strobe(StrobeMode.CONTINUOUS, frequency=4.0)
    _run(engine, stage, sent, 0.5)
    engine.blackout()
    dark = stage.process({0: sent[0]}, now=5.0)[0]
    assert dark[MOVER_SHUTTER] == OPEN and dark[MOVER_DIMMER] == 0 and dark[BAT_STROBE] == 0


# --- the clamp ---------------------------------------------------------------


@pytest.mark.parametrize("cap, tick, expected", [
    (10.0, 40.0, 10.0),    # the cap
    (2.0, 40.0, 2.0),      # a lower cap
    (20.0, 30.0, 15.0),    # half a 30 Hz tick
    (20.0, 44.0, 15.0),    # the burst's own 15 Hz, under everything
])
def test_a_rate_above_the_cap_is_clamped_and_never_above_half_the_tick(cap, tick, expected):
    engine, stage, sent = _engine(arm=True, strobe_hz_cap=24.0)
    engine.strobe_safety.set_tick_hz(tick)
    engine.set_strobe_safety(cap_hz=cap)
    rates = set()

    def burst(i):
        if i == 0:
            engine.trigger_strobe_burst(duration=4.0, frequency=15.0)

    for i in range(int(1.0 * FPS)):
        burst(i)
        engine.update_audio(energy=0.8, bass=0.6, bpm=120.0)
        engine.update(DT)
        out = stage.process({0: sent[0]}, now=i * DT)[0]
        rates.add(engine.fixtures.fixtures["mh"].strobe_hz)
        byte = out[MOVER_SHUTTER]
        if 64 <= byte <= 95:
            assert SHUTTER.strobe_hz_of_byte(byte) <= expected + 1e-9
    assert max(rates) == expected
    assert max(rates) <= tick / 2.0 and max(rates) <= cap
    assert engine.strobe_safety_status()["effective_max_hz"] == min(cap, 20.0, tick / 2.0, 24.0)


def test_the_venues_flash_cap_bounds_a_shutter_strobe_too():
    engine, stage, sent = _engine(arm=True, accessibility_mode="conservative", strobe_hz_cap=3.0)
    status = engine.strobe_safety_status()
    assert status["effective_max_hz"] == 3.0 and status["limits"]["venue_cap_hz"] == 3.0
    engine.set_strobe(StrobeMode.CONTINUOUS, frequency=4.0)
    _run(engine, stage, sent, 0.5)
    assert engine.fixtures.fixtures["mh"].strobe_hz == 3.0
    assert stage.flash_limit_hz == 3.0, "the flash limit is the venue's, not the D8 cap"


def test_the_d8_cap_never_raises_the_stages_flash_limit():
    engine, stage, sent = _engine(arm=True, accessibility_mode="conservative", strobe_hz_cap=3.0)
    engine.set_strobe_safety(cap_hz=20.0)
    engine._emit_dmx()
    assert stage.flash_limit_hz == 3.0
    assert stage.shutter_strobe_max_hz == 3.0


def test_the_stage_holds_a_raw_shutter_byte_to_the_rate_cap():
    engine, stage, sent = _engine(arm=True)             # cap 10 Hz
    engine.update(DT)
    raw = list(sent[0])
    cap_byte = SHUTTER.strobe_byte_for_hz(10.0)
    raw[MOVER_SHUTTER] = 95                             # 20 Hz as the profile reads it
    raw[BAT_STROBE] = 255
    out = stage.process({0: raw}, now=1.0)[0]
    assert out[MOVER_SHUTTER] == cap_byte
    assert out[BAT_STROBE] == conventional_ranges("strobe").strobe_byte_for_hz(10.0)
    raw[MOVER_SHUTTER] = 66                             # slower than the cap: as written
    assert stage.process({0: raw}, now=2.0)[0][MOVER_SHUTTER] == 66
    raw[MOVER_SHUTTER] = 110                            # a random strobe has no rate
    assert stage.process({0: raw}, now=3.0)[0][MOVER_SHUTTER] == OPEN


# --- the dimmer fallback ------------------------------------------------------


def test_a_fixture_with_no_strobe_channel_strobes_on_its_dimmer_under_the_flash_limit():
    """The autopilot's drop strobe: shutters where there are any, the dimmer where not."""
    # The renderer's own drop rate. Since D12 the drop's own look lands with the
    # drop (it used to wait for the next 2-bar change without a clock lock), and
    # a drop look's musical strobe mode may slow the window to one flash a beat,
    # which is not what this measures.
    engine, stage, sent = _engine(arm=True, auto=True, strobe_hz_cap=24.0, look_strobe_modes=False)
    engine.set_strobe_safety(cap_hz=20.0)
    engine.strobe_safety.set_tick_hz(40.0)

    asked, staged, shutters, rates = [], [], [], set()
    for i in range(int(4.0 * FPS)):
        if i == 10:
            engine.trigger_drop_strobe()
        if i >= 10:
            engine._rebuild_drop_until = engine.time + 1.0      # the strobe window, held open
        engine.update_audio(energy=0.9, bass=0.9, mid=0.7, high=0.4, spectral_flux=0.02,
                            is_beat=i % 30 == 0, beat_number=i // 30, bpm=120.0)
        engine.update(DT)
        out = stage.process({0: sent[0]}, now=i * DT)[0]
        asked.append(sent[0][PAR_RED])
        staged.append(out[PAR_RED])
        shutters.append(out[MOVER_SHUTTER])
        rates.add(engine.fixtures.fixtures["mh"].strobe_hz)

    limit = stage.flash_limit_hz
    assert limit == 24.0, "the stage's limit is the venue's, as it was"
    # The renderer wanted 18 to 22 a second. D8 holds it to its 20.
    top = max(rates)
    assert 0.0 < top <= 20.0 and top <= engine.strobe_max_hz()
    # (The look's own strobe mode may slow a window to a musical rate: a lower byte.)
    strobing = set(shutters) - {OPEN}
    assert SHUTTER.strobe_byte_for_hz(top) in strobing, "the mover strobes on its shutter"
    assert all(64 <= byte <= SHUTTER.strobe_byte_for_hz(top) for byte in strobing)
    assert _flashes_in_worst_second(asked) >= 8, "the par was never strobed on its dimmer"
    assert engine.fixtures.fixtures["par"].strobe_hz == 0.0
    assert _flashes_in_worst_second(staged) <= limit
    status = engine.strobe_safety_status()
    assert status["state"] == "strobing" and status["dimmer_fixtures"] >= 1 and status["shutter_fixtures"] == 2


def test_the_dimmer_fallback_meets_the_same_flash_limit_as_before():
    """Under the conservative profile the stage's limit is 3 a second, armed or not."""
    engine, stage, sent = _engine(arm=True, accessibility_mode="conservative", strobe_hz_cap=3.0)
    engine.set_strobe(StrobeMode.RANDOM, frequency=10.0)       # no single rate: a dimmer strobe
    staged = []
    for i in range(int(6.0 * FPS)):
        engine.update_audio(energy=0.9, bass=0.6, bpm=120.0)
        engine.update(DT)
        staged.append(stage.process({0: sent[0]}, now=i * DT)[0][PAR_RED])
    assert stage.flash_limit_hz == 3.0
    assert max(staged) > 0
    assert _flashes_in_worst_second(staged) <= 3
    assert engine.fixtures.fixtures["mh"].strobe_hz == 0.0


# --- Stop All FX --------------------------------------------------------------


def test_stop_all_fx_stops_every_effect_opens_the_shutters_and_keeps_the_look():
    engine, stage, sent = _engine(arm=True)
    engine.group_dimmers.start("pars", ["par", "bat"], BumpSettings(effect="chase", speed_beats=1.0))
    engine.group_dimmers.start("heads", ["mh"], BumpSettings(decay_ms=150))
    engine.set_strobe(StrobeMode.CONTINUOUS, frequency=4.0)
    engine.pro_effects.strobe.set_mode(ProStrobeMode.CONTINUOUS, frequency=8.0, intensity=1.0)
    engine._force_section("drop", 30.0)
    assert engine.config.auto_dimmer_effects is True
    frames = _run(engine, stage, sent, 1.0)
    assert frames[-1][MOVER_SHUTTER] != OPEN and engine.group_dimmers.active
    staged_before = stage.frames

    callbacks = []
    engine.set_dmx_callback(lambda universe, frame: (callbacks.append(universe),
                                                     sent.__setitem__(universe, list(frame))))
    result = engine.stop_all_fx()

    assert sorted(result["stopped_groups"]) == ["heads", "pars"]
    assert result["auto_dimmer_was_on"] is True and result["auto_dimmer_enabled"] is False
    assert result["strobe_was_enabled"] is True and result["blackout"] is False
    assert result["strobe_safety"]["enabled"] is False and result["strobe_safety"]["state"] == "off"
    # One frame at once, and it is on its way through the stage like any other.
    assert callbacks == [0]
    now_out = stage.process({0: sent[0]}, now=2.0)[0]
    assert now_out[MOVER_SHUTTER] == OPEN and now_out[BAT_STROBE] == 0

    assert not engine.group_dimmers.active and engine.group_dimmers.running_groups() == []
    assert engine.config.auto_dimmer_effects is False and not engine.auto_dimmer.engaged
    assert not engine.strobe.is_active() and not engine.pro_effects.strobe.is_active()
    assert engine._operator_section is None
    assert not engine.blackout_active and engine.grand_master == 1.0

    # The base look comes back and stays: lit, no strobe, no effect's black.
    after = _run(engine, stage, sent, 2.0, start=200)
    assert set(np.unique(after[:, MOVER_SHUTTER])) == {OPEN} and not after[:, BAT_STROBE].any()
    assert after[30:, PAR_RED].min() > 0 and after[30:, MOVER_DIMMER].min() > 0, "the look is lit, not black"
    assert _flashes_in_worst_second(after[30:, PAR_RED]) == 0
    assert all(f.strobe_hz == 0.0 for f in engine.fixtures.fixtures.values())
    # Every frame that reached the wire in this test went through the stage.
    assert stage.frames == staged_before + 1 + len(after)
    assert any(e["event_type"] == "stop_all_fx" for e in engine.get_safety_events())


def test_stop_all_fx_stops_the_automatic_layer_on_the_autopilot():
    engine, stage, sent = _engine(arm=True, auto=True)
    engine._clock_locked = True
    engine._clock_period = 0.5

    def music(i):
        engine._clock_locked = True
        engine.update_audio(energy=0.7, bass=0.6, mid=0.5, high=0.4, is_beat=i % 30 == 0,
                            beat_number=i // 30, bpm=120.0)

    for i in range(int(6.0 * FPS)):
        music(i)
        engine.update(DT)
    engaged_before = engine.auto_dimmer.engaged
    engine.stop_all_fx()
    for i in range(int(4.0 * FPS)):
        music(i)
        engine.update(DT)
        assert not engine.auto_dimmer.engaged
    assert engine.config.auto_dimmer_effects is False
    assert engaged_before, "the automatic layer never engaged; this test proves nothing"


def test_stop_all_fx_is_not_a_blackout_and_leaves_a_latched_one_alone():
    engine, stage, sent = _engine(arm=True)
    engine.set_grand_master(0.6)
    engine.stop_all_fx()
    assert not engine.blackout_active and engine.grand_master == 0.6
    engine.blackout()
    engine.stop_all_fx()
    assert engine.blackout_active, "it does not release a blackout either"


# --- cost ---------------------------------------------------------------------


def test_the_shutter_guard_adds_far_less_than_50ms_on_a_two_hundred_fixture_rig():
    manager = FixtureGroupManager()
    fixtures = []
    for i in range(200):
        fixture = Fixture(id=f"mh{i}", name=f"Mover {i}", dmx_address=1 + (i % 50) * 10, universe=i // 50,
                          fixture_type="mover",
                          channels={"pan": 0, "tilt": 2, "dimmer": 4, "shutter": 5,
                                    "red": 6, "green": 7, "blue": 8})
        fixture.range_values = {"shutter": SHUTTER}
        fixtures.append(fixture)
    manager.add_fixtures(fixtures)
    engine = EffectsEngine(EffectsConfig(fps=FPS, auto_mode=False, strobe_enabled=True,
                                         accessibility_mode="performance", strobe_hz_cap=18.0))
    engine._section_templates_enabled = False
    engine.set_fixture_manager(manager)
    stage = OutputStage()
    sent = {}
    engine.set_dmx_callback(lambda universe, frame: sent.__setitem__(universe, list(frame)))
    engine.attach_output_stage(stage)
    engine.set_strobe_safety(enabled=True)
    engine.set_strobe(StrobeMode.CONTINUOUS, frequency=4.0)

    times = []
    for i in range(120):
        engine.update_audio(energy=0.8, bass=0.6, bpm=120.0)
        start = time.perf_counter()
        engine.update(DT)
        stage.process(dict(sent), now=i * DT)
        times.append(time.perf_counter() - start)
    assert stage.status()["shutter_guarded_slots"] == 200
    assert all(f.strobe_hz == 4.0 for f in manager.fixtures.values())
    assert sorted(times)[len(times) // 2] < 0.050
