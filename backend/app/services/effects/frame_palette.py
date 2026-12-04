"""
#73: the key colours and energy of a video frame (follow a human VJ)
==================================================================

Pure and testable: RGB frames (numpy arrays) in, the dominant 2-3 key colours
and an energy estimate 0..1 out. No engine, no thread, no clock of its own:
every call is given its time. The capture adapters (colour_source.py: Spout,
NDI) hand frames to `FrameAnalyser.update`.

**Key colours** (`frame_key_colours`). The frame is downsampled (at most
`MAX_SIDE` pixels on its long side). Black (value under `BLACK_V`), white and
near-grey (saturation under `GREY_S`) pixels do not count. The rest are
clustered by hue round the colour wheel: the fullest `CLUSTER_DEG` window is a
key, its pixels are taken out, and so on, up to n keys. A key must cover at
least `MIN_FRAME_SHARE` of the frame and `MIN_CHROMA_SHARE` of the coloured
pixels, so a logo or a stray highlight is not a key. Each key is the mean RGB
of its pixels; the keys come most used first.

**Hysteresis** (`PaletteTracker`). A new set of keys must be seen on
`CONFIRM_FRAMES` frames in a row (the same hues within the #71 cap's
`SAME_HUE_DEG`) before it replaces the palette, so a single odd frame, a
flash or a cut never changes it. A frame with no key at all (black, white, a
grey strobe) is neutral: it neither changes the palette nor breaks a count.

**Energy** (`FrameEnergy`). Motion (the mean absolute frame difference of the
luma) and the brightness change (the change of the mean luma) between
consecutive frames, scaled and clipped to 0..1, then smoothed with a fast
attack and a slower release. A still picture reads 0; a black / white flash
reads near 1.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

import numpy as np

from .palette_cap import CapPalette

RGBt = Tuple[float, float, float]

MAX_SIDE = 96                 # analyse at most this many pixels on the long side
BLACK_V = 0.12                # darker than this is black: not a colour
GREY_S = 0.25                 # less saturated than this is white or grey: not a colour
CLUSTER_DEG = 25.0            # a key takes the pixels within this many degrees of its hue
MIN_FRAME_SHARE = 0.03        # a key covers at least this share of the whole frame
MIN_CHROMA_SHARE = 0.10       # and this share of the coloured pixels
HUE_BINS = 36                 # 10 degree bins to find the fullest window
CONFIRM_FRAMES = 4            # a new palette must hold this many frames in a row

MOTION_GAIN = 4.0             # mean |luma difference| x this ...
BRIGHTNESS_GAIN = 2.0         # ... plus |mean luma change| x this, clipped to 1
ATTACK_S = 0.08               # the energy rises with this time constant
RELEASE_S = 0.6               # and falls with this one
DEFAULT_DT = 1.0 / 30.0       # a frame with no time given is taken as 1/30 s after the last


def to_rgb01(frame: np.ndarray) -> np.ndarray:
    """An HxWx3 (or x4, alpha dropped) frame as float32 0..1, downsampled to MAX_SIDE."""
    a = np.asarray(frame)
    if a.ndim != 3 or a.shape[2] < 3 or a.shape[0] < 1 or a.shape[1] < 1:
        raise ValueError("a frame must be an HxWx3 (or HxWx4) array")
    step = max(1, int(math.ceil(max(a.shape[0], a.shape[1]) / float(MAX_SIDE))))
    a = a[::step, ::step, :3]
    if a.dtype == np.uint8:
        out = a.astype(np.float32) / 255.0
    else:
        out = a.astype(np.float32)
        out = np.nan_to_num(out, nan=0.0, posinf=1.0, neginf=0.0)
        if out.size and float(out.max()) > 1.0:
            out = out / 255.0
    return np.clip(out, 0.0, 1.0)


def _hsv(rgb: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vectorised HSV: hue in degrees 0..360, saturation and value 0..1."""
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    mx = rgb.max(axis=-1)
    mn = rgb.min(axis=-1)
    d = mx - mn
    s = np.where(mx > 0.0, d / np.where(mx > 0.0, mx, 1.0), 0.0)
    safe = np.where(d > 0.0, d, 1.0)
    h = np.where(mx == r, ((g - b) / safe) % 6.0,
                 np.where(mx == g, (b - r) / safe + 2.0, (r - g) / safe + 4.0))
    h = np.where(d > 0.0, h * 60.0, 0.0) % 360.0
    return h, s, mx


def _circ(a: np.ndarray, centre: float) -> np.ndarray:
    d = np.abs(a - centre) % 360.0
    return np.minimum(d, 360.0 - d)


def frame_key_colours(frame: np.ndarray, n: int = 3) -> Tuple[RGBt, ...]:
    """The frame's up to n key colours (0..1 RGB), most used first. White, black
    and near-grey do not count; a frame with none of a colour gives ()."""
    rgb = to_rgb01(frame).reshape(-1, 3)
    total = rgb.shape[0]
    if total == 0 or n <= 0:
        return ()
    h, s, v = _hsv(rgb)
    chroma = (v >= BLACK_V) & (s >= GREY_S)
    n_chroma = int(chroma.sum())
    if n_chroma == 0:
        return ()
    hues, cols = h[chroma], rgb[chroma]
    free = np.ones(hues.shape[0], dtype=bool)
    width = 360.0 / HUE_BINS
    keys: List[Tuple[int, RGBt]] = []
    for _ in range(int(n)):
        if not free.any():
            break
        counts, _edges = np.histogram(hues[free], bins=HUE_BINS, range=(0.0, 360.0))
        # The fullest 30 degree window (a bin and its neighbours, round the wheel).
        window = counts + np.roll(counts, 1) + np.roll(counts, -1)
        centre_bin = int(np.argmax(window))
        lo, hi = (centre_bin - 1) % HUE_BINS, (centre_bin + 1) % HUE_BINS
        sel = [lo, centre_bin, hi]
        weights = counts[sel].astype(float)
        if weights.sum() <= 0:
            break
        # The window's centre as the count-weighted circular mean of its bin centres.
        angles = np.radians((np.array(sel) + 0.5) * width)
        centre = math.degrees(math.atan2(float((weights * np.sin(angles)).sum()),
                                         float((weights * np.cos(angles)).sum()))) % 360.0
        member = free & (_circ(hues, centre) <= CLUSTER_DEG)
        count = int(member.sum())
        free &= ~member
        if count < MIN_FRAME_SHARE * total or count < MIN_CHROMA_SHARE * n_chroma:
            break                               # the rest are too small to be a key
        mean = cols[member].mean(axis=0)
        keys.append((count, (round(float(mean[0]), 4), round(float(mean[1]), 4), round(float(mean[2]), 4))))
    keys.sort(key=lambda k: -k[0])
    return tuple(k for _c, k in keys)


def same_palette(a: Sequence[Sequence[float]], b: Sequence[Sequence[float]]) -> bool:
    """The same key hues (each within the #71 cap's SAME_HUE_DEG), order aside."""
    return CapPalette("a", "", tuple(tuple(k) for k in a)).same_as(  # type: ignore[arg-type]
        CapPalette("b", "", tuple(tuple(k) for k in b)))           # type: ignore[arg-type]


class PaletteTracker:
    """The palette the frames have shown for CONFIRM_FRAMES in a row: one odd frame never changes it."""

    def __init__(self, confirm_frames: int = CONFIRM_FRAMES) -> None:
        self.confirm_frames = max(1, int(confirm_frames))
        self.keys: Tuple[RGBt, ...] = ()
        self.candidate: Tuple[RGBt, ...] = ()
        self.count = 0
        self.changes = 0

    def update(self, reading: Sequence[RGBt]) -> Tuple[RGBt, ...]:
        reading = tuple(reading)
        if not reading:
            return self.keys                        # black, white or grey: neutral
        if not self.keys:
            self.keys, self.candidate, self.count = reading, (), 0
            self.changes += 1
            return self.keys
        if same_palette(reading, self.keys):
            self.candidate, self.count = (), 0      # back to (or still on) the palette
            return self.keys
        if self.candidate and same_palette(reading, self.candidate):
            self.count += 1
        else:
            self.candidate, self.count = reading, 1
        if self.count >= self.confirm_frames:
            self.keys, self.candidate, self.count = reading, (), 0
            self.changes += 1
        return self.keys


def _luma(rgb: np.ndarray) -> np.ndarray:
    return rgb[..., 0] * 0.2126 + rgb[..., 1] * 0.7152 + rgb[..., 2] * 0.0722


class FrameEnergy:
    """Energy 0..1 from motion and brightness change between consecutive frames."""

    def __init__(self) -> None:
        self.level = 0.0
        self.raw = 0.0
        self._prev: Optional[np.ndarray] = None
        self._prev_t: Optional[float] = None

    def update(self, rgb01: np.ndarray, t: Optional[float] = None) -> float:
        luma = _luma(rgb01)
        prev, prev_t = self._prev, self._prev_t
        self._prev = luma
        if t is None:
            t = (prev_t if prev_t is not None else 0.0) + DEFAULT_DT
        self._prev_t = float(t)
        if prev is None or prev.shape != luma.shape:
            return self.level                       # the first frame (or a new size): no change to read
        motion = float(np.abs(luma - prev).mean())
        brightness = abs(float(luma.mean()) - float(prev.mean()))
        self.raw = max(0.0, min(1.0, MOTION_GAIN * motion + BRIGHTNESS_GAIN * brightness))
        dt = float(t) - float(prev_t if prev_t is not None else t)
        if not (0.0 < dt < 5.0):
            dt = DEFAULT_DT
        tau = ATTACK_S if self.raw > self.level else RELEASE_S
        alpha = 1.0 - math.exp(-dt / tau)
        self.level = max(0.0, min(1.0, self.level + alpha * (self.raw - self.level)))
        return self.level


@dataclass(frozen=True)
class FrameReading:
    """What the frames show now: the held palette, this frame's own keys and the energy."""

    keys: Tuple[RGBt, ...]          # the palette, after hysteresis
    frame_keys: Tuple[RGBt, ...]    # this frame's own keys
    level: float                    # energy 0..1
    frames: int
    time: float


class FrameAnalyser:
    """Key colours with hysteresis and an energy estimate, one frame at a time."""

    def __init__(self, n: int = 3, confirm_frames: int = CONFIRM_FRAMES) -> None:
        self.n = int(n)
        self.tracker = PaletteTracker(confirm_frames)
        self.energy = FrameEnergy()
        self.frames = 0
        self.last: Optional[FrameReading] = None

    def update(self, frame: np.ndarray, t: Optional[float] = None) -> FrameReading:
        rgb = to_rgb01(frame)
        own = frame_key_colours(rgb, self.n)
        keys = self.tracker.update(own)
        level = self.energy.update(rgb, t)
        self.frames += 1
        when = float(t) if t is not None else float(self.energy._prev_t or 0.0)
        self.last = FrameReading(keys=keys, frame_keys=own, level=round(level, 4), frames=self.frames, time=when)
        return self.last
