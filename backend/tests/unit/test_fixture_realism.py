"""D9 fixture realism: per-profile dimmer curves applied once in the G2 output
stage, and the lamp response a profile carries for the previs (never applied
to the wire). docs/DIMMER_EFFECTS.md."""

import time
from types import SimpleNamespace

import numpy as np
import pytest

from app.schemas.rig import _serialize_fixture
from app.services.dmx.fixture_realism import (
    CURVE_INVERSE_SQUARE, CURVE_LINEAR, CURVE_NONE, CURVE_S, CURVE_SQUARE, CURVES,
    LAMP_DEFAULTS, LAMP_DISCHARGE, LAMP_LED, LAMP_TUNGSTEN, apply_realism, curve_lut,
    infer_lamp, lamp_from_text, normalise_curve, resolve_realism,
)
from app.services.dmx.output_stage import OutputStage
from app.services.effects.effects_engine import EffectsEngine
from app.services.effects.fixture_groups import (
    Fixture, FixtureGroupManager, fixture_dimmer_curve,
)
from app.services.effects.group_dimmer import BumpSettings

FPS = 60.0
DT = 1.0 / FPS
NON_LINEAR = (CURVE_SQUARE, CURVE_INVERSE_SQUARE, CURVE_S)


# --- the curves --------------------------------------------------------------


@pytest.mark.parametrize("curve", CURVES)
def test_every_curve_maps_zero_to_zero_and_full_to_full_exactly(curve):
    lut = curve_lut(curve)
    assert lut.shape == (256,)
    assert int(lut[0]) == 0
    assert int(lut[255]) == 255


@pytest.mark.parametrize("curve", CURVES)
def test_every_curve_is_monotonic_and_never_sends_a_lit_level_as_zero(curve):
    lut = curve_lut(curve).astype(int)
    assert all(b >= a for a, b in zip(lut, lut[1:]))
    assert all(v >= 1 for v in lut[1:])


def test_linear_and_none_leave_every_byte_alone():
    for curve in (CURVE_LINEAR, CURVE_NONE):
        assert list(curve_lut(curve)) == list(range(256))


def test_square_law_midpoint_is_lower_than_linear_and_inverse_square_higher():
    assert curve_lut(CURVE_SQUARE)[128] < 128
    assert curve_lut(CURVE_SQUARE)[128] == round(255 * (128 / 255) ** 2)  # about a quarter
    assert curve_lut(CURVE_INVERSE_SQUARE)[128] > 128
    assert all(curve_lut(CURVE_SQUARE)[i] <= i for i in range(256))
    assert all(curve_lut(CURVE_INVERSE_SQUARE)[i] >= i for i in range(256))


def test_s_curve_is_slow_at_the_ends_and_fast_through_the_middle():
    lut = curve_lut(CURVE_S).astype(int)
    assert abs(lut[128] - 128) <= 1  # passes through the middle
    assert all(lut[i] <= i for i in range(1, 128))  # below linear in the low half
    assert all(lut[i] >= i for i in range(128, 255))  # above it in the high half
    steps = np.diff(lut)
    assert steps[120:136].mean() > steps[:16].mean() and steps[120:136].mean() > steps[-16:].mean()


def test_curve_names_and_aliases():
    assert normalise_curve("Square Law") == CURVE_SQUARE
    assert normalise_curve("raw") == CURVE_NONE
    assert normalise_curve("S-curve") == CURVE_S
    assert normalise_curve("cubic") is None and normalise_curve(None) is None


# --- lamps and defaults ------------------------------------------------------


def test_lamp_defaults_per_type():
    assert LAMP_DEFAULTS[LAMP_LED] == {"dimmer_curve": CURVE_LINEAR, "rise_ms": 0.0, "fall_ms": 0.0}
    tungsten = LAMP_DEFAULTS[LAMP_TUNGSTEN]
    assert tungsten["dimmer_curve"] == CURVE_SQUARE
    assert 150 <= tungsten["rise_ms"] <= 300 and tungsten["fall_ms"] > tungsten["rise_ms"]
    discharge = LAMP_DEFAULTS[LAMP_DISCHARGE]
    assert discharge["dimmer_curve"] == CURVE_LINEAR and 30 <= discharge["rise_ms"] <= 80


def test_lamp_is_inferred_from_evidence_only():
    assert infer_lamp("dimmer", model="4ch pack") == LAMP_TUNGSTEN
    assert infer_lamp("wash", model="Source Four Fresnel") == LAMP_TUNGSTEN
    assert infer_lamp("beam", model="Sharpy MSD Platinum") == LAMP_DISCHARGE
    assert infer_lamp("led_par", model="Par 64 LED") == LAMP_LED  # an LED in a PAR 64 can
    # An LED type or RGB emitters veto a tungsten or discharge name.
    assert infer_lamp("led_par", model="PAR 64 RGBW") == LAMP_LED
    assert infer_lamp("led_bar", model="Fresnel batten") == LAMP_LED
    assert infer_lamp("wash", model="PAR 64 RGBW", has_rgb=True) == LAMP_LED
    assert infer_lamp("beam", model="MSD beam", has_rgb=True) == LAMP_LED
    assert infer_lamp("wash", model="PAR 64", has_rgb=False) == LAMP_TUNGSTEN
    assert resolve_realism({"fixture_type": "wash", "model": "PAR 64 RGBW",
                            "has_rgb": True})["dimmer_curve"] == CURVE_LINEAR
    assert infer_lamp("moving_head", model="Rogue R2 Wash") == LAMP_LED  # no evidence: LED
    assert infer_lamp("beam", model="Pointe") == LAMP_LED
    assert lamp_from_text("Halogen") == LAMP_TUNGSTEN and lamp_from_text("LEDs") == LAMP_LED
    assert lamp_from_text("") is None and lamp_from_text(None) is None


def test_resolve_fills_defaults_and_says_where_each_value_came_from():
    led = resolve_realism({"fixture_type": "led_par", "model": "Par"})
    assert led["lamp_type"] == LAMP_LED and led["dimmer_curve"] == CURVE_LINEAR
    assert led["rise_ms"] == 0.0 and led["fall_ms"] == 0.0 and led["instant"] is True
    assert led["source"]["lamp_type"] == "inferred" and led["source"]["dimmer_curve"] == "default"

    set_ = resolve_realism({"fixture_type": "led_par", "lamp_type": "tungsten",
                            "dimmer_curve": "s_curve", "rise_ms": 250, "fall_ms": None})
    assert set_["lamp_type"] == LAMP_TUNGSTEN and set_["dimmer_curve"] == CURVE_S
    assert set_["rise_ms"] == 250.0 and set_["fall_ms"] == LAMP_DEFAULTS[LAMP_TUNGSTEN]["fall_ms"]
    assert set_["instant"] is False
    assert set_["source"] == {"dimmer_curve": "profile", "lamp_type": "profile",
                              "rise_ms": "profile", "fall_ms": "default"}


# --- the response data reaches the previs ------------------------------------


def test_response_times_are_in_the_fixture_data_the_previs_receives():
    profile = SimpleNamespace(id=7, manufacturer="ETC", model="Source Four", fixture_type="dimmer",
                              categories=None, dimmer_curve=None, lamp_type=None,
                              rise_ms=None, fall_ms=180.0, modes=[])
    data = _serialize_fixture(profile)
    assert data["realism"]["lamp_type"] == LAMP_TUNGSTEN
    assert data["realism"]["rise_ms"] == LAMP_DEFAULTS[LAMP_TUNGSTEN]["rise_ms"]
    assert data["realism"]["fall_ms"] == 180.0
    assert data["realism"]["dimmer_curve"] == CURVE_SQUARE
    assert data["fall_ms"] == 180.0 and data["rise_ms"] is None  # what the profile sets
    # A plain dict (the demo rig path) gets it too.
    assert _serialize_fixture({"fixture_type": "led_par", "model": "x"})["realism"]["instant"] is True


def test_demo_rig_payload_carries_realism():
    import asyncio
    from app.api.endpoints import demo
    rig = asyncio.run(demo.get_demo_rig(preset=demo.DEFAULT_DEMO_PRESET, request=None))
    assert rig["fixtures"]
    for rig_fixture in rig["fixtures"]:
        realism = rig_fixture["fixture"]["realism"]
        # The demo rig's fixtures are RGB LEDs, as the engine renders them.
        assert realism["lamp_type"] == LAMP_LED and realism["instant"] is True
        assert realism["dimmer_curve"] == CURVE_LINEAR


# --- through the output stage ------------------------------------------------


def _stage(curve, roles, dimmers=(), virtual=()):
    stage = OutputStage()
    stage.set_flash_policy(True, 30)  # room to step freely; the limiter is tested apart
    stage.set_patch({0: [roles]}, dimmer_curves={0: [
        {"curve": curve, "dimmers": list(dimmers), "virtual": list(virtual)}]})
    return stage


def _frame(values):
    return list(values) + [0] * (512 - len(values))


@pytest.mark.parametrize("curve", CURVES)
def test_stage_curves_a_dimmer_slot_once(curve):
    stage = _stage(curve, {0: "intensity"}, dimmers=[0])
    lut = curve_lut(curve)
    for i, value in enumerate((0, 1, 64, 128, 200, 255, 128, 0)):
        out = stage.process({0: _frame([value])}, now=10.0 * i)[0]
        assert out[0] == lut[value], (curve, value, out[0])
    # The same frame again is not curved again: no compounding frame on frame.
    first = stage.process({0: _frame([128])}, now=100.0)[0][0]
    again = stage.process({0: _frame([128])}, now=100.1)[0][0]
    assert first == again == lut[128]


def test_curve_comes_after_the_grand_master_and_is_applied_once():
    stage = _stage(CURVE_SQUARE, {0: "intensity"}, dimmers=[0])
    stage.set_master(0.5)
    out = stage.process({0: _frame([255])}, now=0.0)[0][0]
    # 255 x 0.5 floored is 127, then the curve: not 127 squared twice, not floor(lut[255] x 0.5).
    assert out == curve_lut(CURVE_SQUARE)[127]
    assert out != int(curve_lut(CURVE_SQUARE)[255] * 0.5)
    assert out != curve_lut(CURVE_SQUARE)[int(curve_lut(CURVE_SQUARE)[127])]
    stage.blackout()
    assert stage.process({0: _frame([255])}, now=10.0)[0][0] == 0


def test_virtual_dimmer_curves_the_brightest_colour_and_keeps_the_hue():
    roles = {0: "intensity", 1: "intensity", 2: "intensity"}
    stage = _stage(CURVE_SQUARE, roles, virtual=[0, 1, 2])
    lut = curve_lut(CURVE_SQUARE)
    out = stage.process({0: _frame([128, 64, 0])}, now=0.0)[0]
    assert out[0] == lut[128]  # the brightest takes the curve exactly
    assert out[2] == 0  # an unlit colour stays 0
    assert abs(out[1] / out[0] - 0.5) < 0.05  # the ratio, so the hue, holds
    # Full colour is unchanged, black is black.
    assert list(stage.process({0: _frame([255, 128, 0])}, now=10.0)[0][:3]) == [255, 128, 0]
    assert list(stage.process({0: _frame([0, 0, 0])}, now=20.0)[0][:3]) == [0, 0, 0]


def test_unpatched_and_non_light_slots_are_never_curved():
    stage = OutputStage()
    stage.set_flash_policy(True, 30)
    stage.set_patch({0: [{0: "intensity", 1: "fixed"}]},
                    dimmer_curves={0: [{"curve": CURVE_SQUARE, "dimmers": [0]}]})
    out = stage.process({0: _frame([128, 128, 128])}, now=0.0)[0]
    assert out[0] == curve_lut(CURVE_SQUARE)[128]
    assert out[1] == 128 and out[2] == 128
    assert stage.status()["dimmer_curved_slots"] == 1


def test_a_slot_given_twice_is_curved_once():
    stage = OutputStage()
    stage.set_flash_policy(True, 30)
    stage.set_patch({0: [{0: "intensity"}]}, dimmer_curves={0: [
        {"curve": CURVE_SQUARE, "dimmers": [0]},
        {"curve": CURVE_SQUARE, "dimmers": [0], "virtual": [0]},
    ]})
    assert stage.process({0: _frame([128])}, now=0.0)[0][0] == curve_lut(CURVE_SQUARE)[128]


def test_the_flash_limiter_judges_the_curved_bytes():
    """A rise that is free when linear but a flash once curved is still limited:
    the curve sits before the limiter and can never slip a flash past it."""
    def run(curve):
        stage = OutputStage()
        stage.set_flash_policy(False, 0)  # no flash budget at all
        stage.set_patch({0: [{0: "intensity"}]},
                        dimmer_curves={0: [{"curve": curve, "dimmers": [0]}]})
        stage.process({0: _frame([0])}, now=0.0)
        out = stage.process({0: _frame([40])}, now=0.2)[0][0]  # 0.157 of full: free when linear
        return out, stage.limited_frames
    linear_out, linear_limited = run(CURVE_LINEAR)
    assert linear_out == 40 and linear_limited == 0
    curved_out, curved_limited = run(CURVE_INVERSE_SQUARE)
    assert curve_lut(CURVE_INVERSE_SQUARE)[40] / 255 > 0.18  # would be a flash
    assert curved_limited == 1 and curved_out < curve_lut(CURVE_INVERSE_SQUARE)[40]


# --- through the engine ------------------------------------------------------


def _rig(curve, n=4, channels=None, fixture_type="wash"):
    manager = FixtureGroupManager()
    fixtures = []
    for i in range(n):
        fixture = Fixture(id=f"rf{i}", name=f"Lamp {i}", dmx_address=1 + 8 * i, x=float(i), z=1.0,
                          fixture_type=fixture_type, pan_range=0.0, tilt_range=0.0,
                          channels=dict(channels or {"dimmer": 0, "red": 1, "green": 2, "blue": 3}))
        fixture.dimmer_curve = curve
        fixtures.append(fixture)
    manager.add_fixtures(fixtures)
    return manager


def _engine(manager, stage):
    engine = EffectsEngine()
    engine.config.auto_dimmer_effects = False
    engine.set_fixture_manager(manager)
    engine.attach_output_stage(stage)
    sent = {}
    engine.set_dmx_callback(lambda u, frame: sent.__setitem__(u, list(frame)))
    return engine, sent


def test_engine_fixture_defaults_are_an_led_and_change_no_byte():
    fixture = Fixture(id="a", name="a", dmx_address=1, channels={"dimmer": 0})
    assert fixture.dimmer_curve == CURVE_LINEAR and fixture.lamp_type == LAMP_LED
    assert fixture.rise_ms == 0.0 and fixture.fall_ms == 0.0
    assert fixture_dimmer_curve(fixture) is None


def test_fixture_curve_patch_uses_the_dimmer_or_the_virtual_dimmer():
    with_dimmer = Fixture(id="a", name="a", dmx_address=11,
                          channels={"dimmer": 0, "dimmer_fine": 1, "red": 2, "pan": 3},
                          dimmer_curve=CURVE_SQUARE)
    assert fixture_dimmer_curve(with_dimmer) == {"curve": CURVE_SQUARE, "dimmers": [10], "virtual": []}
    rgb = Fixture(id="b", name="b", dmx_address=1, channels={"red": 0, "green": 1, "blue": 2, "white": 3},
                  dimmer_curve=CURVE_S)
    assert fixture_dimmer_curve(rgb) == {"curve": CURVE_S, "dimmers": [], "virtual": [0, 1, 2, 3]}
    cmy = Fixture(id="c", name="c", dmx_address=1, channels={"cyan": 0, "magenta": 1},
                  dimmer_curve=CURVE_SQUARE)
    assert fixture_dimmer_curve(cmy) is None


def test_apply_realism_puts_the_profile_on_an_engine_fixture():
    fixture = Fixture(id="a", name="a", dmx_address=1, channels={"dimmer": 0})
    apply_realism(fixture, SimpleNamespace(id=3, fixture_type="dimmer", model="pack",
                                           manufacturer=None, categories=None, dimmer_curve=None,
                                           lamp_type=None, rise_ms=None, fall_ms=None))
    assert fixture.dimmer_curve == CURVE_SQUARE and fixture.lamp_type == LAMP_TUNGSTEN
    assert fixture.rise_ms == LAMP_DEFAULTS[LAMP_TUNGSTEN]["rise_ms"] and fixture.profile_id == 3


@pytest.mark.parametrize("curve", CURVES)
def test_a_chase_step_off_reads_exactly_dmx_zero_through_each_curve(curve):
    stage = OutputStage()
    rig = _rig(curve)
    engine, sent = _engine(rig, stage)
    engine.group_dimmers.start("all", ["rf0", "rf1", "rf2", "rf3"],
                               BumpSettings(effect="chase", speed_beats=1.0))
    engine._clock_period = 60.0 / 120.0
    lut = curve_lut(curve)
    off_seen = lit_seen = 0
    for i in range(int(8 * FPS)):
        engine.update_audio(energy=0.6, bass=0.5, bpm=120.0)
        engine.update(DT)
        engine_frame = list(sent[0])
        out = stage.process({0: engine_frame}, now=i * DT)[0]
        for fixture in rig.fixtures.values():
            slot = fixture.dmx_address - 1
            if fixture.dimmer == 0.0:
                off_seen += 1
                assert out[slot] == 0, (curve, fixture.id, out[slot])
            elif fixture.dimmer == 1.0:
                lit_seen += 1
                assert out[slot] == 255  # full is full on every curve
            elif engine_frame[slot]:
                assert out[slot] == lut[engine_frame[slot]]  # curved once, after the engine
    assert off_seen > 0 and lit_seen > 0
    assert stage.limited_frames == 0


@pytest.mark.parametrize("curve", NON_LINEAR)
@pytest.mark.parametrize("master", [1.0, 0.5])
def test_virtual_dimmer_chase_through_the_engine_is_curved_once_and_off_is_zero(curve, master):
    """RGB pars with no dimmer: the engine scales their colours (the virtual
    dimmer), the stage takes the master and then the curve, once, on the
    brightest colour. Off steps are 0 on every colour byte."""
    stage = OutputStage()
    rgb = {"red": 0, "green": 1, "blue": 2}
    rig = _rig(curve, channels=rgb, fixture_type="led_par")
    engine, sent = _engine(rig, stage)
    engine.set_grand_master(master)
    engine.group_dimmers.start("all", ["rf0", "rf1", "rf2", "rf3"],
                               BumpSettings(effect="chase", speed_beats=1.0))
    engine._clock_period = 60.0 / 120.0
    lut = curve_lut(curve)
    off_seen = lit_seen = 0
    for i in range(int(8 * FPS)):
        engine.update_audio(energy=0.6, bass=0.5, bpm=120.0)
        engine.update(DT)
        engine_frame = list(sent[0])
        out = stage.process({0: engine_frame}, now=i * DT)[0]
        for fixture in rig.fixtures.values():
            base = fixture.dmx_address - 1
            colours = [out[base + k] for k in rgb.values()]
            if fixture.dimmer == 0.0:
                off_seen += 1
                assert colours == [0, 0, 0], (curve, fixture.id, colours)
            elif fixture.dimmer == 1.0:
                peak = max(engine_frame[base + k] for k in rgb.values())
                if peak:
                    lit_seen += 1
                    # The master, then the curve, each once: not curved twice,
                    # not curve(peak) x master.
                    assert max(colours) == lut[int(np.floor(peak * master))], (curve, peak, colours)
    assert off_seen > 0 and lit_seen > 0
    assert stage.limited_frames == 0


def test_engine_patches_the_stage_with_the_curve_and_follows_a_change():
    stage = OutputStage()
    rig = _rig(CURVE_SQUARE, n=2)
    engine, sent = _engine(rig, stage)
    engine.update_audio(energy=0.6, bass=0.5, bpm=120.0)
    engine.update(DT)
    assert stage.status()["dimmer_curved_slots"] == 2
    for fixture in rig.fixtures.values():
        fixture.dimmer_curve = CURVE_LINEAR  # what a profile edit does to the live rig
    engine.update(DT)
    assert stage.status()["dimmer_curved_slots"] == 0


def test_a_tungsten_snap_still_leaves_on_the_same_frame():
    """The lamp response is the previs's model of the fixture: the wire is
    never slowed. A 0-to-full step goes out on the very next staged frame."""
    stage = _stage(CURVE_SQUARE, {0: "intensity"}, dimmers=[0])
    stage.process({0: _frame([0])}, now=0.0)
    assert stage.process({0: _frame([255])}, now=DT)[0][0] == 255
    assert stage.process({0: _frame([0])}, now=2 * DT)[0][0] == 0


def test_curves_add_well_under_50ms_to_a_200_fixture_frame():
    rgb = {"red": 0, "green": 1, "blue": 2}
    curves = {}
    roles = {}
    patch = {}
    rng = np.random.default_rng(1)
    for i in range(200):
        universe, base = divmod(i, 100)
        start = base * 5
        if i % 2:
            item = {"curve": NON_LINEAR[i % 3], "dimmers": [start]}
            fixture_roles = {start: "intensity", start + 1: "colour", start + 2: "colour"}
        else:
            item = {"curve": NON_LINEAR[i % 3], "virtual": [start + k for k in rgb.values()]}
            fixture_roles = {start + k: "intensity" for k in rgb.values()}
        curves.setdefault(universe, []).append(item)
        patch.setdefault(universe, []).append(fixture_roles)
    plain, curved = OutputStage(), OutputStage()
    for stage in (plain, curved):
        stage.set_flash_policy(True, 30)
    plain.set_patch(patch)
    curved.set_patch(patch, dimmer_curves=curves)
    frames = [{u: list(rng.integers(0, 256, 512)) for u in (0, 1)} for _ in range(60)]

    def timed(stage):
        times = []
        for i, frame in enumerate(frames):
            start = time.perf_counter()
            stage.process(frame, now=i * DT)
            times.append(time.perf_counter() - start)
        return sorted(times)[len(times) // 2]

    added = timed(curved) - timed(plain)
    assert added < 0.050, added
    assert timed(curved) < 0.050
