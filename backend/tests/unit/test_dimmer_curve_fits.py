"""D9b: the D1-D6 flash fits judge the light each fixture's dimmer curve really sends.

Every effect here runs through the engine and the real `OutputStage`, with the
profile curve patched into the stage. "Unslowed" is checked on the wire: each
staged dimmer byte is exactly `curve_lut[byte the engine sent]`, so the curve
was applied once and the limiter never touched the frame, and every fixture
the engine has at 0.0 is byte 0.
"""

import pytest

from app.services.dmx.fixture_realism import curve_lut
from app.services.dmx.output_stage import OutputStage
from app.services.effects.dimmer_chase import ChasePattern
from app.services.effects.dimmer_curve_fit import ALL_LINEAR, FIT_SCALES, fixture_curves
from app.services.effects.dimmer_wave import WavePattern
from app.services.effects.effects_engine import EffectsEngine
from app.services.effects.fixture_groups import Fixture, FixtureGroupManager
from app.services.effects.group_dimmer import BeatInput, BumpSettings, GroupDimmerEffects

FPS = 60.0
DT = 1.0 / FPS
CURVED = ("square", "s_curve", "inverse_square")
IDS = ["rf3", "rf1", "rf0", "rf2"]  # selection order, not id order


def _rig(curves):
    manager = FixtureGroupManager()
    fixtures = []
    for i, curve in enumerate(curves):
        fixture = Fixture(id=f"rf{i}", name=f"Par {i}", dmx_address=1 + 8 * i, x=float(i), z=1.0,
                          fixture_type="wash", pan_range=0.0, tilt_range=0.0,
                          channels={"dimmer": 0, "red": 1, "green": 2, "blue": 3})
        fixture.dimmer_curve = curve
        fixtures.append(fixture)
    manager.add_fixtures(fixtures)
    return manager


def _run(curves, settings, bpm, seconds=8.0, selection=IDS, fit_curves=True, monkeypatch=None, master=1.0):
    """The effect through the engine and the real stage. Returns what the wire saw."""
    if not fit_curves:
        # The fit as before D9b: blind to the curves the stage still applies.
        monkeypatch.setattr(EffectsEngine, "_stage_curve_map", lambda self: {})
    engine = EffectsEngine()
    engine.set_fixture_manager(_rig(curves))
    stage = OutputStage()
    engine.attach_output_stage(stage)
    if master != 1.0:
        stage.set_master(master)
    sent = {}
    engine.set_dmx_callback(lambda u, frame: sent.__setitem__(u, list(frame)))
    engine.group_dimmers.start("g", selection, settings)
    engine._clock_period = 60.0 / bpm
    out = {"frames": [], "mismatch": 0, "dark": 0, "dark_lit": 0, "lit": 0}
    for i in range(int(seconds * FPS)):
        engine.update_audio(energy=0.6, bass=0.5, bpm=bpm)
        engine.update(DT)
        raw = list(sent[0])
        staged = stage.process({0: sent[0]}, now=i * DT)[0]
        out["frames"].append(list(staged))
        for fid in selection:
            k = int(fid[2:])
            slot = 8 * k
            lut = curve_lut(curves[k])
            expected = int(round(lut[raw[slot]] * master)) if master != 1.0 else int(lut[raw[slot]])
            if master == 1.0 and staged[slot] != expected:
                out["mismatch"] += 1
            level = engine.fixtures.fixtures[fid].dimmer
            if level == 0.0:
                out["dark"] += 1
                out["dark_lit"] += staged[slot] != 0
            elif level >= 0.5:
                out["lit"] += 1
    out["limited"] = stage.limited_frames
    out["status"] = engine.group_dimmers.status()["effects"][0]
    out["curved_slots"] = stage.status()["dimmer_curved_slots"]
    return out


def wave(**kw):
    return BumpSettings(effect="wave", **kw)


def chase(**kw):
    return BumpSettings(effect="chase", **kw)


# --- waves ----------------------------------------------------------------------


@pytest.mark.parametrize("curve", CURVED)
@pytest.mark.parametrize("shape, bpm", [("saw", 128.0), ("ramp", 128.0), ("sine", 96.0)])
def test_a_fitted_wave_on_a_curve_passes_the_stage_unslowed(curve, shape, bpm):
    out = _run([curve] * 4, wave(shape=shape, cycle_beats=1.0), bpm)
    assert out["curved_slots"] == 4          # the stage really curves these fixtures
    assert out["limited"] == 0               # no limiter cut anywhere
    assert out["mismatch"] == 0              # every byte is curve(byte sent), untouched
    assert out["dark"] > 0 and out["dark_lit"] == 0  # off is exactly byte 0
    assert out["lit"] > 0


@pytest.mark.parametrize("curve", CURVED)
def test_the_curve_is_what_lengthens_the_cycle_and_the_card_says_so(curve):
    linear = _run(["linear"] * 4, wave(shape="saw", cycle_beats=1.0), 128.0)
    curved = _run([curve] * 4, wave(shape="saw", cycle_beats=1.0), 128.0)
    assert linear["status"]["flash_limit_multiplier"] == 4
    assert curved["status"]["flash_limit_multiplier"] == 8   # the curve is steeper than linear somewhere
    assert linear["status"]["flash_limit_curves"] == []
    assert curved["status"]["flash_limit_curves"] == [{"square": "Square law", "s_curve": "S-curve",
                                                        "inverse_square": "Inverse square"}[curve]]


@pytest.mark.parametrize("curve", CURVED)
def test_without_the_curve_aware_fit_the_stage_cuts_the_wave(curve, monkeypatch):
    # The control: the pre-D9b fit (linear: a 1-beat ramp runs every 2 beats at
    # 128 BPM) on curved fixtures is limited by the stage...
    blind = _run([curve] * 4, wave(shape="ramp", cycle_beats=1.0), 128.0,
                 fit_curves=False, monkeypatch=monkeypatch)
    assert blind["status"]["flash_limit_multiplier"] == 2
    assert blind["limited"] > 0 and blind["mismatch"] > 0
    # ...and the curve-aware fit takes the next length on the grid, which passes.
    monkeypatch.undo()
    aware = _run([curve] * 4, wave(shape="ramp", cycle_beats=1.0), 128.0)
    assert aware["status"]["flash_limit_multiplier"] == 4
    assert aware["limited"] == 0 and aware["mismatch"] == 0


@pytest.mark.parametrize("master", [0.75, 0.5])
def test_a_curved_wave_still_passes_with_the_master_down(master):
    out = _run(["s_curve"] * 4, wave(shape="sine", cycle_beats=1.0, floor=0.4), 96.0, master=master)
    assert out["limited"] == 0
    assert out["dark_lit"] == 0


# --- chases ---------------------------------------------------------------------


@pytest.mark.parametrize("curve", CURVED)
def test_a_fitted_faded_chase_on_a_curve_passes_the_stage_unslowed(curve):
    out = _run([curve] * 4, chase(fade=1.0, speed_beats=1.0), 128.0)
    assert out["curved_slots"] == 4
    assert out["limited"] == 0
    assert out["mismatch"] == 0
    assert out["dark"] > 0 and out["dark_lit"] == 0
    assert out["status"]["flash_limit_multiplier"] > 1


@pytest.mark.parametrize("curve", CURVED)
def test_without_the_curve_aware_fit_the_stage_cuts_the_faded_chase(curve, monkeypatch):
    blind = _run([curve] * 4, chase(fade=1.0, speed_beats=0.5), 128.0,
                 fit_curves=False, monkeypatch=monkeypatch)
    assert blind["status"]["flash_limit_multiplier"] == 1
    assert blind["limited"] > 0
    monkeypatch.undo()
    aware = _run([curve] * 4, chase(fade=1.0, speed_beats=0.5), 128.0)
    assert aware["status"]["flash_limit_multiplier"] == 8
    assert aware["limited"] == 0 and aware["mismatch"] == 0 and aware["dark_lit"] == 0


def test_a_curved_faded_chase_names_the_curve_only_when_it_forced_the_fit():
    curved = _run(["s_curve"] * 4, chase(fade=0.5, speed_beats=1.0), 128.0)
    assert curved["limited"] == 0
    assert curved["status"]["flash_limit_multiplier"] == 8
    assert curved["status"]["flash_limit_curves"] == ["S-curve"]
    # Square law is gentle at the bottom, where this fade starts: no slowing, no note.
    square = _run(["square"] * 4, chase(fade=0.5, speed_beats=1.0), 128.0)
    assert square["status"]["flash_limit_multiplier"] == 1
    assert square["status"]["flash_limit_curves"] == []
    assert square["limited"] == 0


@pytest.mark.parametrize("curve", CURVED)
def test_a_snap_chase_on_a_curve_fits_as_on_linear(curve):
    # 0 and full are fixed points of every curve: a snap step is the same flash.
    # (128 BPM, well clear of the ~103 BPM line: the engine's beat clock takes
    # in real time, so a tempo near a line can read either side under load.)
    out = _run([curve] * 4, chase(speed_beats=0.25), 128.0)
    assert out["status"]["flash_limit_multiplier"] == 2
    for curves in ({f: curve for f in "abcd"}, None):
        assert ChasePattern(list("abcd")).fit_multiplier(0.25, 96.0, 2, 1.1, curves=curves) == 1
    assert out["status"]["flash_limit_curves"] == []
    assert out["limited"] == 0 and out["mismatch"] == 0 and out["dark_lit"] == 0


# --- the bump -------------------------------------------------------------------


@pytest.mark.parametrize("curve", CURVED)
@pytest.mark.parametrize("effect", ["beat_bump", "odd_even"])
def test_a_bump_on_a_curve_passes_the_stage_unslowed(curve, effect):
    # A bump is a one-frame snap and a decay: one flash on any curve.
    linear = _run(["linear"] * 4, BumpSettings(effect=effect), 128.0)
    out = _run([curve] * 4, BumpSettings(effect=effect), 128.0)
    assert out["status"]["stride_beats"] == linear["status"]["stride_beats"] == 2
    assert out["status"]["hits"] == linear["status"]["hits"] > 0
    assert out["limited"] == 0 and out["mismatch"] == 0
    assert out["dark"] > 0 and out["dark_lit"] == 0
    peaks = [frame[8 * 3] for frame in out["frames"]]
    assert 255 in peaks  # the snap arrives at full


# --- mixed groups ---------------------------------------------------------------


def test_a_mixed_group_fits_to_its_strictest_curve():
    order = list("abcd")
    for shape in ("sine", "saw", "ramp"):
        for bpm in (96.0, 128.0, 174.0):
            def fit(curves):
                return WavePattern(order, shape=shape).fit_multiplier(1.0, bpm, 2, 1.1, 1.0, 0.0, 4, curves=curves)
            each = [fit({f: c for f in order}) for c in CURVED] + [fit(None)]
            mixed = fit({"a": "square", "b": "s_curve", "c": "inverse_square"})  # d linear
            assert mixed == max(each), (shape, bpm)
    for fade, speed in ((0.5, 1.0), (1.0, 1.0), (1.0, 0.5)):
        def chase_fit(curves):
            return ChasePattern(order, fade=fade).fit_multiplier(speed, 128.0, 2, 1.1, 1.0, 0.0, 4, curves=curves)
        mixed = chase_fit({"a": "square", "b": "s_curve"})
        assert mixed >= max(chase_fit({f: "square" for f in order}), chase_fit({f: "s_curve" for f in order}))


def test_a_mixed_group_passes_the_stage_unslowed():
    curves = ["square", "s_curve", "linear", "inverse_square"]
    for settings, bpm in ((wave(shape="saw", cycle_beats=1.0), 128.0), (chase(fade=1.0, speed_beats=1.0), 128.0)):
        out = _run(curves, settings, bpm)
        assert out["curved_slots"] == 3
        assert out["limited"] == 0 and out["mismatch"] == 0 and out["dark_lit"] == 0


# --- linear is unchanged --------------------------------------------------------


def test_linear_and_raw_curves_take_the_old_path():
    assert fixture_curves(list("ab"), {"a": "linear", "b": "none"}) is None
    assert fixture_curves(list("ab"), {}) is None
    assert fixture_curves(list("ab"), None) is None
    assert fixture_curves(list("ab"), {"a": "square"}) == ("square", None)
    assert fixture_curves(list("ab"), ALL_LINEAR) == (None, None)
    order = list("abcd")
    lin = {f: "linear" for f in order}
    for shape in ("sine", "saw", "ramp", "square", "pulse"):
        for bpm in (96.0, 128.0, 174.0):
            p = WavePattern(order, shape=shape)
            assert p.fit_multiplier(1.0, bpm, 2, 1.1, curves=lin) == p.fit_multiplier(1.0, bpm, 2, 1.1)
    for fade in (0.0, 0.5, 1.0):
        p = ChasePattern(order, fade=fade)
        assert p.fit_multiplier(0.5, 128.0, 2, 1.1, curves=lin) == p.fit_multiplier(0.5, 128.0, 2, 1.1)


@pytest.mark.parametrize("settings", [
    wave(shape="saw", cycle_beats=1.0), wave(shape="sine", cycle_beats=0.5, spread_deg=720),
    chase(fade=0.5, speed_beats=0.5), chase(speed_beats=0.25, width=2), BumpSettings(effect="odd_even"),
])
def test_linear_fixtures_send_exactly_the_frames_they_sent_before(settings):
    # On one deterministic beat clock: a group whose curves are linear or raw
    # renders exactly the levels of a group given no curves at all (the fit as
    # before D9b), every frame, across tempo changes that make the fit refit.
    def frames(curves):
        fx = GroupDimmerEffects()
        fx.start("g", IDS, settings)
        out, beats = [], 0.3
        for i in range(int(12 * FPS)):
            t = i * DT
            bpm = 96.0 if t < 4.0 else (128.0 if t < 8.0 else 174.0)
            if i:
                beats += DT * bpm / 60.0
            beat = BeatInput(audio_beats=beats, bar_offset=1, bpm=bpm, flash_hz=3.0, rig_size=4, curves=curves)
            out.append(fx.render(beat, t))
        return out, fx.status()["effects"][0]

    before, _ = frames({})
    for curves in ({f: "linear" for f in IDS}, {f: "none" for f in IDS}):
        now, status = frames(curves)
        assert now == before
        assert status.get("flash_limit_curves", []) == []
    assert any(v == 0.0 for levels in before for v in levels.values())  # off is exactly 0.0


def test_a_linear_rig_gives_the_fit_no_curves():
    out = _run(["linear", "none", "linear", "linear"], wave(shape="saw", cycle_beats=1.0), 128.0, seconds=2.0)
    assert out["curved_slots"] == 0
    assert out["status"]["flash_limit_multiplier"] == 4
    assert out["status"]["flash_limit_curves"] == []


def test_a_wave_linked_to_the_movement_fits_its_lap_to_the_curve_too():
    # D10's own fit (`_link_multiplier`) takes the curves as well.
    from app.services.effects import live_looks as LL
    from app.services.effects import movement_link as ML

    class _F:
        def __init__(self, fid, x):
            self.id, self.x, self.y, self.z = fid, x, 6.0, 0.0

    ids = ["k", "b", "x", "a", "q"]
    rig = LL.build_rig([_F(fid, -4.0 + 2.0 * i) for i, fid in enumerate(ids)])
    movement = ML.wave_of("columns_tilt_ripple", rig.heads, LL.SECTION_MOTION["verse"], 1.0)

    def run(curves):
        fx = GroupDimmerEffects()
        fx.start("g", ids, BumpSettings(effect="wave", shape="ramp", link=True, link_laps=4))
        beats, levels = 0.0, []
        for i in range(int(4 * FPS)):
            beats += 128.0 / 60.0 * DT
            beat = BeatInput(audio_beats=beats, bpm=128.0, flash_hz=2.0, rig_size=len(ids),
                             movement=movement, movement_live=True, curves=curves)
            levels.append(fx.render(beat, i * DT))
        return fx._groups["g"].link.multiplier, fx.status()["effects"][0], levels

    linear, linear_status, _ = run({})
    curved, curved_status, levels = run({fid: "square" for fid in ids})
    assert linear is not None and curved is not None
    assert curved >= linear
    if curved > linear:
        assert curved_status["flash_limit_curves"] == ["Square law"]
    assert linear_status["flash_limit_curves"] == []
    assert any(v == 0.0 for frame in levels for v in frame.values())


def test_200_curved_fixtures_refit_in_well_under_50_ms():
    import time

    ids = [f"rf{i}" for i in range(200)]
    curves = {fid: ("s_curve" if i % 2 else "square") for i, fid in enumerate(ids)}
    for settings in (chase(width=3, fade=0.5, blocks=2, wings=2, speed_beats=0.5, phase_deg=45),
                     wave(shape="sine", cycle_beats=1.0, spread_deg=720, blocks=2, wings=2)):
        fx = GroupDimmerEffects()
        fx.start("g", ids, settings)
        worst, beats = 0.0, 0.3
        for i in range(int(3 * FPS)):
            bpm = 128.0 if i < 90 else 140.0   # a tempo change: a second refit
            beats += DT * bpm / 60.0
            beat = BeatInput(audio_beats=beats, bar_offset=1, bpm=bpm, flash_hz=2.0, rig_size=200, curves=curves)
            start = time.perf_counter()
            fx.render(beat, i * DT)
            worst = max(worst, time.perf_counter() - start)
        assert worst < 0.050, (settings.effect, worst)


def test_master_scales_are_checked_only_where_a_lower_master_can_be_steeper():
    from app.services.effects.dimmer_curve_fit import scales_for
    assert scales_for(None) == (1.0,) and scales_for("square") == (1.0,)
    assert scales_for("s_curve") == FIT_SCALES and scales_for("inverse_square") == FIT_SCALES
