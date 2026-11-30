"""D2 odd/even and alternating: sides by selection order, beats 1+3 vs 2+4, exact black, flash budget, speed."""

import math
import time

import pytest

from app.services.effects.group_dimmer import (
    SIDE_A,
    SIDE_B,
    BeatInput,
    BumpSettings,
    GroupDimmerEffects,
    flash_allowance,
    split_sides,
)

FPS = 60.0
DT = 1.0 / FPS
DECAY = 0.18


def run(fx, seconds, bpm, *, offset=0, flash_hz=2.0):
    """Drive `fx` frame by frame on a steady beat clock. Returns [(t, beat index, levels)]."""
    frames = []
    for i in range(int(round(seconds * FPS))):
        t = i * DT
        beats = t * bpm / 60.0
        beat = BeatInput(audio_beats=beats, bar_offset=offset, bpm=bpm, flash_hz=flash_hz)
        frames.append((t, int(math.floor(beats + 1e-9)), fx.render(beat, t)))
    return frames


def beat_onsets(frames):
    """The first frame of each new beat: (t, index in bar 0..3, levels)."""
    out, last = [], None
    for t, index, levels in frames:
        if last is not None and index > last:
            out.append((t, index % 4, levels))
        last = index
    return out


def start(fx, selection, split="odd_even", positions=None, order_mode="selection"):
    fx.start("g", selection, BumpSettings(effect="odd_even", split=split, decay_ms=DECAY * 1000,
                                          order_mode=order_mode), positions=positions)


def test_beat_one_lights_only_the_odd_fixtures_and_beat_two_only_the_even():
    fx = GroupDimmerEffects()
    start(fx, ["a", "b", "c", "d", "e", "f"])
    onsets = beat_onsets(run(fx, 8.0, bpm=90))  # 90 BPM fits a hit on every beat
    assert fx._groups["g"].stride == 1
    seen = set()
    for _, in_bar, levels in onsets:
        odd = [levels[f] for f in ("a", "c", "e")]
        even = [levels[f] for f in ("b", "d", "f")]
        if in_bar in (0, 2):   # beats 1 and 3
            assert odd == [1.0, 1.0, 1.0] and even == [0.0, 0.0, 0.0]
        else:                  # beats 2 and 4
            assert even == [1.0, 1.0, 1.0] and odd == [0.0, 0.0, 0.0]
        seen.add(in_bar)
    assert seen == {0, 1, 2, 3}


def test_odd_and_even_follow_selection_order_not_id_order():
    fx = GroupDimmerEffects()
    start(fx, [7, 2, 9, 4])
    assert fx._groups["g"].sides == {7: SIDE_A, 2: SIDE_B, 9: SIDE_A, 4: SIDE_B}
    onsets = beat_onsets(run(fx, 4.0, bpm=90))
    beat1 = next(lv for _, in_bar, lv in onsets if in_bar == 0)
    beat2 = next(lv for _, in_bar, lv in onsets if in_bar == 1)
    assert beat1 == {7: 1.0, 2: 0.0, 9: 1.0, 4: 0.0}
    assert beat2 == {7: 0.0, 2: 1.0, 9: 0.0, 4: 1.0}
    status = fx.status()["effects"][0]
    assert status["sides"] == {"a": ["7", "9"], "b": ["2", "4"]}


def test_between_hits_everything_reads_exactly_zero():
    fx = GroupDimmerEffects()
    start(fx, ["a", "b", "c", "d"])
    frames = run(fx, 6.0, bpm=90)
    hits = list(fx._groups["g"].hits)
    assert len(hits) >= 8
    dark = 0
    for t, _, levels in frames:
        since = [t - h for h in hits if h <= t]
        if not since or min(since) >= DECAY - 1e-9:
            assert all(type(v) is float and v == 0.0 for v in levels.values())
            dark += 1
        else:
            # Inside a hit one side decays, the other is exactly black.
            assert sorted(levels.values())[:2] == [0.0, 0.0]
    assert dark > len(frames) // 2


def test_left_right_split_halves_the_ordered_list():
    assert split_sides(["r1", "r2", "r3", "r4"], "left_right") == {"r1": SIDE_A, "r2": SIDE_A, "r3": SIDE_B, "r4": SIDE_B}
    # An odd middle goes with the left.
    assert split_sides([5, 1, 3], "left_right") == {5: SIDE_A, 1: SIDE_A, 3: SIDE_B}


def test_left_right_with_left_to_right_order_splits_by_x():
    positions = {"p": (-3.0, 0, 0), "q": (2.0, 0, 0), "r": (-1.0, 0, 0), "s": (0.5, 0, 0), "t": (3.0, 0, 0)}
    fx = GroupDimmerEffects()
    start(fx, ["q", "p", "t", "r", "s"], split="left_right", positions=positions, order_mode="left_to_right")
    bump = fx._groups["g"]
    assert bump.order == ["p", "r", "s", "q", "t"]
    # Centre is x = 0: p and r are left, s (x 0.5) is right of it, though it is 3rd in the list.
    assert bump.sides == {"p": SIDE_A, "r": SIDE_A, "s": SIDE_B, "q": SIDE_B, "t": SIDE_B}
    onsets = beat_onsets(run(fx, 4.0, bpm=90))
    beat1 = next(lv for _, in_bar, lv in onsets if in_bar == 0)
    assert beat1 == {"p": 1.0, "r": 1.0, "s": 0.0, "q": 0.0, "t": 0.0}


def test_inside_outside_split_and_alternation():
    assert split_sides(list("abcdefgh"), "inside_outside") == {
        "a": SIDE_B, "b": SIDE_B, "c": SIDE_A, "d": SIDE_A, "e": SIDE_A, "f": SIDE_A, "g": SIDE_B, "h": SIDE_B}
    assert split_sides(list("abcde"), "inside_outside") == {
        "a": SIDE_B, "b": SIDE_A, "c": SIDE_A, "d": SIDE_A, "e": SIDE_B}
    fx = GroupDimmerEffects()
    start(fx, [40, 10, 30, 20], split="inside_outside")
    onsets = beat_onsets(run(fx, 4.0, bpm=90))
    beat1 = next(lv for _, in_bar, lv in onsets if in_bar == 0)
    beat2 = next(lv for _, in_bar, lv in onsets if in_bar == 1)
    assert beat1 == {40: 0.0, 10: 1.0, 30: 1.0, 20: 0.0}
    assert beat2 == {40: 1.0, 10: 0.0, 30: 0.0, 20: 1.0}


def test_flash_limit_doubles_the_stride_and_both_sides_still_alternate():
    fx = GroupDimmerEffects()
    start(fx, ["a", "b"])
    frames = run(fx, 10.0, bpm=140)
    bump = fx._groups["g"]
    assert bump.stride == 2
    hits = list(bump.hits)
    allowed, window = flash_allowance(2.0)
    assert all(sum(1 for h in hits if t - window < h <= t) <= allowed for t in hits)
    # With stride 2, beat 1 is side A and beat 3 is side B.
    lit = [("a" if lv["a"] == 1.0 else "b") for t, _, lv in frames if t in hits]
    assert lit[:6] in (["a", "b"] * 3, ["b", "a"] * 3)
    assert {"a", "b"} == set(lit)


def test_unknown_split_is_refused():
    with pytest.raises(ValueError):
        BumpSettings(effect="odd_even", split="diagonal").cleaned()
    assert BumpSettings(effect="alternate", split="inside-out").cleaned().split == "inside_outside"


def test_200_fixtures_per_frame_is_well_under_50_ms():
    fx = GroupDimmerEffects()
    ids = [f"rf{i}" for i in range(200)]
    fx.start("g", ids, BumpSettings(effect="odd_even", split="inside_outside"))
    worst = 0.0
    for i in range(600):
        t = i * DT
        beat = BeatInput(audio_beats=t * 2.0, bpm=120.0)
        t0 = time.perf_counter()
        levels = fx.render(beat, t)
        worst = max(worst, time.perf_counter() - t0)
        assert len(levels) == 200
    assert worst < 0.050
