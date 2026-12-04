"""#73: the frame analyser for follow_external (frame_palette.py), on synthetic frames.

Solid colour, a two-colour split, a three-colour split plus white, black and
grey frames, the hysteresis (a single odd frame does not change the palette)
and the energy estimate (a still picture low, a flashing one high).
"""

from __future__ import annotations

import numpy as np
import pytest

from app.services.effects import frame_palette as F
from app.services.effects import palette_cap as C

RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)
MAGENTA, CYAN, ORANGE = (255, 0, 200), (0, 200, 255), (255, 128, 0)
WHITE, BLACK, GREY = (255, 255, 255), (0, 0, 0), (128, 128, 128)


def solid(rgb, h=72, w=128):
    return np.tile(np.array(rgb, dtype=np.uint8), (h, w, 1))


def split(*colours, h=72, w=128):
    """Vertical bands of equal width, left to right."""
    frame = np.zeros((h, w, 3), dtype=np.uint8)
    edges = np.linspace(0, w, len(colours) + 1).astype(int)
    for c, a, b in zip(colours, edges, edges[1:]):
        frame[:, a:b] = c
    return frame


def hues(keys):
    return sorted(round(C._hsv(k)[0]) for k in keys)


def as8(keys):
    return [tuple(int(round(c * 255)) for c in k) for k in keys]


# --- key colours ------------------------------------------------------------------------


def test_a_solid_colour_is_one_key_of_that_colour():
    assert as8(F.frame_key_colours(solid(RED))) == [RED]
    assert as8(F.frame_key_colours(solid(ORANGE))) == [ORANGE]
    # Float frames 0..1 and 0..255, and RGBA (alpha dropped), read the same.
    assert as8(F.frame_key_colours(solid(RED).astype(np.float32) / 255.0)) == [RED]
    assert as8(F.frame_key_colours(solid(RED).astype(np.float64))) == [RED]
    rgba = np.concatenate([solid(BLUE), np.full((72, 128, 1), 255, np.uint8)], axis=2)
    assert as8(F.frame_key_colours(rgba)) == [BLUE]


def test_a_two_colour_split_is_both_colours():
    keys = F.frame_key_colours(split(MAGENTA, CYAN))
    assert sorted(as8(keys)) == sorted([MAGENTA, CYAN])
    # Most used first.
    wide = np.concatenate([solid(GREEN, w=96), solid(RED, w=32)], axis=1)
    assert as8(F.frame_key_colours(wide)) == [GREEN, RED]


def test_a_three_colour_split_plus_white_is_the_three_colours_and_never_white():
    keys = F.frame_key_colours(split(RED, GREEN, BLUE, WHITE))
    assert sorted(as8(keys)) == sorted([RED, GREEN, BLUE])
    # Asked for 2: the two most used of them, never white.
    two = F.frame_key_colours(np.concatenate([split(RED, GREEN, w=96), solid(BLUE, w=16),
                                              solid(WHITE, w=64)], axis=1), n=2)
    assert as8(two) == [RED, GREEN] or as8(two) == [GREEN, RED]


def test_white_black_and_grey_do_not_count():
    for frame in (solid(WHITE), solid(BLACK), solid(GREY), split(WHITE, BLACK, GREY),
                  solid((35, 30, 33)), solid((25, 0, 0)),              # near grey dark, near black red
                  solid((235, 225, 230))):                             # near white
        assert F.frame_key_colours(frame) == ()
    # A coloured logo on black is too small to be a key.
    logo = solid(BLACK)
    logo[:4, :4] = RED
    assert F.frame_key_colours(logo) == ()
    # Red either side of 0 degrees is one key, not two.
    wrap = split((255, 0, 30), (255, 30, 0))
    assert len(F.frame_key_colours(wrap)) == 1


def test_a_large_frame_is_downsampled_and_reads_the_same():
    big = split(RED, GREEN, BLUE, WHITE, h=1080, w=1920)
    assert sorted(as8(F.frame_key_colours(big))) == sorted([RED, GREEN, BLUE])
    with pytest.raises(ValueError):
        F.frame_key_colours(np.zeros((10, 10)))


# --- hysteresis -------------------------------------------------------------------------


def test_a_single_odd_frame_does_not_change_the_palette():
    a = F.FrameAnalyser()
    for i in range(10):
        got = a.update(split(MAGENTA, CYAN), i / 30)
    assert hues(got.keys) == hues(F.frame_key_colours(split(MAGENTA, CYAN)))
    held = got.keys
    # One odd frame (a cut to orange), a black frame, a white flash: the palette holds.
    for i, odd in enumerate((solid(ORANGE), solid(BLACK), solid(WHITE), split(RED, GREEN))):
        got = a.update(odd, (10 + i) / 30)
        assert got.keys == held, i
        got = a.update(split(MAGENTA, CYAN), (10.5 + i) / 30)
        assert got.keys == held
    assert a.tracker.changes == 1
    # Odd frames spread out never add up to a change either.
    for i in range(20):
        frame = solid(ORANGE) if i % 2 == 0 else split(MAGENTA, CYAN)
        assert a.update(frame, (20 + i) / 30).keys == held


def test_a_new_palette_held_for_the_confirm_frames_replaces_it():
    a = F.FrameAnalyser()
    for i in range(5):
        a.update(solid(RED), i / 30)
    for i in range(F.CONFIRM_FRAMES - 1):
        assert as8(a.update(split(GREEN, BLUE), (5 + i) / 30).keys) == [RED]
    # Black frames in between are neutral: they do not break the count.
    a.update(solid(BLACK), 9 / 30)
    got = a.update(split(GREEN, BLUE), 10 / 30)
    assert sorted(as8(got.keys)) == sorted([GREEN, BLUE])
    assert got.frame_keys == got.keys
    assert a.tracker.changes == 2


def test_a_palette_that_drifts_a_few_degrees_is_the_same_palette():
    a = F.FrameAnalyser()
    a.update(solid((255, 0, 0)), 0.0)
    for i in range(10):
        a.update(solid((255, 6 * (i % 3), 0)), (i + 1) / 30)   # within a few degrees of red
    assert a.tracker.changes == 1 and as8(a.last.keys) == [RED]


# --- energy -----------------------------------------------------------------------------


def test_a_still_picture_reads_low_energy():
    a = F.FrameAnalyser()
    for i in range(60):
        got = a.update(split(RED, GREEN, BLUE, WHITE), i / 30)
    assert got.level == 0.0


def test_a_flashing_sequence_reads_high_energy_and_falls_back_when_it_stops():
    a = F.FrameAnalyser()
    for i in range(30):                                      # one second of black / white flashes
        got = a.update(solid(WHITE) if i % 2 else solid(BLACK), i / 30)
    assert got.level >= 0.9
    # Colour flashes (red / blue) are high too, and the palette never flickers.
    b = F.FrameAnalyser()
    for i in range(30):
        got = b.update(solid(RED) if i % 2 else solid(BLUE), i / 30)
    assert got.level >= 0.5
    # It stops: the energy falls, slower than it rose.
    for i in range(30, 45):
        got = a.update(solid(BLACK), i / 30)
    assert 0.0 < got.level < 0.6
    for i in range(45, 150):
        got = a.update(solid(BLACK), i / 30)
    assert got.level < 0.05


def test_moving_content_reads_between_still_and_flashing():
    base = split(RED, GREEN, BLUE)
    a = F.FrameAnalyser()
    for i in range(60):
        frame = np.roll(base, 3 * i, axis=1)                 # a pan: bands slide across
        got = a.update(frame, i / 30)
    assert 0.1 < got.level < 0.9
    assert sorted(as8(got.keys)) == sorted([RED, GREEN, BLUE])
