"""D7 layer mixing and masters: group level x layer level x grand master, HTP/LTP
layers, the virtual dimmer on RGB fixtures with no dimmer channel, and frame time.
docs/DIMMER_EFFECTS.md."""

import math
import statistics
import time

import pytest

from app.services.dmx.output_stage import OutputStage
from app.services.effects import dimmer_mix
from app.services.effects.dimmer_mix import HTP, LTP, DimmerMixer, LAYER_AUTO, LAYER_OPERATOR
from app.services.effects.effects_engine import EffectsEngine
from app.services.effects.fixture_groups import Fixture, FixtureGroupManager
from app.services.effects.group_dimmer import BumpSettings

FPS = 60.0
DT = 1.0 / FPS


# --- the mixer on its own ---------------------------------------------------


def test_layer_order_and_defaults_are_ltp_at_full():
    mixer = DimmerMixer()
    status = mixer.status()
    # D11 adds the smart hits layer between the automatic layer and the operator's.
    assert [row["layer"] for row in status["layers"]] == ["base", "auto", "hits", "operator", "safety"]
    assert mixer.mode(LAYER_AUTO) == LTP and mixer.mode(LAYER_OPERATOR) == LTP
    assert mixer.layer_level(LAYER_AUTO) == 1.0 and mixer.group_level("anything") == 1.0
    assert [row["configurable"] for row in status["layers"]] == [False, True, True, True, False]
    with pytest.raises(ValueError):
        mixer.set_mode("safety", HTP)
    with pytest.raises(ValueError):
        mixer.set_mode(LAYER_AUTO, "loudest")
    with pytest.raises(ValueError):
        mixer.set_group_level("g", float("nan"))


def test_group_level_and_layer_level_multiply_the_effect():
    mixer = DimmerMixer()
    mixer.set_group_level("front", 0.5, snap=True)
    mixer.set_layer_level(LAYER_OPERATOR, 0.5, snap=True)
    out = mixer.operator_levels({"front": {"a": 1.0, "b": 0.6, "c": 0.0}})
    assert out == {"a": 0.25, "b": pytest.approx(0.15), "c": 0.0}
    assert type(out["c"]) is float and out["c"] == 0.0


def test_group_level_scales_before_the_htp_across_groups():
    mixer = DimmerMixer()
    mixer.set_group_level("dim", 0.3, snap=True)
    # "a" is full in the dim group and 0.5 in the full group: 0.5 wins, not 0.3 x 1.0... nor 1.0.
    out = mixer.operator_levels({"dim": {"a": 1.0}, "full": {"a": 0.5}})
    assert out["a"] == 0.5
    out = mixer.operator_levels({"dim": {"a": 1.0}, "full": {"a": 0.2}})
    assert out["a"] == pytest.approx(0.3)


@pytest.mark.parametrize("auto_mode, operator_mode, expected", [
    # base 0.6 under: auto at 0.0 (an off step), operator at 0.4.
    (LTP, LTP, 0.4),   # operator replaces whatever is below
    (LTP, HTP, 0.4),   # auto's 0 replaced the look; the operator's 0.4 is higher
    (HTP, LTP, 0.4),
    (HTP, HTP, 0.6),   # auto's 0 shows the look; operator's 0.4 is lower than it
])
def test_htp_and_ltp_stack_two_layers_predictably(auto_mode, operator_mode, expected):
    mixer = DimmerMixer()
    mixer.set_mode(LAYER_AUTO, auto_mode)
    mixer.set_mode(LAYER_OPERATOR, operator_mode)
    out = mixer.mix({"f": 0.6}, auto={"f": 0.0}, operator={"f": 0.4})
    assert out["f"] == pytest.approx(expected)


def test_ltp_off_step_is_exactly_zero_and_htp_off_step_shows_the_layer_below():
    mixer = DimmerMixer()
    # LTP (default): an operator off step over a lit auto step and a lit look is 0.
    out = mixer.mix({"f": 0.7}, auto={"f": 0.9}, operator={"f": 0.0})
    assert out["f"] == 0.0 and type(out["f"]) is float
    # Only an auto layer: its 0 replaces the look.
    assert mixer.mix({"f": 0.7}, auto={"f": 0.0})["f"] == 0.0
    mixer.set_mode(LAYER_OPERATOR, HTP)
    assert mixer.mix({"f": 0.7}, auto={"f": 0.9}, operator={"f": 0.0})["f"] == 0.9
    assert mixer.mix({"f": 0.7}, auto={"f": 0.9}, operator={"f": 1.0})["f"] == 1.0
    # A fixture no layer touches is not in the mix: the look keeps it.
    assert "g" not in mixer.mix({"f": 0.7, "g": 0.5}, operator={"f": 0.0})


def test_auto_handover_crossfade_is_kept_in_ltp_and_adds_only_in_htp():
    mixer = DimmerMixer()
    assert mixer.mix({"f": 0.8}, auto={"f": 0.0}, auto_mix=0.25)["f"] == pytest.approx(0.6)
    mixer.set_mode(LAYER_AUTO, HTP)
    assert mixer.mix({"f": 0.8}, auto={"f": 0.0}, auto_mix=0.25)["f"] == pytest.approx(0.8)
    assert mixer.mix({"f": 0.2}, auto={"f": 1.0}, auto_mix=0.5)["f"] == pytest.approx(0.5)


def test_a_level_change_glides_and_never_rises_a_flash():
    mixer = DimmerMixer()
    mixer.set_group_level("g", 0.0, snap=True)
    mixer.set_group_level("g", 1.0)
    values = []
    for i in range(int(3 * FPS)):
        mixer.advance(i * DT)
        values.append(mixer.group_level("g"))
    rises = [b - a for a, b in zip(values, values[1:])]
    assert max(rises) <= dimmer_mix.LEVEL_GLIDE_PER_S * DT + 1e-12
    # Never more than 0.05 of full in any 100 ms: far under the stage's 0.18 flash line.
    per_100ms = int(round(0.1 * FPS))
    assert max(values[i + per_100ms] - values[i] for i in range(len(values) - per_100ms)) <= 0.05 + 1e-9
    assert values[-1] == 1.0  # it arrives exactly


# --- through the engine and the real output stage ---------------------------


def _rig(n=4, channels=None, fixture_type="wash"):
    manager = FixtureGroupManager()
    manager.add_fixtures([
        Fixture(id=f"rf{i}", name=f"Par {i}", dmx_address=1 + 8 * i, x=float(i), z=1.0,
                fixture_type=fixture_type, pan_range=0.0, tilt_range=0.0,
                channels=dict(channels or {"dimmer": 0, "red": 1, "green": 2, "blue": 3}))
        for i in range(n)
    ])
    return manager


def _engine(manager, stage=None):
    engine = EffectsEngine()
    engine.config.auto_dimmer_effects = False  # the operator layer alone, for exact levels
    engine.set_fixture_manager(manager)
    if stage is not None:
        engine.attach_output_stage(stage)
    sent = {}
    engine.set_dmx_callback(lambda u, frame: sent.__setitem__(u, list(frame)))
    return engine, sent


@pytest.mark.parametrize("high, group_level, master", [
    (1.0, 0.5, 0.5),   # 50 % group x 50 % master = 25 % of the effect's high
    (0.8, 0.5, 0.5),
    (1.0, 1.0, 0.5),
    (1.0, 0.5, 1.0),
])
def test_group_level_and_grand_master_multiply_the_effect_per_fixture(high, group_level, master):
    stage = OutputStage()
    engine, sent = _engine(_rig(), stage)
    engine.group_dimmers.start("front", ["rf2", "rf0"], BumpSettings(decay_ms=150, level=high))
    engine.dimmer_mix.set_group_level("front", group_level, snap=True)
    engine.set_grand_master(master)
    expected = high * group_level * master

    peaks, blacks = [], []
    for i in range(int(6 * FPS)):
        engine.update_audio(energy=0.6, bass=0.5, bpm=90.0)
        engine.update(DT)
        out = stage.process({0: sent[0]}, now=i * DT)[0]
        for fid, slot in (("rf2", 16), ("rf0", 0)):
            level = engine.fixtures.fixtures[fid].dimmer
            if level == high * group_level:  # the effect at its high, after the group level
                peaks.append(out[slot])
            elif level == 0.0:
                blacks.append(out[slot])
    assert len(peaks) >= 4
    # The engine's byte truncates and the stage floors the master: within one step.
    assert all(abs(byte - expected * 255.0) <= 1.0 for byte in peaks), (peaks[:4], expected * 255)
    assert all(byte == 0 for byte in blacks) and len(blacks) > len(peaks)
    assert stage.limited_frames == 0
    # The rest of the rig is the look's and the master scales it in the stage only.
    status = engine.dimmer_mix_status()
    assert status["grand_master"] == master and status["groups"]["front"]["level"] == group_level


def test_without_a_stage_the_master_is_applied_once_on_the_engine_path():
    engine, sent = _engine(_rig())
    engine.group_dimmers.start("front", ["rf1"], BumpSettings(decay_ms=150))
    engine.dimmer_mix.set_group_level("front", 0.5, snap=True)
    engine.set_grand_master(0.5)
    peaks = []
    for _ in range(int(6 * FPS)):
        engine.update_audio(energy=0.6, bass=0.5, bpm=90.0)
        engine.update(DT)
        if engine.fixtures.fixtures["rf1"].dimmer == 0.5:
            peaks.append(sent[0][8])
    assert peaks and all(byte == int(0.25 * 255) for byte in peaks)


def test_operator_htp_over_the_look_shows_the_look_in_the_effects_black():
    engine, sent = _engine(_rig())
    engine.group_dimmers.start("front", ["rf1"], BumpSettings(decay_ms=120))
    ltp = []
    for _ in range(int(4 * FPS)):
        engine.update_audio(energy=0.6, bass=0.5, bpm=90.0)
        engine.update(DT)
        ltp.append(engine.fixtures.fixtures["rf1"].dimmer)
    assert ltp.count(0.0) > len(ltp) // 3  # LTP default: the effect's black is black

    engine.dimmer_mix.set_mode(LAYER_OPERATOR, HTP)
    htp, look = [], []
    for _ in range(int(4 * FPS)):
        engine.update_audio(energy=0.6, bass=0.5, bpm=90.0)
        engine.update(DT)
        htp.append(engine.fixtures.fixtures["rf1"].dimmer)
        look.append(engine.fixtures.fixtures["rf2"].dimmer)  # same look, not in the group
    assert min(look) > 0.0
    assert 0.0 not in htp  # the look shows through the bump's black
    assert max(htp) == 1.0  # and the hit still reaches full


@pytest.mark.parametrize("channels", [
    {"red": 0, "green": 1, "blue": 2},
    {"red": 0, "green": 1, "blue": 2, "white": 3, "amber": 4, "uv": 5},
])
def test_virtual_dimmer_rgb_chase_off_steps_are_exactly_zero_on_every_colour(channels):
    stage = OutputStage()
    rig = _rig(4, channels=channels, fixture_type="led_par")
    assert not any(f.has_channel("dimmer") for f in rig.fixtures.values())
    engine, sent = _engine(rig, stage)
    for fixture in rig.fixtures.values():
        fixture.white = fixture.amber = fixture.uv = 0.5  # the look leaves these alone
    order = ["rf3", "rf1", "rf0", "rf2"]
    engine.group_dimmers.start("leds", order, BumpSettings(effect="chase", speed_beats=1.0))
    engine.dimmer_mix.set_group_level("leds", 0.5, snap=True)
    engine._clock_period = 60.0 / 120.0

    lit_seen, off_seen = 0, 0
    lit_order = []
    for i in range(int(8 * FPS)):
        engine.update_audio(energy=0.6, bass=0.5, bpm=120.0)
        engine.update(DT)
        out = stage.process({0: sent[0]}, now=i * DT)[0]
        for fixture in rig.fixtures.values():
            base = fixture.dmx_address - 1
            colour = [out[base + offset] for offset in fixture.channels.values()]
            if fixture.dimmer == 0.0:
                off_seen += 1
                assert colour == [0] * len(colour), (fixture.id, colour)
            elif fixture.dimmer == 0.5:
                lit_seen += 1
                assert max(colour) > 0
                if fixture.has_channel("white"):
                    # The white the look left lit is scaled, not dropped: on when lit, 0 when off.
                    assert out[base + fixture.channels["white"]] > 0
                if not lit_order or lit_order[-1] != fixture.id:
                    lit_order.append(fixture.id)
    assert lit_seen > 0 and off_seen > 3 * lit_seen - 10
    # The chase walks the selection order, never the id order.
    assert len(lit_order) >= 8
    assert all(order.index(b) == (order.index(a) + 1) % len(order) for a, b in zip(lit_order, lit_order[1:]))
    assert stage.limited_frames == 0


def test_a_group_level_glide_under_a_running_wave_is_never_limited_by_the_stage():
    stage = OutputStage()
    engine, sent = _engine(_rig(), stage)
    engine.group_dimmers.start("all", ["rf0", "rf1", "rf2", "rf3"],
                               BumpSettings(effect="wave", shape="sine", cycle_beats=4.0))
    engine.dimmer_mix.set_group_level("all", 0.0, snap=True)
    levels = []
    for i in range(int(10 * FPS)):
        if i == int(2 * FPS):
            engine.dimmer_mix.set_group_level("all", 1.0)  # a fader pushed from 0 to full
        engine.update_audio(energy=0.6, bass=0.5, bpm=120.0)
        engine.update(DT)
        stage.process({0: sent[0]}, now=i * DT)
        levels.append(engine.dimmer_mix.group_level("all"))
    assert levels[int(2 * FPS)] < 0.05 and levels[-1] == 1.0
    assert stage.limited_frames == 0


# --- the automatic layer (D5) through the mixer -------------------------------


def _auto_engine(stage=None):
    from app.services.effects.effects_engine import EffectsConfig

    engine = EffectsEngine(EffectsConfig(fps=60.0, auto_mode=True, strobe_enabled=False))
    manager = FixtureGroupManager()
    manager.add_fixtures([
        Fixture(id=f"rf{i}", name=f"Par {i}", dmx_address=1 + 8 * i, x=float((i * 3) % 8), z=float(i % 2),
                fixture_type="wash", pan_range=0.0, tilt_range=0.0,
                channels={"dimmer": 0, "red": 1, "green": 2, "blue": 3})
        for i in range(8)
    ])
    engine.set_fixture_manager(manager)
    if stage is not None:
        engine.attach_output_stage(stage)
    sent = {}
    engine.set_dmx_callback(lambda u, frame: sent.__setitem__(u, list(frame)))
    # What the D5 layer and the operator groups asked for, before the mixer.
    seen = {}
    render, render_groups = engine.auto_dimmer.render, engine.group_dimmers.render_groups

    def auto_render(*a, **k):
        seen["auto"] = dict(render(*a, **k))
        return seen["auto"]

    def operator_render(*a, **k):
        seen["operator"] = {g: dict(lv) for g, lv in render_groups(*a, **k).items()}
        return seen["operator"]

    engine.auto_dimmer.render = auto_render
    engine.group_dimmers.render_groups = operator_render
    return engine, sent, seen


def _auto_frame(engine, i, section="verse", bpm=120.0):
    engine._force_section(section, 1e9)
    engine._clock_locked = True
    engine._clock_period = 60.0 / bpm
    if i % 3 == 0:
        engine.update_audio(energy=0.6, bass=0.6, mid=0.6, high=0.36, bpm=bpm, programme_level=0.5)
    engine.update(DT)


def test_auto_layer_level_and_grand_master_multiply_the_automatic_effect():
    stage = OutputStage()
    engine, sent, seen = _auto_engine(stage)
    engine.dimmer_mix.set_layer_level(LAYER_AUTO, 0.5, snap=True)
    engine.set_grand_master(0.5)
    checked, blacks = 0, 0
    for i in range(int(12 * FPS)):
        _auto_frame(engine, i)
        out = stage.process({0: sent[0]}, now=i * DT)[0]
        if engine._auto_mix < 1.0 or "auto" not in seen:
            continue
        dip = 1.0 - max(0.0, min(1.0, float(engine._drop_dip)))
        for fid, asked in seen["auto"].items():
            level = engine.fixtures.fixtures[fid].dimmer
            assert level == pytest.approx(asked * dip * 0.5, abs=1e-12)
            byte = out[8 * int(fid[2:])]
            assert abs(byte - asked * dip * 0.25 * 255.0) <= 1.0
            checked += asked > 0.0
            if asked == 0.0:
                blacks += 1
                assert byte == 0
    assert engine.auto_dimmer.engaged
    assert checked > 50 and blacks > 0


def test_operator_htp_keeps_the_fixture_in_the_automatic_layer_and_takes_the_higher():
    engine, sent, seen = _auto_engine()
    engine.group_dimmers.start("mine", ["rf0"], BumpSettings(decay_ms=120))
    engine.dimmer_mix.set_mode(LAYER_OPERATOR, HTP)
    both, auto_wins, operator_wins = 0, 0, 0
    for i in range(int(12 * FPS)):
        _auto_frame(engine, i)
        if engine._auto_mix < 1.0 or "rf0" not in seen.get("auto", {}):
            continue
        dip = 1.0 - max(0.0, min(1.0, float(engine._drop_dip)))
        auto_level = seen["auto"]["rf0"] * dip
        operator_level = seen["operator"]["mine"]["rf0"]
        assert engine.fixtures.fixtures["rf0"].dimmer == pytest.approx(max(auto_level, operator_level), abs=1e-12)
        both += 1
        auto_wins += auto_level > operator_level
        operator_wins += operator_level > auto_level
    # On HTP the layer keeps the operator's fixture in its order (on LTP it is taken out).
    assert "rf0" in engine.auto_dimmer.status(True)["order"]
    assert both > 50 and auto_wins > 0 and operator_wins > 0


def test_two_hundred_fixture_frame_is_under_50ms_through_the_stage():
    stage = OutputStage()
    manager = FixtureGroupManager()
    fixtures = []
    for i in range(200):
        # Half on a dimmer channel, half with only their colour (virtual dimmer).
        channels = ({"dimmer": 0, "red": 1, "green": 2, "blue": 3} if i % 2
                    else {"red": 0, "green": 1, "blue": 2, "white": 3})
        fixtures.append(Fixture(id=f"rf{i}", name=f"F{i}", universe=i // 100,
                                dmx_address=1 + 5 * (i % 100), x=float(i % 20), z=float(i // 20),
                                fixture_type="wash", pan_range=0.0, tilt_range=0.0, channels=channels))
    manager.add_fixtures(fixtures)
    engine = EffectsEngine()
    engine.set_fixture_manager(manager)
    engine.attach_output_stage(stage)
    sent = {}
    engine.set_dmx_callback(lambda u, frame: sent.__setitem__(u, list(frame)))
    ids = [f"rf{i}" for i in range(200)]
    engine.group_dimmers.start("all", ids[::-1], BumpSettings(effect="chase", speed_beats=0.5, width=3, fade=0.3))
    engine.group_dimmers.start("half", ids[:100], BumpSettings(effect="wave", shape="sine", cycle_beats=4.0))
    engine.dimmer_mix.set_group_level("all", 0.7, snap=True)
    engine.dimmer_mix.set_group_level("half", 0.4)
    engine.set_grand_master(0.8)

    times = []
    for i in range(int(4 * FPS)):
        engine.update_audio(energy=0.6, bass=0.5, bpm=128.0)
        t0 = time.perf_counter()
        engine.update(DT)
        stage.process(dict(sent), now=i * DT)
        times.append(time.perf_counter() - t0)
    steady = times[30:]
    assert statistics.median(steady) < 0.050
    assert sorted(steady)[int(len(steady) * 0.95)] < 0.050
    assert all(math.isfinite(f.dimmer) for f in manager.fixtures.values())
