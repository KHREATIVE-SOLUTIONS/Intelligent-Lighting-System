"""D4 dimmer waveforms: shapes on the beat, exact black at the bottom, phase spread in selection
order, phase continuity across a BPM change, the output stage's flash limit, speed."""

import math
import time

import pytest

from app.services.effects import effects_engine as effects_engine_module
from app.services.effects.dimmer_wave import SHAPES, WavePattern, shape_value
from app.services.effects.effects_engine import EffectsEngine
from app.services.effects.fixture_groups import Fixture, FixtureGroupManager
from app.services.effects.group_dimmer import BeatInput, BumpSettings, GroupDimmerEffects

FPS = 60.0
DT = 1.0 / FPS


def wave(**kw):
    kw.setdefault("effect", "wave")
    return BumpSettings(**kw)


def drive(fx, seconds, bpm, *, beats=0.3, flash_hz=2.0, rig_size=0, t0=0.0, offset=1):
    """Frame by frame on an integrating beat clock, as the engine's: beats += dt x bpm / 60.

    `bpm` may be a function of time. Returns [(t, beats, levels)] and the final beat count.
    The bar starts on beat 1 (`offset`), so a wave started at 0.3 begins its
    first cycle there, on the downbeat (D6).
    """
    frames = []
    for i in range(int(round(seconds * FPS))):
        t = t0 + i * DT
        tempo = bpm(t) if callable(bpm) else bpm
        if i:
            beats += DT * tempo / 60.0
        beat = BeatInput(audio_beats=beats, bar_offset=offset, bpm=tempo, flash_hz=flash_hz, rig_size=rig_size)
        frames.append((t, beats, fx.render(beat, t)))
    return frames, beats


def cycles_of(frames, fid, offset_beats, cycle_beats):
    """One fixture's levels grouped by the cycle they fall in: {cycle: [levels]}."""
    out = {}
    for _, beats, levels in frames:
        u = (beats - 1.0 - offset_beats) / cycle_beats  # the run starts on beat 1
        if u >= 0:
            out.setdefault(int(math.floor(u + 1e-9)), []).append(levels[fid])
    return out


# --- shapes on the beat ---------------------------------------------------------


@pytest.mark.parametrize("shape", SHAPES)
def test_each_shape_moves_every_fixture_across_the_beats(shape):
    fx = GroupDimmerEffects()
    order = list("abcd")
    # 60 BPM, 4 beats a cycle: slow enough that no shape needs the flash fit.
    fx.start("g", order, wave(shape=shape, cycle_beats=4))
    frames, _ = drive(fx, 14.0, bpm=60)
    assert fx.status()["effects"][0]["flash_limit_multiplier"] == 1
    pattern = fx._groups["g"].wave.pattern
    for fid, offset in zip(order, pattern.offsets):
        seen = [lv[fid] for _, b, lv in frames if b >= 1.0 + 4 * offset]
        # The very top of a ramp or saw is an instant no frame need land on.
        assert max(seen) >= 0.98 and min(seen) == 0.0
        # On the beats themselves the fixture is not stuck at one level.
        on_beats = {}
        for _, beats, levels in frames:
            on_beats.setdefault(int(beats), levels[fid])
        assert len({round(v, 3) for v in on_beats.values()}) >= 2
    # Each frame is the shape at the clock's cycle position (bottom-crossing frames read 0).
    x_prev = None
    for _, beats, levels in frames:
        x = (beats - 1.0) / 4.0  # cycles since the first whole beat
        if x >= 0:
            for fid, offset in zip(order, pattern.offsets):
                u = x - offset
                if u < 0:
                    continue
                expected = shape_value(shape, u % 1.0, pattern.duty)
                if shape in ("sine", "saw", "ramp") and x_prev is not None and \
                        math.floor(u + 1e-9) > math.floor(x_prev - offset + 1e-9):
                    expected = 0.0
                assert levels[fid] == pytest.approx(expected, abs=1.0 / 255.0)
        x_prev = x


def test_square_and_pulse_open_on_the_beat():
    for shape, duty, lit_beats in (("square", 0.25, 2), ("pulse", 0.25, 1)):
        fx = GroupDimmerEffects()
        fx.start("g", ["a"], wave(shape=shape, duty=duty, cycle_beats=4))
        frames, _ = drive(fx, 10.0, bpm=60)
        for _, beats, levels in frames:
            if beats < 1.0 - 1e-6:
                assert levels["a"] == 0.0  # dark until the first whole beat
                continue
            in_cycle = (beats - 1.0) % 4.0
            if 1e-6 < in_cycle < lit_beats - 1e-6:
                assert levels["a"] == 1.0
            elif lit_beats + 1e-6 < in_cycle < 4.0 - 1e-6:
                assert levels["a"] == 0.0


def test_saw_is_a_triangle_and_ramp_rises_then_drops():
    assert [shape_value("saw", p) for p in (0.0, 0.25, 0.5, 0.75)] == [0.0, 0.5, 1.0, 0.5]
    assert [shape_value("ramp", p) for p in (0.0, 0.25, 0.5, 0.75)] == [0.0, 0.25, 0.5, 0.75]
    assert shape_value("sine", 0.5) == 1.0 and shape_value("sine", 0.0) == 0.0


# --- full black ------------------------------------------------------------------


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("direction", ["forward", "bounce"])
def test_each_shape_reaches_exactly_zero_at_its_bottom_on_every_cycle(shape, direction):
    fx = GroupDimmerEffects()
    order = list("abcde")
    fx.start("g", order, wave(shape=shape, cycle_beats=2, direction=direction))
    frames, _ = drive(fx, 24.0, bpm=60)  # a 2 s cycle, 60 frames a second
    run = fx._groups["g"].wave
    cycle = 2.0 * run.multiplier
    every = 2 if (direction == "bounce" and shape == "ramp") else 1
    for fid, offset in zip(order, run.pattern.offsets):
        by_cycle = cycles_of(frames, fid, offset * cycle, cycle * every)
        complete = [levels for k, levels in sorted(by_cycle.items())][1:-1]
        assert len(complete) >= 3
        for levels in complete:
            assert min(levels) == 0.0 and type(min(levels)) is float  # exactly 0, not 1e-5
        if shape in ("square", "pulse"):
            # The off part is exactly 0: two values only.
            assert {v for _, _, lv in frames for v in [lv[fid]]} <= {0.0, 1.0}


def test_near_zero_is_written_as_zero_and_low_is_kept():
    pattern = WavePattern(["a"], shape="sine")
    # A sine one-hundredth of a cycle from the bottom is under half a DMX step: exactly 0.
    assert pattern.levels(0.003)["a"] == 0.0
    assert pattern.levels(0.25)["a"] == pytest.approx(0.5)
    # With a raised low, the bottom is exactly low.
    assert pattern.levels(1.0, 0.98, high=0.9, low=0.2)["a"] == 0.2


# --- order ----------------------------------------------------------------------


def test_phase_spread_follows_the_selection_order_not_the_ids():
    fx = GroupDimmerEffects()
    fx.start("g", [7, 2, 9, 4], wave(shape="sine", cycle_beats=4))
    status = fx.status()["effects"][0]
    assert status["slots"] == [["7"], ["2"], ["9"], ["4"]]
    assert status["slot_phase_deg"] == [0.0, 90.0, 180.0, 270.0]
    frames, _ = drive(fx, 14.0, bpm=60)
    # Each fixture peaks a quarter cycle (one beat) after the one selected before it.
    peaks = {}
    for _, beats, levels in frames:
        for fid, level in levels.items():
            if level == 1.0 and fid not in peaks:
                peaks[fid] = beats
    assert sorted(peaks, key=peaks.get) == [7, 2, 9, 4]
    gaps = [peaks[b] - peaks[a] for a, b in zip([7, 2, 9], [2, 9, 4])]
    assert gaps == [pytest.approx(1.0, abs=0.05)] * 3


def test_reverse_order_mode_and_reverse_direction_run_the_selection_backwards():
    for settings in (wave(order_mode="reverse"), wave(direction="reverse")):
        fx = GroupDimmerEffects()
        fx.start("g", [7, 2, 9, 4], settings)
        offsets = dict(zip(fx._groups["g"].wave.pattern.ids, fx._groups["g"].wave.pattern.offsets))
        assert sorted(offsets, key=offsets.get) == [4, 9, 2, 7]


def test_blocks_wings_and_groups_shape_the_spread():
    blocks = WavePattern([1, 2, 3, 4, 5, 6], blocks=2)
    assert blocks.slots == [(1, 2), (3, 4), (5, 6)]
    assert blocks.slot_phase_deg() == [0.0, 120.0, 240.0]
    wings = WavePattern([8, 3, 5, 1, 7, 2, 6, 4], wings=2)
    assert wings.slots == [(8, 4), (3, 6), (5, 2), (1, 7)]  # both ends lead, as the chase
    # Groups 2: every second slot in step, the spread shared by two.
    groups = WavePattern(list("abcd"), groups=2)
    assert groups.slot_phase_deg() == [0.0, 180.0, 0.0, 180.0]
    # Spread 0: all in step; above 360 the wave rolls more than once.
    assert WavePattern(list("abcd"), spread_deg=0).slot_phase_deg() == [0.0] * 4
    assert WavePattern(list("abcd"), spread_deg=720).slot_phase_deg() == [0.0, 180.0, 360.0, 540.0]


def test_bounce_runs_out_and_back_with_no_snap():
    pattern = WavePattern(["a"], shape="ramp", direction="bounce")
    xs = [i / 100.0 for i in range(401)]
    values = [pattern.value(x) for x in xs]
    assert max(abs(b - a) for a, b in zip(values, values[1:])) < 0.011  # continuous at the turns
    assert pattern.value(1.0) == 1.0 and pattern.value(2.0) == 0.0


# --- the beat clock ----------------------------------------------------------------


def test_phase_is_continuous_across_a_bpm_change():
    fx = GroupDimmerEffects()
    order = list("abcd")
    fx.start("g", order, wave(shape="sine", cycle_beats=8, spread_deg=360))
    tempo = lambda t: 100.0 if t < 5.0 else 125.0  # noqa: E731
    beats, rows = 0.3, []
    for i in range(int(12 * FPS)):
        t = i * DT
        if i:
            beats += DT * tempo(t) / 60.0
        levels = fx.render(BeatInput(audio_beats=beats, bar_offset=1, bpm=tempo(t)), t)
        rows.append((t, fx._groups["g"].wave.x, beats, levels))
    assert fx._groups["g"].wave.multiplier == 1
    real = [r for r in rows if r[1] is not None and r[1] >= 0]
    # The cycle position is the beat clock's, locked to it through the change: no jump.
    for _, x, b, _ in real:
        assert x == pytest.approx((b - 1.0) / 8.0, abs=1e-9)
    deltas = [b[1] - a[1] for a, b in zip(real, real[1:])]
    assert all(0.0 <= d < 0.01 for d in deltas)
    # Around the change every fixture's level moves by a frame's worth, never more.
    near = [r for r in real if 4.5 < r[0] < 5.5]
    for fid in order:
        steps = [abs(b[3][fid] - a[3][fid]) for a, b in zip(near, near[1:])]
        assert max(steps) < 0.02


def test_the_first_cycle_starts_on_a_beat_and_a_clock_reset_holds_in_place():
    fx = GroupDimmerEffects()
    fx.start("g", ["a"], wave(shape="ramp", cycle_beats=8))
    frames, _ = drive(fx, 2.0, bpm=120, beats=3.4)
    for _, beats, levels in frames:
        if beats < 4.0 - 1e-6:
            assert levels["a"] == 0.0  # dark until the first whole beat
    held = fx._groups["g"].wave.x
    before = frames[-1][2]["a"]
    # The clock goes back: the wave freezes where it was (a ramp parked at the
    # end of its cycle would snap up to full), then starts the next cycle on a beat.
    after, _ = drive(fx, 0.3, bpm=120, beats=0.2, t0=3.0)
    assert after[0][2]["a"] == before and fx._groups["g"].wave.x == held
    assert all(lv["a"] <= before for _, _, lv in after)


def test_reconfiguring_a_running_wave_keeps_the_cycle_count():
    fx = GroupDimmerEffects()
    fx.start("g", list("abcd"), wave(shape="sine", cycle_beats=4))
    _, beats = drive(fx, 6.0, bpm=60)
    x_before = fx._groups["g"].wave.x
    fx.start("g", list("abcd"), wave(shape="saw", cycle_beats=4, spread_deg=180))
    assert fx._groups["g"].wave.pending is not None
    frames, end = drive(fx, 6.0, bpm=60, beats=beats, t0=6.0)
    run = fx._groups["g"].wave
    assert run.pending is None and run.pattern.shape == "saw"
    # Counted on through the change, no restart: still one cycle per 4 beats from beat 1.
    assert run.multiplier == 1 and x_before > 1.0
    assert run.x == pytest.approx((end - 1.0) / 4.0, abs=1e-9)
    fx.start("g", list("abcd"), BumpSettings(effect="chase"))
    assert fx._groups["g"].wave is None and fx._groups["g"].chase is not None


def test_unknown_shape_speed_and_direction_are_refused():
    with pytest.raises(ValueError):
        wave(shape="zigzag").cleaned()
    with pytest.raises(ValueError):
        wave(cycle_beats=3).cleaned()  # never a free rate
    with pytest.raises(ValueError):
        wave(direction="centre_out").cleaned()
    clean = wave(shape="triangle", cycle_beats="1/4", spread_deg=-5, duty=2).cleaned()
    assert clean.shape == "saw" and clean.cycle_beats == 0.25 and clean.spread_deg == 0.0 and clean.duty == 0.95
    assert wave(cycle_beats=8).cleaned().cycle_beats == 8.0


# --- the flash limit -----------------------------------------------------------------


def test_a_gentle_smooth_wave_needs_no_flash_budget_at_all():
    # A full sine over 8 beats at 100 BPM never climbs 0.18 in 100 ms: it runs
    # as set even with no flash budget, while a square of the same rate is held dark.
    smooth = WavePattern(list("abcd"), shape="sine")
    assert smooth.fit_multiplier(8.0, 100.0, 0, 1.1) == 1
    assert WavePattern(list("abcd"), shape="square").fit_multiplier(8.0, 100.0, 0, 1.1) is None
    # A half-depth sine is gentle at twice the rate.
    assert smooth.fit_multiplier(2.0, 120.0, 2, 1.1, high=0.15) == 1


def test_square_and_pulse_double_on_the_beat_like_the_chase():
    fx = GroupDimmerEffects()
    fx.start("g", list("abcd"), wave(shape="pulse", cycle_beats=0.25))
    frames, _ = drive(fx, 6.0, bpm=128)
    run = fx._groups["g"].wave
    assert run.multiplier == 8 and run.clock.step_len == 2.0
    # Every rise of fixture a starts on its own grid of whole beats.
    starts = [b for (_, _, a), (_, b, lv) in zip(frames, frames[1:]) if lv["a"] == 1.0 and a["a"] == 0.0]
    assert starts
    for b in starts:
        assert (b - 1.0) % 2.0 < 128.0 / 60.0 * DT + 1e-6


def _rig(n):
    manager = FixtureGroupManager()
    manager.add_fixtures([
        Fixture(id=f"rf{i}", name=f"Par {i}", dmx_address=1 + 8 * i, x=float(i), z=1.0,
                fixture_type="wash", pan_range=0.0, tilt_range=0.0,
                channels={"dimmer": 0, "red": 1, "green": 2, "blue": 3})
        for i in range(n)
    ])
    return manager


class _StoppedWallClock:
    """`time` for the engine with `monotonic` stopped.

    The engine's beat clock dates each audio block at `self.time` plus the
    real time since the last frame, which is right for a live feed and wrong
    for frames stepped by hand: there it is how slow the test machine is. On a
    loaded run that moved a "112 BPM" wave past 114.8 BPM, where a 4-beat sine
    no longer fits the flash budget, so the result depended on the machine.
    """

    def __getattr__(self, name):
        return getattr(time, name)

    @staticmethod
    def monotonic():
        return 0.0


def _through_the_stage(n, settings, bpm, seconds=12.0, fit=True, monkeypatch=None):
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(effects_engine_module, "time", _StoppedWallClock())
        return _through_the_stage_at(n, settings, bpm, seconds, fit, monkeypatch)


def _through_the_stage_at(n, settings, bpm, seconds, fit, monkeypatch):
    from app.services.dmx.output_stage import OutputStage

    if not fit:
        monkeypatch.setattr(WavePattern, "fit_multiplier", lambda self, *a, **k: 1)
    engine = EffectsEngine()
    engine.set_fixture_manager(_rig(n))
    stage = OutputStage()
    engine.attach_output_stage(stage)
    sent = {}
    engine.set_dmx_callback(lambda u, frame: sent.__setitem__(u, list(frame)))
    selection = [f"rf{i}" for i in range(n)][::-1]
    engine.group_dimmers.start("g", selection, settings)
    # The tempo is the test's, every frame: the beat clock, fed a flat energy,
    # otherwise trims it a few BPM away from the one named.
    seen_bpm = []
    real_beat = engine.group_dimmer_beat

    def beat_as_seen():
        beat = real_beat()
        seen_bpm.append(beat.bpm)
        return beat

    engine.group_dimmer_beat = beat_as_seen
    changed, zeros, cycles_zero = 0, 0, {fid: 0 for fid in selection}
    lit = {fid: False for fid in selection}
    for i in range(int(seconds * FPS)):
        engine.update_audio(energy=0.6, bass=0.5, bpm=bpm)
        engine._clock_period = 60.0 / bpm
        engine.update(DT)
        out = stage.process({0: sent[0]}, now=i * DT)[0]
        for fid in selection:
            slot = 8 * int(fid[2:])  # the dimmer byte, 0-based
            changed += out[slot] != sent[0][slot]
            level = engine.fixtures.fixtures[fid].dimmer
            if level == 0.0:
                zeros += 1
                assert out[slot] == 0  # black is byte 0 on the wire
                if lit[fid]:
                    cycles_zero[fid] += 1  # back to exactly 0 after being lit
                lit[fid] = False
            elif level > 0.5:
                lit[fid] = True
    assert seen_bpm and max(abs(b - bpm) for b in seen_bpm) < 0.5  # the wave ran at the tempo named
    return engine, stage, changed, zeros, cycles_zero


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("bpm", [96.0, 128.0, 174.0])
@pytest.mark.parametrize("cycle_beats, spread", [(0.25, 360.0), (1.0, 0.0), (4.0, 360.0)])
def test_a_fitted_wave_passes_the_output_stage_untouched(shape, bpm, cycle_beats, spread):
    engine, stage, changed, zeros, cycles_zero = _through_the_stage(
        4, wave(shape=shape, cycle_beats=cycle_beats, spread_deg=spread), bpm)
    assert stage.limited_frames == 0 and changed == 0  # never slowed or softened, byte for byte
    assert zeros > 0 and all(n >= 1 for n in cycles_zero.values())  # and every fixture hits byte 0


def test_without_the_fit_the_stage_softens_a_fast_sine(monkeypatch):
    # What the fit saves: a full sine once a beat at 128 BPM climbs 0.6 of full in 100 ms.
    _, stage, changed, _, _ = _through_the_stage(4, wave(shape="sine", cycle_beats=1.0), 128.0,
                                                 fit=False, monkeypatch=monkeypatch)
    assert stage.limited_frames > 0 and changed > 0


def test_a_slow_sine_is_never_slowed():
    # 4 beats at 112 BPM (2.1 s) is past the stage's line for a full sine: x1, untouched.
    engine, stage, changed, _, _ = _through_the_stage(4, wave(shape="sine", cycle_beats=4.0), 112.0)
    assert engine.group_dimmers.status()["effects"][0]["flash_limit_multiplier"] == 1
    assert stage.limited_frames == 0 and changed == 0


# --- speed -------------------------------------------------------------------------


def test_200_fixtures_per_frame_is_well_under_50_ms():
    fx = GroupDimmerEffects()
    ids = [f"rf{i}" for i in range(200)]
    fx.start("g", ids, wave(shape="sine", cycle_beats=1.0, spread_deg=720, blocks=2, wings=2, groups=0))
    worst = 0.0
    for i in range(600):
        t = i * DT
        beat = BeatInput(audio_beats=t * 2.0, bpm=120.0, rig_size=200)
        t0 = time.perf_counter()
        levels = fx.render(beat, t)
        if i:  # the first frame builds the flash fit once
            worst = max(worst, time.perf_counter() - t0)
        assert len(levels) == 200
    assert worst < 0.050
    # Building the fit once, the first frame included, is also inside a frame's budget.
    fx2 = GroupDimmerEffects()
    fx2.start("g", ids, wave(shape="square", cycle_beats=0.25, spread_deg=0))
    t0 = time.perf_counter()
    fx2.render(BeatInput(audio_beats=0.5, bpm=174.0, rig_size=200), 0.0)
    assert time.perf_counter() - t0 < 0.050
