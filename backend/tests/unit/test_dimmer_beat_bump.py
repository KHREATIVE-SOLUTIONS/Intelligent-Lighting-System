"""D1 beat bump: snap to full on the beat, decay to exactly 0, downbeats, flash budget, speed."""

import time

import pytest

from app.services.effects import live_dimmer
from app.services.effects.effects_engine import EffectsEngine
from app.services.effects.fixture_groups import Fixture, FixtureGroupManager
from app.services.effects.group_dimmer import (
    BeatInput,
    BumpSettings,
    GroupDimmerEffects,
    bump_level,
    fit_stride,
    flash_allowance,
)

FPS = 60.0
DT = 1.0 / FPS


def run(fx, seconds, bpm, *, offset=0, flash_hz=2.0, audio=True, start=0.0):
    """Drive `fx` frame by frame on a steady beat clock. Returns [(t, beats, levels)]."""
    frames = []
    n = int(round(seconds * FPS))
    for i in range(n):
        t = start + i * DT
        beats = t * bpm / 60.0
        beat = BeatInput(audio_beats=beats if audio else None, bar_offset=offset, bpm=bpm, flash_hz=flash_hz)
        frames.append((t, beats, fx.render(beat, t)))
    return frames


def test_bump_level_is_full_at_the_hit_and_exactly_zero_from_the_decay_on():
    assert bump_level(0.0, 0.2) == 1.0
    assert 0.0 < bump_level(0.1, 0.2) < 1.0
    assert bump_level(0.2, 0.2) == 0.0
    assert bump_level(5.0, 0.2) == 0.0
    assert bump_level(None, 0.2) == 0.0
    # A floor is the only way to keep light between hits.
    assert bump_level(5.0, 0.2, floor=0.25) == 0.25


def test_each_fixture_jumps_to_full_on_a_beat_and_reaches_exact_black_between_hits():
    fx = GroupDimmerEffects()
    fx.start("g", ["rf7", "rf2", "rf9"], BumpSettings(decay_ms=180))
    frames = run(fx, 6.0, bpm=90)  # 90 BPM fits the 2 Hz budget on every beat
    bump = fx._groups["g"]
    assert bump.stride == 1
    hits = list(bump.hits)
    assert len(hits) >= 8

    for t, _, levels in frames:
        assert set(levels) == {"rf7", "rf2", "rf9"}
        values = set(levels.values())
        assert len(values) == 1  # the group moves together
        level = values.pop()
        if t in hits:
            assert level == 1.0
        since = [t - h for h in hits if h <= t]
        if not since or min(since) >= 0.180 - 1e-9:
            assert level == 0.0  # exactly black, not nearly
    # Decays monotonically inside each hit.
    first = hits[1]
    tail = [lv["rf7"] for t, _, lv in frames if first <= t < first + 0.18]
    assert tail == sorted(tail, reverse=True) and tail[0] == 1.0


def test_off_fixtures_and_unstarted_groups_read_exactly_zero():
    fx = GroupDimmerEffects()
    fx.start("g", ["a", "b"], BumpSettings(decay_ms=100))
    frames = run(fx, 2.0, bpm=90)
    zeros = [lv for _, _, lv in frames if lv["a"] == 0.0]
    assert len(zeros) > len(frames) // 2
    assert all(type(lv["a"]) is float and lv["a"] == 0.0 for lv in zeros)
    fx.stop("g")
    assert fx.render(BeatInput(audio_beats=10.0), 10.0) == {}


def test_downbeat_only_fires_only_on_beat_one_of_four():
    for offset in (0, 1, 3):
        fx = GroupDimmerEffects()
        fx.start("g", ["a"], BumpSettings(downbeat_only=True, decay_ms=100))
        frames = run(fx, 12.0, bpm=120, offset=offset)
        fired = [int(beats + 1e-9) for t, beats, lv in frames if lv["a"] == 1.0]
        assert len(fired) >= 4
        assert all((b - offset) % 4 == 0 for b in fired), (offset, fired)
        # and every downbeat fired, including beat 0 when the start lands
        # exactly on it (D6: a start lights from its downbeat's frame)
        downbeats = {b for b in range(0, 24) if (b - offset) % 4 == 0}
        assert set(fired) == downbeats


def test_tempo_over_the_flash_budget_bumps_every_other_beat_on_the_grid():
    assert fit_stride(90, False, 2.0) == 1
    assert fit_stride(128, False, 2.0) == 2
    assert fit_stride(128, True, 2.0) == 4
    assert fit_stride(128, False, 24.0) == 2  # live_dimmer's per-beam limit still holds
    assert fit_stride(120, False, 0.0) is None

    fx = GroupDimmerEffects()
    fx.start("g", ["a"], BumpSettings(decay_ms=100))
    frames = run(fx, 10.0, bpm=128)
    hits = list(fx._groups["g"].hits)
    fired = [int(beats + 1e-9) for t, beats, lv in frames if t in hits]
    assert all(b % 2 == 0 for b in fired)
    # Never more flashes in any window than the output stage allows.
    allowed, window = flash_allowance(min(2.0, live_dimmer.MAX_CYCLES_PER_S))
    for h in hits:
        assert sum(1 for x in hits if h <= x < h + window) <= allowed
    assert fx._groups["g"].skipped_for_limit == 0


def test_tap_tempo_drives_the_bump_when_no_audio_arrives():
    fx = GroupDimmerEffects()
    fx.start("g", ["a"], BumpSettings(decay_ms=100))
    for k in range(4):
        fx.tap(k * 0.75)  # 80 BPM
    assert fx.tap_clock.bpm == pytest.approx(80.0)
    frames = run(fx, 4.0, bpm=128, audio=False, start=2.25)
    hits = list(fx._groups["g"].hits)
    assert len(hits) >= 4
    gaps = [b - a for a, b in zip(hits, hits[1:])]
    assert all(g == pytest.approx(0.75, abs=DT + 1e-6) for g in gaps)
    assert fx.status()["effects"][0]["beat_source_in_use"] == "tap"


def test_no_beat_source_holds_black():
    fx = GroupDimmerEffects()
    fx.start("g", ["a"], BumpSettings())
    frames = run(fx, 2.0, bpm=120, audio=False)
    assert all(lv["a"] == 0.0 for _, _, lv in frames)


def test_status_lists_the_order_and_reorder_modes_apply():
    fx = GroupDimmerEffects()
    fx.start("g", ["7", "2", "9"], BumpSettings(order_mode="reverse"))
    effect = fx.status()["effects"][0]
    assert effect["order"] == ["9", "2", "7"]
    assert effect["effect"] == "beat_bump"
    with pytest.raises(ValueError):
        fx.start("h", ["1"], BumpSettings(effect="lightning"))


def test_two_hundred_fixtures_render_well_under_50ms_a_frame():
    fx = GroupDimmerEffects()
    ids = [f"rf{i}" for i in range(200)]
    fx.start("big", ids[::-1], BumpSettings(order_mode="shuffle", seed=3))
    fx.start("half", ids[:100], BumpSettings(downbeat_only=True))
    worst = 0.0
    for i in range(600):
        t = i * DT
        beat = BeatInput(audio_beats=t * 2.0, bpm=120.0, flash_hz=2.0)
        t0 = time.perf_counter()
        levels = fx.render(beat, t)
        worst = max(worst, time.perf_counter() - t0)
        assert len(levels) == 200
    assert worst < 0.050
    assert worst < 0.010  # in practice far under


# --- through the engine, to the frame the console and previs get ------------


def _rig(n=4):
    manager = FixtureGroupManager()
    manager.add_fixtures([
        Fixture(id=f"rf{i}", name=f"Par {i}", dmx_address=1 + 8 * i, x=float(i), z=1.0,
                fixture_type="wash", pan_range=0.0, tilt_range=0.0,
                channels={"dimmer": 0, "red": 1, "green": 2, "blue": 3})
        for i in range(n)
    ])
    return manager


def test_engine_bump_reaches_the_dmx_frame_and_black_is_byte_zero():
    engine = EffectsEngine()
    engine.set_fixture_manager(_rig())
    sent = {}
    engine.set_dmx_callback(lambda u, frame: sent.__setitem__(u, list(frame)))
    engine.group_dimmers.start("front", ["rf2", "rf0"], BumpSettings(decay_ms=150))

    in_group, outside = [], []
    for i in range(int(6 * FPS)):
        engine.update_audio(energy=0.6, bass=0.5, bpm=90.0)
        engine.update(DT)
        frame = sent[0]
        in_group.append((engine.fixtures.fixtures["rf2"].dimmer, frame[1 + 16 - 1], frame[1 - 1]))
        outside.append(engine.fixtures.fixtures["rf1"].dimmer)

    assert any(level == 1.0 and byte == 255 for level, byte, _ in in_group)
    blacks = [(byte, other) for level, byte, other in in_group if level == 0.0]
    assert len(blacks) > len(in_group) // 3
    assert all(byte == 0 and other == 0 for byte, other in blacks)
    # The rest of the rig is left to the running look.
    assert any(level > 0.0 for level in outside)
    snapshot = {row["id"]: row["dimmer"] for row in engine.get_fixture_state_snapshot()}
    assert snapshot["rf2"] == engine.fixtures.fixtures["rf2"].dimmer

    engine.set_fixture_manager(_rig())
    assert not engine.group_dimmers.active


@pytest.mark.parametrize("bpm", [90.0, 128.0, 174.0])
def test_bumps_pass_the_output_stage_flash_limiter_unslowed(bpm):
    from app.services.dmx.output_stage import OutputStage

    engine = EffectsEngine()
    engine.set_fixture_manager(_rig())
    stage = OutputStage()
    engine.attach_output_stage(stage)
    sent = {}
    engine.set_dmx_callback(lambda u, frame: sent.__setitem__(u, list(frame)))
    engine.group_dimmers.start("all4", ["rf3", "rf2", "rf1", "rf0"], BumpSettings(decay_ms=120))
    engine._clock_period = 60.0 / bpm

    staged_peaks, wanted = 0, 0
    for i in range(int(8 * FPS)):
        engine.update_audio(energy=0.6, bass=0.5, bpm=bpm)
        engine.update(DT)
        out = stage.process({0: sent[0]}, now=i * DT)[0]
        if engine.fixtures.fixtures["rf2"].dimmer == 1.0:
            wanted += 1
            staged_peaks += out[16] == 255
        if engine.fixtures.fixtures["rf2"].dimmer == 0.0:
            assert out[16] == 0
    assert wanted >= 4
    assert staged_peaks == wanted  # the stage never had to slow a bump
