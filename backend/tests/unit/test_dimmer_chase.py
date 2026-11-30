"""D3 intensity chase: directions on the beat, exact black, selection order, width/blocks/wings,
step continuity across a BPM change, the output stage's flash limit, speed."""

import math
import time

import pytest

from app.services.effects import dimmer_chase
from app.services.effects.dimmer_chase import ChasePattern, build_slots, head_sequence
from app.services.effects.effects_engine import EffectsEngine
from app.services.effects.fixture_groups import Fixture, FixtureGroupManager
from app.services.effects.group_dimmer import BeatInput, BumpSettings, GroupDimmerEffects

FPS = 60.0
DT = 1.0 / FPS


def chase(**kw):
    kw.setdefault("effect", "chase")
    return BumpSettings(**kw)


def drive(fx, seconds, bpm, *, beats=0.3, flash_hz=2.0, rig_size=0, t0=0.0, offset=1):
    """Frame by frame on an integrating beat clock, as the engine's: beats += dt x bpm / 60.

    `bpm` may be a function of time. Returns [(t, beats, levels)] and the final beat count.
    The bar starts on beat 1 (`offset`), so a chase started at 0.3 takes its
    first step there, on the downbeat (D6).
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


def on_beats(frames):
    """The first frame of each new beat: [(beat number, levels)]."""
    out, last = [], None
    for _, beats, levels in frames:
        index = int(math.floor(beats + 1e-9))
        if last is not None and index > last:
            out.append((index, levels))
        last = index
    return out


def lit(levels):
    return tuple(sorted(fid for fid, v in levels.items() if v == 1.0))


def lit_in_order(levels, order):
    return tuple(fid for fid in order if levels[fid] == 1.0)


# --- directions, on the beat --------------------------------------------------


@pytest.mark.parametrize("direction, expected", [
    ("forward", [("a",), ("b",), ("c",), ("d",), ("a",), ("b",)]),
    ("reverse", [("d",), ("c",), ("b",), ("a",), ("d",), ("c",)]),
    ("bounce", [("a",), ("b",), ("c",), ("d",), ("c",), ("b",), ("a",), ("b",)]),
    ("centre_out", [("b", "c"), ("a", "d"), ("b", "c"), ("a", "d")]),
])
def test_each_direction_steps_on_the_beat(direction, expected):
    fx = GroupDimmerEffects()
    fx.start("g", list("abcd"), chase(direction=direction))
    frames, _ = drive(fx, 8.0, bpm=90)  # one step a beat fits the 2 Hz budget at 90 BPM
    onsets = on_beats(frames)
    assert [lit(levels) for _, levels in onsets[:len(expected)]] == expected
    # The step changes on the beat frame itself: the frame before still shows the last step.
    by_time = {t: levels for t, _, levels in frames}
    times = [t for t, _, _ in frames]
    for beat_no, levels in onsets[1:6]:
        i = next(i for i, (_, b, lv) in enumerate(frames) if lv is levels)
        assert lit(by_time[times[i - 1]]) != lit(levels)


def test_random_direction_is_a_repeatable_seeded_order():
    def sequence(seed):
        fx = GroupDimmerEffects()
        fx.start("g", list("abcdef"), chase(direction="random", seed=seed))
        frames, _ = drive(fx, 10.0, bpm=90)
        return [lit(levels) for _, levels in on_beats(frames)[:12]]

    first = sequence(7)
    assert first == sequence(7)  # the same seed is the same chase
    lap = first[:6]
    assert sorted(f for (f,) in lap) == list("abcdef")  # every fixture once per lap
    assert first[6:12] == lap  # and the lap repeats
    assert lap != [(f,) for f in "abcdef"]  # not just forward


def test_head_sequence_shapes():
    assert head_sequence("bounce", 1) == [(0,)]
    assert head_sequence("bounce", 2) == [(0,), (1,)]
    assert head_sequence("centre_out", 5) == [(2,), (1, 3), (0, 4)]
    assert head_sequence("random", 5, seed=3) == head_sequence("random", 5, seed=3)


# --- exact black --------------------------------------------------------------


def test_fixtures_outside_the_window_read_exactly_zero():
    fx = GroupDimmerEffects()
    fx.start("g", list("abcdef"), chase())
    frames, _ = drive(fx, 6.0, bpm=100)
    started = False
    for _, _, levels in frames:
        on = [v for v in levels.values() if v != 0.0]
        started = started or bool(on)
        assert all(type(v) is float for v in levels.values())
        if started:
            assert on == [1.0]  # one at full, the other five exactly 0.0
            assert sum(1 for v in levels.values() if v == 0.0) == 5


def test_with_fade_fixtures_reach_exactly_zero_after_the_fade_window():
    pattern = ChasePattern(list("abcd"), fade=0.4)
    # Step 1, a quarter of the way in: b fading up, a fading down, c and d black.
    mid = pattern.levels(1.2)
    assert 0.0 < mid["a"] < 1.0 and 0.0 < mid["b"] < 1.0
    assert mid["a"] + mid["b"] == pytest.approx(1.0)  # a crossfade
    assert mid["c"] == 0.0 and mid["d"] == 0.0
    # From the end of the fade window on, a is exactly 0 and b exactly full.
    for x in (1.4, 1.41, 1.7, 1.999):
        levels = pattern.levels(x)
        assert levels["a"] == 0.0 and type(levels["a"]) is float
        assert levels["b"] == 1.0
    # Driven: past each step's fade window every unlit fixture is exactly 0.
    fx = GroupDimmerEffects()
    fx.start("g", list("abcd"), chase(fade=0.5))
    frames, _ = drive(fx, 6.0, bpm=90)
    for _, beats, levels in frames:
        if beats >= 1.0 and (beats % 1.0) >= 0.5 + 1e-6:
            assert sorted(levels.values()) == [0.0, 0.0, 0.0, 1.0]


def test_the_first_step_lands_on_a_beat_and_the_group_is_black_before_it():
    fx = GroupDimmerEffects()
    fx.start("g", list("abc"), chase())
    frames, _ = drive(fx, 2.0, bpm=120, beats=3.4, offset=0)  # beat 4 is a downbeat
    for _, beats, levels in frames:
        if beats < 4.0 - 1e-6:
            assert set(levels.values()) == {0.0}
        elif beats < 5.0 - 1e-6:
            assert lit(levels) == ("a",)


# --- order ---------------------------------------------------------------------


def test_chase_follows_the_selection_not_the_ids():
    fx = GroupDimmerEffects()
    fx.start("g", [7, 2, 9, 4], chase())
    frames, _ = drive(fx, 6.0, bpm=90)
    assert [lit(lv) for _, lv in on_beats(frames)[:5]] == [(7,), (2,), (9,), (4,), (7,)]
    assert fx.status()["effects"][0]["slots"] == [["7"], ["2"], ["9"], ["4"]]


def test_reverse_order_mode_reverses_the_selection_not_the_ids():
    fx = GroupDimmerEffects()
    fx.start("g", [7, 2, 9, 4], chase(order_mode="reverse"))
    frames, _ = drive(fx, 5.0, bpm=90)
    assert [lit(lv) for _, lv in on_beats(frames)[:4]] == [(4,), (9,), (2,), (7,)]


# --- width, blocks, wings -----------------------------------------------------


def test_width_two_keeps_two_neighbours_on():
    fx = GroupDimmerEffects()
    order = list("abcde")
    fx.start("g", order, chase(width=2))
    frames, _ = drive(fx, 8.0, bpm=90)
    seen = [lit_in_order(lv, order) for _, lv in on_beats(frames)[:7]]
    # The first step has only one head behind it yet.
    assert seen == [("a",), ("a", "b"), ("b", "c"), ("c", "d"), ("d", "e"), ("a", "e"), ("a", "b")]


def test_blocks_two_moves_adjacent_pairs_as_one_step():
    assert build_slots(list("abcdef"), blocks=2) == [("a", "b"), ("c", "d"), ("e", "f")]
    fx = GroupDimmerEffects()
    fx.start("g", list("abcdef"), chase(blocks=2))
    frames, _ = drive(fx, 6.0, bpm=90)
    assert [lit(lv) for _, lv in on_beats(frames)[:4]] == [("a", "b"), ("c", "d"), ("e", "f"), ("a", "b")]


def test_wings_two_mirror_the_selection_and_run_together():
    order = [8, 3, 5, 1, 7, 2, 6, 4]
    assert build_slots(order, wings=2) == [(8, 4), (3, 6), (5, 2), (1, 7)]
    fx = GroupDimmerEffects()
    fx.start("g", order, chase(wings=2))
    frames, _ = drive(fx, 6.0, bpm=90)
    assert [lit(lv) for _, lv in on_beats(frames)[:5]] == [(4, 8), (3, 6), (2, 5), (1, 7), (4, 8)]


def test_blocks_and_wings_together_and_uneven_sizes():
    # Blocks first, then wings: (a b)(c d)(e f)(g h) mirrored into two wings.
    assert build_slots(list("abcdefgh"), blocks=2, wings=2) == [("a", "b", "g", "h"), ("c", "d", "e", "f")]
    # Five units in two wings: the first wing takes the spare one.
    assert build_slots(list("abcde"), wings=2) == [("a", "e"), ("b", "d"), ("c",)]
    # More wings or blocks than fixtures are clamped, never empty.
    assert build_slots(list("ab"), blocks=9, wings=9) == [("a", "b")]


def test_phase_delays_each_slot_but_not_the_first():
    pattern = ChasePattern(list("abc"), width=3, phase_deg=180.0)  # half a step per slot
    assert pattern.levels(0.0) == {"a": 1.0, "b": 0.0, "c": 0.0}
    assert pattern.levels(0.5)["b"] == 0.0  # b's first step starts at 0.5 + its own head
    assert pattern.levels(1.6) == {"a": 1.0, "b": 1.0, "c": 0.0}
    assert pattern.levels(3.1)["c"] == 1.0


# --- the beat clock ------------------------------------------------------------


def test_step_position_is_continuous_across_a_bpm_change():
    fx = GroupDimmerEffects()
    fx.start("g", list("abcdefgh"), chase())
    tempo = lambda t: 120.0 if t < 4.0 else 150.0  # noqa: E731
    beats, rows = 0.3, []
    for i in range(int(8 * FPS)):
        t = i * DT
        if i:
            beats += DT * tempo(t) / 60.0
        fx.render(BeatInput(audio_beats=beats, bar_offset=1, bpm=tempo(t)), t)
        rows.append((fx._groups["g"].chase.x, beats))
    real = [(x, b) for x, b in rows if x is not None and x >= 0]
    assert real[-1][1] > 15  # well past the change at 4 s (about beat 8)
    deltas = [b[0] - a[0] for a, b in zip(real, real[1:])]
    assert all(0.0 <= d < 0.1 for d in deltas)  # never back, never a jump
    # The step stays locked to the beat: step n starts at beat n + 1 (the first whole beat).
    for x, b in real:
        assert x == pytest.approx(b - 1.0, abs=1e-9)
    assert fx._groups["g"].chase.multiplier == 1


def test_a_bpm_change_that_doubles_the_step_for_the_flash_limit_stays_continuous_and_on_the_grid():
    # 4 fixtures at 1/4 beat: each fixture lights every beat. That fits 2 flashes
    # a second up to about 103 BPM; above it the step must double to 1/2 beat.
    fx = GroupDimmerEffects()
    fx.start("g", list("abcd"), chase(speed_beats=0.25))
    tempo = lambda t: 96.0 if t < 3.0 else 120.0  # noqa: E731
    beats, rows = 0.3, []
    for i in range(int(8 * FPS)):
        t = i * DT
        if i:
            beats += DT * tempo(t) / 60.0
        fx.render(BeatInput(audio_beats=beats, bar_offset=1, bpm=tempo(t)), t)
        run = fx._groups["g"].chase
        rows.append((t, beats, run.x, run.clock.step_len, run.multiplier))
    multipliers = [m for *_, m in rows]
    assert multipliers[0] == 1 and multipliers[-1] == 2
    real = [r for r in rows if r[2] is not None and r[2] >= 0]
    steps = [int(math.floor(r[2] + 1e-9)) for r in real]
    assert all(b - a in (0, 1) for a, b in zip(steps, steps[1:]))  # no step skipped or repeated
    assert all(b[2] >= a[2] for a, b in zip(real, real[1:]))
    # Every new step starts on the step length's grid of beats (quarter, then half beats).
    for prev, row in zip(real, real[1:]):
        if int(math.floor(row[2] + 1e-9)) > int(math.floor(prev[2] + 1e-9)):
            grid = row[3]
            boundary = math.floor(row[1] / grid + 1e-6) * grid
            assert prev[1] - 1e-6 < boundary <= row[1] + 1e-6
    assert real[-1][3] == 0.5


def test_a_clock_reset_holds_the_step_and_carries_on_from_the_next_one():
    fx = GroupDimmerEffects()
    fx.start("g", list("abcd"), chase())
    _, beats = drive(fx, 2.2, bpm=120)  # steps 0..3 shown (beats 1..4.7)
    shown = fx._groups["g"].chase.x
    step = int(math.floor(shown))
    frames, _ = drive(fx, 1.5, bpm=120, beats=0.2, t0=3.0)  # the clock went back to 0.2
    xs_lit = [lit(lv) for _, _, lv in frames]
    order = list("abcd")
    assert xs_lit[0] == (order[step % 4],)  # holds the step it had
    assert (order[(step + 1) % 4],) in xs_lit  # then carries on from the next


def test_reconfiguring_a_running_chase_keeps_the_step_count():
    fx = GroupDimmerEffects()
    fx.start("g", list("abcd"), chase())
    _, beats = drive(fx, 3.0, bpm=90)  # beats 0.3 .. ~4.8: steps 0..2 shown, forward
    step_before = int(math.floor(fx._groups["g"].chase.x))
    fx.start("g", list("abcd"), chase(direction="reverse"))
    frames, end = drive(fx, 3.0, bpm=90, beats=beats, t0=3.0)
    onsets = on_beats(frames)
    # Counted on through the change, no restart: step n is still beat n + 1.
    assert int(math.floor(fx._groups["g"].chase.x + 1e-9)) == int(math.floor(end - 1.0 + 1e-9))
    # From the next step boundary on, the reverse lap is shown at the carried-on step count.
    reverse = list("dcba")
    for n, (beat_no, levels) in enumerate(onsets):
        assert lit(levels) == (reverse[(step_before + 1 + n) % 4],)
    fx.start("g", list("abcd"), BumpSettings(effect="beat_bump"))
    assert fx._groups["g"].chase is None


def test_after_an_audio_dropout_the_group_stays_dark_until_the_next_beat():
    fx = GroupDimmerEffects()
    fx.start("g", list("abcd"), chase())
    _, beats = drive(fx, 2.0, bpm=120)  # steps 0..2 shown
    shown = int(math.floor(fx._groups["g"].chase.x))
    dark = fx.render(BeatInput(audio_beats=None, bpm=120), 2.1)
    assert set(dark.values()) == {0.0}  # no beat: the group holds black
    # The beat comes back mid-beat: still black until the next whole beat, then the next step.
    frames, _ = drive(fx, 1.0, bpm=120, beats=10.4, t0=2.2)
    for _, b, levels in frames:
        if b < 11.0 - 1e-6:
            assert set(levels.values()) == {0.0}
        elif b < 12.0 - 1e-6:
            assert lit(levels) == ("abcd"[(shown + 1) % 4],)


def test_unknown_direction_and_speed_are_refused():
    with pytest.raises(ValueError):
        chase(direction="sideways").cleaned()
    with pytest.raises(ValueError):
        chase(speed_beats=3.0).cleaned()  # never a free rate
    assert chase(direction="center-out", speed_beats="1/4").cleaned().speed_beats == 0.25


# --- the flash limit -----------------------------------------------------------


def test_flash_fit_slows_by_doubling_and_a_slow_fade_needs_none():
    pattern = ChasePattern(list("ab"))
    # Two fixtures, each lit every second step: 3 rises span 4 steps.
    assert pattern.fixture_span(2) == 4.0
    # 1/4 beat at 128 BPM is 0.117 s a step; 4 steps x 0.95 must reach 1.1 s: x4.
    assert pattern.fit_multiplier(0.25, 128.0, 2, 1.1) == 4
    assert pattern.fit_multiplier(1.0, 90.0, 2, 1.1) == 1
    # With no flash budget at all, a snap chase cannot run...
    assert pattern.fit_multiplier(1.0, 60.0, 0, 1.1) is None
    # ...but a one-beat crossfade at 60 BPM climbs only 0.1 of full in 100 ms,
    # which the stage does not count as a flash.
    assert ChasePattern(list("ab"), fade=1.0).fit_multiplier(1.0, 60.0, 0, 1.1) == 1


def test_centre_out_with_an_odd_count_counts_the_rig_swing():
    pattern = ChasePattern(list("abcde"), direction="centre_out")  # rings of 1, 2, 2
    swings = pattern.rig_swings()
    assert swings and all(n == 1 for _, n in swings)  # the lit count steps up once a lap
    # In a rig of 5 that swing is a flash, so it is counted; in a rig of 50 it is not.
    small = pattern.fit_multiplier(0.25, 128.0, 2, 1.1, rig_size=5)
    large = pattern.fit_multiplier(0.25, 128.0, 2, 1.1, rig_size=50)
    assert small >= large


def _rig(n):
    manager = FixtureGroupManager()
    manager.add_fixtures([
        Fixture(id=f"rf{i}", name=f"Par {i}", dmx_address=1 + 8 * i, x=float(i), z=1.0,
                fixture_type="wash", pan_range=0.0, tilt_range=0.0,
                channels={"dimmer": 0, "red": 1, "green": 2, "blue": 3})
        for i in range(n)
    ])
    return manager


def _through_the_stage(n, selection, settings, bpm, seconds=8.0, fit=True, monkeypatch=None):
    from app.services.dmx.output_stage import OutputStage

    if not fit:
        monkeypatch.setattr(ChasePattern, "fit_multiplier", lambda self, *a, **k: 1)
    engine = EffectsEngine()
    engine.set_fixture_manager(_rig(n))
    stage = OutputStage()
    engine.attach_output_stage(stage)
    sent = {}
    engine.set_dmx_callback(lambda u, frame: sent.__setitem__(u, list(frame)))
    engine.group_dimmers.start("g", selection, settings)
    engine._clock_period = 60.0 / bpm
    full, peaks, darks = 0, 0, 0
    for i in range(int(seconds * FPS)):
        engine.update_audio(energy=0.6, bass=0.5, bpm=bpm)
        engine.update(DT)
        out = stage.process({0: sent[0]}, now=i * DT)[0]
        for fid in selection:
            slot = 8 * int(fid[2:])  # the dimmer byte, 0-based
            level = engine.fixtures.fixtures[fid].dimmer
            if level == 1.0:
                full += 1
                peaks += out[slot] == 255
            elif level == 0.0:
                darks += 1
                assert out[slot] == 0  # black is byte 0 on the wire
    return engine, stage, full, peaks, darks


@pytest.mark.parametrize("bpm, multiplier", [(96.0, 1), (128.0, 2), (174.0, 2)])
def test_a_fitted_chase_passes_the_output_stage_unslowed(bpm, multiplier):
    selection = ["rf3", "rf1", "rf0", "rf2"]
    engine, stage, full, peaks, darks = _through_the_stage(4, selection, chase(speed_beats=0.25), bpm)
    assert full > 20 and darks > full
    assert peaks == full  # the stage never had to slow a step
    status = engine.group_dimmers.status()["effects"][0]
    # 1/4 beat on four fixtures lights each one every beat: over 2 a second above ~103 BPM.
    assert status["flash_limit_multiplier"] == multiplier


def test_centre_out_rings_of_different_sizes_pass_the_stage_unslowed():
    selection = [f"rf{i}" for i in range(5)]
    _, _, full, peaks, _ = _through_the_stage(5, selection, chase(direction="centre_out", speed_beats=0.5), 128.0)
    assert full > 20 and peaks == full


def test_without_the_fit_the_stage_slows_a_too_fast_chase(monkeypatch):
    # What the doubling saves: run 1/4 beat on two fixtures at 174 BPM unfitted.
    selection = ["rf0", "rf1"]
    _, stage, full, peaks, _ = _through_the_stage(2, selection, chase(speed_beats=0.25), 174.0,
                                                  fit=False, monkeypatch=monkeypatch)
    assert stage.limited_frames > 0
    assert peaks < full  # some steps arrived as fades, not snaps


# --- speed ---------------------------------------------------------------------


def test_200_fixtures_per_frame_is_well_under_50_ms():
    fx = GroupDimmerEffects()
    ids = [f"rf{i}" for i in range(200)]
    fx.start("g", ids, chase(width=3, fade=0.5, blocks=2, wings=2, speed_beats=0.5, phase_deg=45))
    worst = 0.0
    for i in range(600):
        t = i * DT
        beat = BeatInput(audio_beats=t * 2.0, bpm=120.0, rig_size=200)
        t0 = time.perf_counter()
        levels = fx.render(beat, t)
        worst = max(worst, time.perf_counter() - t0)
        assert len(levels) == 200
    assert worst < 0.050
