"""D6 phase lock: downbeat starts, bar and phrase resets inside the flash budget, BPM changes
that never jump the position, exact black, selection order and the time a frame takes."""

import math
import time

import pytest

from app.services.effects.dimmer_chase import ChaseClock, ChasePattern, next_downbeat
from app.services.effects.dimmer_wave import WavePattern, stage_passes
from app.services.effects.effects_engine import EffectsEngine
from app.services.effects.group_dimmer import (
    FOLLOW_MAX_RATE, BeatInput, BumpSettings, GroupDimmerEffects,
)

from .test_beat_clock_tempo import PulseFeed
from .test_dimmer_chase import _through_the_stage

FPS = 60.0
DT = 1.0 / FPS


def drive(fx, seconds, bpm, *, beats, offset, t0=0.0, flash_hz=2.0, rig_size=0, jump_at=None, jump_to=None):
    """Frame by frame on an integrating beat clock. Returns [(t, beats, levels)]."""
    frames = []
    for i in range(int(round(seconds * FPS))):
        t = t0 + i * DT
        if i:
            beats += DT * bpm / 60.0
        if jump_at is not None and beats >= jump_at:
            beats, jump_at = jump_to, None  # the clock went back, as on a re-acquire
        beat = BeatInput(audio_beats=beats, bar_offset=offset, bpm=bpm, flash_hz=flash_hz, rig_size=rig_size)
        frames.append((t, beats, fx.render(beat, t)))
    return frames


def lit(levels):
    return tuple(fid for fid, v in levels.items() if v == 1.0)


# --- quantized start -----------------------------------------------------------


def test_next_downbeat():
    assert next_downbeat(5.3, 2) == 6.0
    assert next_downbeat(6.0, 2) == 6.0
    assert next_downbeat(6.0 - 1e-9, 2) == 6.0  # a float's width early is on it
    assert next_downbeat(0.2, 0) == 4.0
    assert next_downbeat(-0.5, 0) == 0.0


@pytest.mark.parametrize("settings", [
    BumpSettings(effect="beat_bump", decay_ms=150),
    BumpSettings(effect="odd_even", decay_ms=150),
    BumpSettings(effect="chase"),
    BumpSettings(effect="wave", shape="square", cycle_beats=1.0, spread_deg=0),
], ids=["bump", "odd_even", "chase", "wave"])
def test_a_manual_start_waits_for_the_next_downbeat_then_never_goes_dark_for_a_beat(settings):
    fx = GroupDimmerEffects()
    order = [7, 2, 9, 4]
    fx.start("g", order, settings)
    # Started at beat 5.3 with beat 1 of the bar on 2, 6, 10...: the first
    # light is on beat 6, not on beat 6's neighbour 5... or the next whole beat.
    frames = drive(fx, 4.0, 90.0, beats=5.3, offset=2)
    first = next(b for _, b, lv in frames if any(v > 0.0 for v in lv.values()))
    assert first == pytest.approx(6.0, abs=90.0 / 60.0 * DT + 1e-9)
    assert first >= 6.0 - 1e-9
    status = fx.status()["effects"][0]
    assert status["first_step_beat"] is None  # landed
    # From the downbeat on, every beat brings light: no dark beat after it.
    for n in range(6, 10):
        beat_frames = [lv for _, b, lv in frames if n <= b < n + 1]
        assert any(any(v > 0.0 for v in lv.values()) for lv in beat_frames), n
    # Before it, exactly black.
    for _, b, lv in frames:
        if b < 6.0 - 1e-9:
            assert all(type(v) is float and v == 0.0 for v in lv.values())


def test_the_status_names_the_downbeat_a_start_is_waiting_for():
    fx = GroupDimmerEffects()
    fx.start("g", list("abcd"), BumpSettings(effect="chase"))
    drive(fx, 0.2, 120.0, beats=9.1, offset=1)
    assert fx.status()["effects"][0]["first_step_beat"] == 13.0


def test_a_bump_waiting_for_its_downbeat_reads_it_again_when_the_source_changes():
    fx = GroupDimmerEffects()
    fx.start("g", ["a"], BumpSettings(effect="beat_bump", decay_ms=100))
    # Waiting on the audio clock (beat 5.3, beat 1 on 2, 6...): the first hit would be beat 6.
    fx.render(BeatInput(audio_beats=5.3, bar_offset=2, bpm=120.0), 1.55)
    assert fx._groups["g"].first_beat == 6.0
    # The audio drops; a tapped tempo (taps at 0, 0.5, 1.0, 1.5 s: beat 3 at 1.5 s) takes over.
    for t in (0.0, 0.5, 1.0, 1.5):
        fx.tap(t)
    hits = []
    for i in range(int(2.0 * FPS)):
        t = 1.6 + i * DT
        if fx.render(BeatInput(audio_beats=None, bpm=120.0), t)["a"] == 1.0:
            hits.append(t)
    # Beat 1 of the tap count is the first tap, so the next downbeat is tap beat 4 (2.0 s), not 6.
    assert hits and hits[0] == pytest.approx(2.0, abs=DT + 1e-9)


def test_an_explicit_start_beat_is_kept():
    fx = GroupDimmerEffects()
    fx.start("g", list("abcd"), BumpSettings(effect="chase"), start_beat=5.0)
    frames = drive(fx, 0.5, 120.0, beats=5.3, offset=2)
    assert lit(frames[0][2]) == ("a",)  # lit from the first frame, on the grid of beat 5


def test_a_bar_line_that_moves_before_the_first_step_moves_the_first_step():
    fx = GroupDimmerEffects()
    fx.start("g", list("abcd"), BumpSettings(effect="chase"))
    drive(fx, 0.2, 120.0, beats=5.3, offset=2)  # waiting for beat 6
    frames = drive(fx, 2.0, 120.0, beats=5.7, offset=3, t0=0.2)  # the vote moved beat 1 to 3, 7...
    first = next(b for _, b, lv in frames if lit(lv))
    assert first == pytest.approx(7.0, abs=2.0 * DT + 1e-9)


# --- phase reset ---------------------------------------------------------------


def _chase_on_beats(fx, seconds, bpm, beats, offset):
    frames = drive(fx, seconds, bpm, beats=beats, offset=offset)
    out, last = {}, None
    for _, b, lv in frames:
        index = int(math.floor(b + 1e-9))
        if index != last:
            out[index] = lit(lv)
        last = index
    return out, frames


@pytest.mark.parametrize("reset, line, expected", [
    ("phrase", 16, ("a",)),     # 16 % 5 = 1 would be b: the phrase line restarts the lap
    ("none", 16, ("b",)),       # carries on round the lap
    ("bar", 8, ("a",)),         # a 5-beat lap is longer than a bar: every 2 bars, 8 % 5 = 3 would be d
])
def test_a_chase_resets_to_its_first_step_on_the_line(reset, line, expected):
    fx = GroupDimmerEffects()
    fx.start("g", list("abcde"), BumpSettings(effect="chase", reset=reset))
    on, frames = _chase_on_beats(fx, 13.0, 90.0, beats=-0.3, offset=0)
    assert on[0] == ("a",)
    assert on[line] == expected
    status = fx.status()["effects"][0]
    assert status["reset"] == reset
    if reset != "none":
        assert status["resets"] >= 1
        assert status["reset_every_beats"] == (16.0 if reset == "phrase" else 8.0)
        assert status["last_reset_beat"] is not None and status["last_reset_beat"] % 8 == 0
    else:
        assert status["resets"] == 0 and status["reset_every_beats"] is None


def test_phrases_count_from_the_runs_own_start_so_a_bar_landing_is_not_reset():
    # D5 lands a change on a bar line, not necessarily on the clock's phrase
    # line. An 8-step chase landed on beat 4 starts its lap again every 8
    # beats from there: on the run's own phrase lines (20, 36) it is already
    # at a lap start, so nothing resets. Counted on the clock's phrases (16,
    # 32) it would have jumped half a lap, three bars after landing.
    fx = GroupDimmerEffects()
    fx.start("g", [f"f{i}" for i in range(8)], BumpSettings(effect="chase", reset="phrase"), start_beat=4.0)
    drive(fx, 26.0, 90.0, beats=4.2, offset=0)
    clock = fx._groups["g"].chase.clock
    assert clock.phrase_origin == 4.0
    assert clock.resets == 0 and clock.resets_skipped == 0


def test_a_start_beat_up_to_a_bar_ago_carries_on_in_place_with_no_dark_wait():
    # D5 restarting on the beams left after an operator took some, 2.6 beats
    # into the bar: the chase picks up mid-bar, lit from the first frame.
    fx = GroupDimmerEffects()
    fx.start("g", list("abcd"), BumpSettings(effect="chase"), start_beat=8.0)
    frames = drive(fx, 0.5, 120.0, beats=10.6, offset=0)
    assert lit(frames[0][2]) == ("c",)  # step 2 of the bar that began on beat 8
    # A bump started the same way does not fire a late hit; it carries on from
    # the next beat (at 90 BPM the flash fit lets it hit every beat).
    fx = GroupDimmerEffects()
    fx.start("g", ["a"], BumpSettings(effect="beat_bump", decay_ms=100), start_beat=8.0)
    frames = drive(fx, 1.0, 90.0, beats=10.6, offset=0)
    hits = [b for _, b, lv in frames if lv["a"] == 1.0]
    assert hits and math.floor(hits[0] + 1e-9) == 11


def test_the_chase_step_index_is_monotonic_through_resets():
    fx = GroupDimmerEffects()
    fx.start("g", list("abcde"), BumpSettings(effect="chase", reset="bar"))
    xs = []
    beats = -0.3
    for i in range(int(20 * FPS)):
        if i:
            beats += DT * 90.0 / 60.0
        fx.render(BeatInput(audio_beats=beats, bpm=90.0), i * DT)
        x = fx._groups["g"].chase.x
        if x is not None:
            xs.append(x)
    assert fx._groups["g"].chase.clock.resets >= 2
    assert all(b >= a for a, b in zip(xs, xs[1:]))


def test_an_aligned_run_is_never_reset():
    fx = GroupDimmerEffects()
    fx.start("g", list("abcd"), BumpSettings(effect="chase", reset="bar"))
    drive(fx, 20.0, 90.0, beats=-0.3, offset=0)
    assert fx._groups["g"].chase.clock.resets == 0  # a 4-step lap of 1 beat already starts on each bar


def test_reset_defaults_and_validation():
    assert BumpSettings(effect="chase").cleaned().reset == "phrase"
    assert BumpSettings(effect="wave").cleaned().reset == "phrase"
    assert BumpSettings(effect="beat_bump").cleaned().reset == "none"
    assert BumpSettings(effect="chase", reset="BAR").cleaned().reset == "bar"
    with pytest.raises(ValueError):
        BumpSettings(effect="chase", reset="every_beat").cleaned()
    assert GroupDimmerEffects().status()["reset_modes"] == ["none", "bar", "phrase"]


def test_a_wave_put_off_the_grid_by_a_clock_jump_restarts_its_cycle_on_the_phrase_line():
    fx = GroupDimmerEffects()
    fx.start("g", list("abcd"), BumpSettings(effect="wave", shape="sine", cycle_beats=4.0, spread_deg=0))
    # Beat 0 is a downbeat. At 6.0 the clock jumps back to 4.5: the wave
    # freezes, then carries on from the next whole beat (5), a beat off its bar grid.
    frames = drive(fx, 16.0, 90.0, beats=-0.3, offset=0, jump_at=6.0, jump_to=4.5)
    run = fx._groups["g"].wave
    assert run.clock.resets == 1 and run.clock.last_reset_beat == 16.0
    at_line = next(b for _, b, lv in frames if b >= 16.0)
    # The cycle starts again from its bottom: the line's frame reads exactly 0,
    # as the first frame past any bottom does.
    assert next(lv for _, b, lv in frames if b >= 16.0)["a"] == 0.0
    # And from the line on, the cycle is back on the grid of the bar.
    for _, b, lv in frames:
        if at_line < b < 20.0:
            # Within a DMX step: a level under half a step of low is written as low.
            assert lv["a"] == pytest.approx(0.5 - 0.5 * math.cos(2 * math.pi * (b - 16.0) / 4.0), abs=1 / 255)


def test_a_smooth_wave_never_resets_by_jumping_up():
    pattern = WavePattern(list("abcd"), shape="sine", spread_deg=360)
    # From 0.3 of a cycle to the next start: the fixture a quarter cycle behind
    # would jump from 0.05 to 0.75 of the way up.
    assert not pattern.reset_fits(2.3, 3, 4.0, 2, 1.1, 1.0, 0.0, 4)
    # With no spread every fixture drops to its bottom: fine for a gentle sine.
    assert WavePattern(list("abcd"), shape="sine", spread_deg=0).reset_fits(2.3, 3, 4.0, 2, 1.1, 1.0, 0.0, 4)


def test_a_reset_that_would_flash_a_fixture_again_too_soon_is_refused():
    pattern = ChasePattern(list("abc"))
    # 0.2 s a step: each fixture lights every 0.6 s, 3 rises in 1.2 s, which fits.
    assert pattern.fits(0.2, 2, 1.1, 1.0, 0.0, 3, 0.95)
    # Jumping from step 5.0 (c's turn) to 6 (a) lights a at -1.0, -0.4 and 0 s:
    # three rises inside the stage's 1.1 s.
    assert not pattern.reset_fits(5.0, 6, 0.2, 2, 1.1, 1.0, 0.0, 3, 0.95)
    # The same jump at a slow step spends nothing extra.
    assert pattern.reset_fits(5.0, 6, 0.6, 2, 1.1, 1.0, 0.0, 3, 0.95)
    # A fade too slow to be a flash never needs budget.
    assert ChasePattern(list("abc"), fade=1.0).reset_fits(5.0, 6, 1.0, 0, 1.1, 1.0, 0.0, 3, 0.95)


def test_resets_through_the_real_output_stage_add_no_flash():
    # Five fixtures, 1/2 beat at 128: a 2.5-beat lap that a phrase line cuts.
    selection = [f"rf{i}" for i in range(5)]
    engine, stage, full, peaks, darks = _through_the_stage(
        5, selection, BumpSettings(effect="chase", speed_beats=0.5, reset="bar"), 128.0, seconds=20.0)
    clock = engine.group_dimmers._groups["g"].chase.clock
    assert clock.resets >= 2
    assert stage.limited_frames == 0
    assert full > 20 and peaks == full and darks > full


def test_a_refused_reset_keeps_the_chase_inside_the_stage_limit():
    # Three fixtures at 1/4 beat and 140 BPM, fitted to 1/2 beat: 0.21 s a step,
    # which fits on its own, but a reset that relights a fixture early does not,
    # at the effects' limit of 2 flashes in 1.1 s (live_dimmer's, stricter than
    # this stage's 3). This ran at "75 BPM" until task #59, but the flat feed let
    # the beat clock take the tempo prior's peak (124-143 BPM) two seconds in,
    # which is what made the step this short. At a true 75 BPM no reset is risky.
    selection = ["rf0", "rf1", "rf2"]
    settings = BumpSettings(effect="chase", speed_beats=0.25, reset="bar")
    engine, stage, full, peaks, _ = _through_the_stage(3, selection, settings, 140.0, seconds=16.0)
    clock = engine.group_dimmers._groups["g"].chase.clock
    assert clock.resets_skipped >= 1
    assert engine.group_dimmers.status()["effects"][0]["resets_skipped_for_flash_limit"] >= 1
    assert stage.limited_frames == 0 and peaks == full


@pytest.mark.parametrize("step_s, refused", [(0.2, True), (0.6, False)])
def test_the_chase_reset_check_agrees_with_the_stages_own_rule(step_s, refused):
    """The spliced run the check refuses is one the stage's rule would slow, at the same budget."""
    pattern = ChasePattern(list("abc"))
    x_from, x_to = 8.0, 9  # c's turn on the line; the reset lights a instead
    ok = pattern.reset_fits(x_from, x_to, step_s, 2, 1.1, 1.0, 0.0, 3, 1.0)
    join = 3.0

    def fixture_a(t):
        x = (x_from + (t - join) / step_s) if t < join else (x_to + (t - join) / step_s)
        return pattern.levels(x)["a"]

    passes = stage_passes(fixture_a, join + 2.0, 2, 1.1, warm_s=1.35)
    assert ok is (not refused)
    assert passes is ok


# --- BPM changes ---------------------------------------------------------------


def test_128_to_140_and_back_keeps_chase_steps_and_wave_phase_continuous(monkeypatch):
    """Through the engine's own beat clock, fed kicks at 128, then 140, then 128 BPM.

    Reset is off, so any jump would be the tempo's: the step index and the wave
    phase move forward every frame by at most the tempo's share of a frame
    (with the follower's cap), never back and never a step at once.
    """
    feed = PulseFeed(monkeypatch, lambda t: 128.0 if t < 25 else (140.0 if t < 45 else 128.0))
    engine = feed.engine
    for _ in range(int(12 * FPS)):
        feed.frame()
    assert engine._clock_locked
    fx = engine.group_dimmers
    fx.start("chase", ["c1", "c2", "c3", "c4", "c5", "c6", "c7", "c8"], BumpSettings(effect="chase", reset="none"))
    fx.start("wave", ["w1", "w2", "w3", "w4"], BumpSettings(effect="wave", shape="sine", cycle_beats=4.0,
                                                              reset="none"))
    last = {"chase": None, "wave": None}
    seen = {"chase": 0, "wave": 0}
    for _ in range(int(53 * FPS)):
        feed.frame()
        # What the effects ran on this frame.
        fx.render(engine.group_dimmer_beat(), float(engine.time))
        bpm = 60.0 / engine._clock_period
        for name, run, length in (("chase", fx._groups["chase"].chase, 1.0),
                                  ("wave", fx._groups["wave"].wave, 4.0)):
            x = run.x
            if x is None:
                continue
            if last[name] is not None:
                dx = x - last[name]
                assert dx >= 0.0, (name, last[name], x)
                # At most the follower's cap on the tempo's share of a frame.
                assert dx <= DT * bpm / 60.0 * FOLLOW_MAX_RATE / length * 1.001 + 1e-9, (name, dx)
                assert int(math.floor(x + 1e-9)) - int(math.floor(last[name] + 1e-9)) <= 1
            last[name] = x
            seen[name] += 1
    assert seen["chase"] > 50 * FPS and seen["wave"] > 50 * FPS
    assert last["chase"] > 100  # about 115 beats ran
    assert abs(60.0 / engine._clock_period - 128.0) < 0.5


# --- the hard rules ------------------------------------------------------------


def test_off_fixtures_are_exactly_zero_and_the_order_is_the_selection():
    fx = GroupDimmerEffects()
    fx.start("g", [7, 2, 9, 4], BumpSettings(effect="chase", reset="phrase"))
    on, frames = _chase_on_beats(fx, 14.0, 90.0, beats=-0.3, offset=0)
    assert [on[n] for n in range(0, 5)] == [(7,), (2,), (9,), (4,), (7,)]
    for _, b, lv in frames:
        for fid, v in lv.items():
            assert type(v) is float and v in (0.0, 1.0)
        if b >= 0.0:
            assert sum(1 for v in lv.values() if v == 0.0) == 3


def test_a_line_frame_on_200_fixtures_is_well_under_50_ms():
    ids = [f"f{i}" for i in range(200)]
    fx = GroupDimmerEffects()
    # Blocks of 20 in two wings: a 5-step lap of 1/2 beat, which every bar line cuts.
    fx.start("chase", ids, BumpSettings(effect="chase", speed_beats=0.5, blocks=20, wings=2, reset="bar"))
    fx.start("wave", ids, BumpSettings(effect="wave", shape="square", cycle_beats=1.0, spread_deg=0, reset="bar"))
    fx.start("bump", ids, BumpSettings(effect="beat_bump"))
    worst, beats = 0.0, -0.3
    for i in range(int(12 * FPS)):
        if i:
            beats += DT * 2.0
        if 5.0 <= beats < 5.0 + 2 * DT:
            # A clock step back: the wave (fitted to a 2-beat cycle) re-anchors
            # on beat 3, off its grid, so the next bar line checks a reset.
            beats = 2.5
        t0 = time.perf_counter()
        levels = fx.render(BeatInput(audio_beats=beats, bpm=120.0, rig_size=200), i * DT)
        worst = max(worst, time.perf_counter() - t0)
        assert len(levels) == 200
    assert fx._groups["chase"].chase.clock.resets + fx._groups["chase"].chase.clock.resets_skipped >= 1
    assert fx._groups["wave"].wave.clock.resets + fx._groups["wave"].wave.clock.resets_skipped >= 1
    assert worst < 0.050


def test_the_slowest_square_reset_check_is_well_under_50_ms():
    # The most a check plays: 16 distinct phases (more is refused), bounce, an
    # 8-beat cycle at 60 BPM, through the stage's rule for each and for the rig.
    pattern = WavePattern([f"f{i}" for i in range(16)], shape="square", spread_deg=360, direction="bounce")
    t0 = time.perf_counter()
    pattern.reset_fits(0.3, 2, 8.0, 2, 1.1, 1.0, 0.0, 16)
    assert time.perf_counter() - t0 < 0.050


def test_a_square_wave_off_its_grid_reaches_the_stage_rule_check():
    fx = GroupDimmerEffects()
    fx.start("g", list("abcd"), BumpSettings(effect="wave", shape="square", cycle_beats=4.0, spread_deg=0,
                                              reset="bar"))
    calls = []
    original = WavePattern.reset_fits

    def spy(self, *args, **kwargs):
        calls.append(args)
        return original(self, *args, **kwargs)

    WavePattern.reset_fits = spy
    try:
        # At 6.0 the clock steps back to 4.5: the wave re-anchors on beat 5, so
        # the bar line at 8 falls three quarters into a cycle, in its off half.
        frames = drive(fx, 12.0, 90.0, beats=-0.3, offset=0, jump_at=6.0, jump_to=4.5)
    finally:
        WavePattern.reset_fits = original
    clock = fx._groups["g"].wave.clock
    assert calls and clock.resets + clock.resets_skipped >= 1
    x_from, x_to = calls[0][0], calls[0][1]
    assert x_from % 1.0 == pytest.approx(0.75) and x_to == math.ceil(x_from)
    if clock.resets:
        # Restarted: the square opens on the line.
        assert next(lv for _, b, lv in frames if b >= clock.last_reset_beat)["a"] == 1.0


def test_a_wave_reset_through_the_real_output_stage_adds_no_flash():
    from app.services.dmx.output_stage import OutputStage
    from .test_dimmer_chase import _rig

    engine = EffectsEngine()
    engine.set_fixture_manager(_rig(4))
    stage = OutputStage()
    engine.attach_output_stage(stage)
    sent = {}
    engine.set_dmx_callback(lambda u, frame: sent.__setitem__(u, list(frame)))
    selection = ["rf0", "rf1", "rf2", "rf3"]
    engine.group_dimmers.start("g", selection, BumpSettings(effect="wave", shape="square", cycle_beats=2.0,
                                                            spread_deg=0, reset="bar"))
    engine._clock_period = 60.0 / 96.0
    for i in range(int(16 * FPS)):
        if i == int(4 * FPS):
            engine._clock_bar_offset = 1  # the bar line was voted a beat later
        engine.update_audio(energy=0.6, bass=0.5, bpm=96.0)
        engine.update(DT)
        out = stage.process({0: sent[0]}, now=i * DT)[0]
        for fid in selection:
            if engine.fixtures.fixtures[fid].dimmer == 0.0:
                assert out[8 * int(fid[2:])] == 0
    clock = engine.group_dimmers._groups["g"].wave.clock
    assert clock.resets + clock.resets_skipped >= 1
    assert stage.limited_frames == 0


def test_chase_clock_without_quantize_keeps_the_next_whole_beat():
    clock = ChaseClock()
    clock.quantize_start = False
    assert clock.position(0.3, "audio", 1.0)[0] is None
    x, _ = clock.position(1.0, "audio", 1.0)
    assert x == pytest.approx(0.0)
