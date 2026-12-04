"""
ILS Intelligent Effects Engine
Main coordinator for all 4 layers:
- Layer 1: Base Intensity (from audio energy)
- Layer 2: Movement (pan/tilt patterns)
- Layer 3: Dimmer Effects (intensity modulation)
- Layer 4: Strobe Effects

Outputs DMX values combining all layers.
"""

import asyncio
import copy
import logging
import math
import time
from collections import deque
from typing import Any, Deque, Dict, Iterable, List, Optional, Callable, Set, Tuple
from dataclasses import dataclass

import numpy as np

from ..audio.energy_reference import GainFreeEnergy

from .fixture_groups import (
    Fixture, FixtureGroup, FixtureGroupManager, create_demo_rig, is_strobe_fixture
)
from .movement_patterns import (
    MovementEngine, MovementType, StaticLook, MovementParams, MOVEMENT_PRESETS
)
from .dimmer_effects import (
    DimmerEngine, DimmerType, DimmerParams, DIMMER_PRESETS, BEAT_PATTERNS
)
from .strobe_controller import (
    StrobeController, StrobeMode, StrobeParams, STROBE_PRESETS, DropStrobeSequence
)
from .color_mapper import (
    ColorMapper, ColorPalette, AudioFeatures, RGB, COLOR_PRESETS
)
from .decision_engine import (
    DecisionEngine, LightingState, AudioState, EffectSelection
)
from .lfo_engine import LFOEngine
from . import live_dimmer
from . import busking, dimmer_auto, dimmer_hits, dimmer_mix, group_dimmer, palette_cap, palettes, showstate
from . import colour_source
from . import move_in_black, movement_link
from . import strobe_safety
from .fixture_groups import fixture_dimmer_curve, strobe_drive_channel
from .selection_order import group_selection
from . import live_library
from . import live_looks
from . import live_moves
from . import live_roles
from . import live_strobe
from ..lighting.section_templates import get_section_template
from ..lighting.fixture_capabilities import get_capability_profile_for_fixture
from ..lighting.movement_patterns import PRO_MOVEMENT_PRESETS

logger = logging.getLogger(__name__)

# Professional lighting modules - imported lazily in __init__ to avoid circular imports
# (lighting modules import from effects submodules, which triggers effects/__init__.py,
#  which imports effects_engine, creating a cycle)


@dataclass
class EffectsConfig:
    """
    Configuration for the effects engine.

    AI BUSKER MODE: By default, auto_mode is enabled so the decision engine
    drives show behavior directly from live audio analysis.
    """
    # Update rate
    fps: float = 60.0

    # Auto-pilot mode (use decision engine)
    auto_mode: bool = True

    # Manual overrides
    manual_movement: Optional[MovementType] = None
    manual_dimmer: Optional[DimmerType] = None
    manual_strobe: Optional[StrobeMode] = None
    manual_static_look: Optional[StaticLook] = None

    # BPM (from audio or manual)
    bpm: float = 128.0

    # Color palette
    palette: ColorPalette = ColorPalette.EDM

    # Enable layers
    movement_enabled: bool = True
    dimmer_enabled: bool = True
    strobe_enabled: bool = True
    color_enabled: bool = True
    movement_music_reactive: bool = False
    movement_rotation_bars: int = 16

    # Color stability - lock palette per song
    lock_palette_per_song: bool = True
    silence_threshold: float = 0.02  # RMS below this = silence
    silence_duration_for_song_change: float = 1.5  # Seconds of silence = new song

    # Idle look: what the room shows once the music has been gone a long time.
    # Shorter silences (a breakdown, a track change) stay black. Zero or less
    # switches the idle look off. See `_idle_look_step`.
    idle_look_after_seconds: float = 60.0
    idle_look_fade_seconds: float = 3.0       # how long the look takes to arrive
    idle_look_name: str = "warm_amber"        # one of `_IDLE_LOOKS`
    idle_look_level: float = 0.35             # dimmer the look sits at, 0-1
    # Sound has to stay above the threshold this long to count as music coming
    # back. A cough into an open mic or a cable click does not drop the look.
    idle_look_resume_seconds: float = 0.5

    # Move-In-Black (MIB)
    mib_enabled: bool = True
    mib_transition_ms: int = 450
    mib_pan_tilt_threshold: float = 28.0  # DMX-value delta threshold

    # ML target gating for section/genre driven movement target changes
    # (stabilizes pan/tilt target behavior when confidence jitters)
    ml_target_gating_enabled: bool = True

    # Genre switch gate
    ml_genre_confidence_on: float = 0.48
    ml_genre_confidence_off: float = 0.40
    ml_genre_consecutive_frames: int = 3
    ml_genre_min_hold_ms: int = 600
    ml_genre_min_confidence_delta: float = 0.08

    # Section switch gate
    ml_section_confidence_on: float = 0.58
    ml_section_confidence_off: float = 0.50
    ml_section_consecutive_frames: int = 2
    ml_section_min_hold_ms: int = 350
    ml_section_min_confidence_delta: float = 0.06

    # Safety constraints (research-aligned defaults, runtime configurable)
    strobe_hz_cap: float = 24.0
    strobe_max_duty_cycle: float = 0.42
    strobe_burst_max_s: float = 0.70
    strobe_refractory_s: float = 0.16
    audience_intensity_cap: float = 1.00
    movement_when_bright: bool = True
    bright_movement_dimmer_threshold: float = 0.82
    bright_movement_pan_tilt_cap_deg: float = 55.0

    # Research-pack runtime context flags
    accessibility_mode: str = "no_strobe"     # no_strobe | conservative | performance
    venue_mode: str = "concert"               # theatre | broadcast | corporate | concert | club
    # Seed for the look library's weighted-random choices. None seeds from the
    # system, so no two nights are alike; a number replays the same show from
    # the same music, which is how a change is compared before and after.
    look_seed: Optional[int] = None
    # Whether a look's own dimmer effect and chase style shape the beams
    # (live_dimmer). Off, every look is lit by the renderer's one chase, as it
    # was before; that is also what a look is measured against.
    look_dimmer_effects: bool = True
    # Whether a look's strobe mode may slow the drop strobe to a musical rate
    # (live_strobe). It can only ever lower the rate asked for, inside the
    # window the renderer already strobes in, under `strobe_hz_cap` as before.
    # Off, every drop strobes at the renderer's own rate.
    look_strobe_modes: bool = True
    # D5: during playback the show picks and switches the group dimmer effects
    # itself, from the section and the energy (dimmer_auto). Off, the look's
    # own intensity runs as before; operator-started group effects work either way.
    auto_dimmer_effects: bool = True
    camera_mode: bool = False
    major_change_min_bars: int = 2
    # D12: a mirror of `EffectsEngine.venue_style` (club | stage), for readers that
    # only see the config, such as the accent governor. The engine keeps it in step.
    venue_style: str = "club"


@dataclass
class _TargetGateState:
    """Runtime gating state for categorical ML targets (genre/section)."""

    current: Optional[str] = None
    current_confidence: float = 0.0
    pending: Optional[str] = None
    pending_count: int = 0
    last_accept_time: float = -999.0


def _travel(fixture, attribute: str) -> float:
    """Degrees of travel on an axis; 0 means the fixture cannot move it."""
    try:
        return float(getattr(fixture, attribute, 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0


# === Phase-locked musical clock ============================================
# Tempo hypotheses for the onset-envelope comb, spaced 0.6% apart across the
# range the renderer is willing to run its motion at.
_CLOCK_MIN_BPM = 60.0
# Above the fastest tempo the show must hold (200), with room for the comb's
# peak to have a neighbour on both sides. At 190 a 200 BPM track could only be
# held at half time, and the clamp at the top made the clock wander 98-103 and
# step to 190 and back.
_CLOCK_MAX_BPM = 210.0
_CLOCK_BIN_RATIO = 1.006
_CLOCK_CAND_BPM = _CLOCK_MIN_BPM * np.power(
    _CLOCK_BIN_RATIO, np.arange(int(math.log(_CLOCK_MAX_BPM / _CLOCK_MIN_BPM) / math.log(_CLOCK_BIN_RATIO)) + 1)
)
_CLOCK_CAND_F = _CLOCK_CAND_BPM / 60.0
_CLOCK_LOG_CAND = np.log(_CLOCK_CAND_BPM)
# Human tempo preference curve: without it a strongly accented backbeat wins the
# comb at half the real tempo and the whole show runs in double time.
_CLOCK_PRIOR = np.exp(-0.5 * ((_CLOCK_LOG_CAND - math.log(124.0)) / 0.55) ** 2)

_CLOCK_COMB_TAU = 2.0        # s, memory of the tempo comb
_CLOCK_PHASE_TAU = 2.0       # s, memory of the phase detector
_CLOCK_KP = 0.40             # share of the phase error corrected per beat
# Share of the phase error fed to the period per beat. Small, because the phase
# error is not only tempo error: analysis blocks (~21.5 a second) do not divide
# the beat, so where an onset falls inside its block drifts in a slow sawtooth
# of about +-0.05 beat. At 0.10 the period followed that sawtooth, and a steady
# 128 BPM input read anywhere from 127.0 to 129.6. The tempo itself comes from
# the comb, interpolated between its bins (`_beat_clock_adopt`), so the loop
# only trims what is left. Just after the clock takes a tempo, that tempo can
# be a bin or two out (the comb has only a couple of seconds behind it), so
# the gain starts higher and decays to the steady one over a few seconds.
_CLOCK_KI = 0.01
_CLOCK_KI_PULL_IN = 0.09
_CLOCK_KI_PULL_IN_TAU_S = 4.0
# Two tempi this close (natural log, about 2%: three bins) are one tempo. A
# challenger inside it is not adopted; the trim follows the comb there instead.
_CLOCK_SAME_TEMPO_LOG = 0.02
_CLOCK_TRIM_BINS = 3
_CLOCK_TRIM_TAU_S = 16.0
# The trim follows a comb peak only when it stands at least this share above
# the lowest score within the trim's reach.
_CLOCK_TRIM_MIN_CONTRAST = 0.02
# One block arriving at or before the last one is a timing artefact (the
# monotonic clock ticks every 15.6 ms on Windows, and the audio thread reads
# the frame time while the render thread moves it), not a restarted stream.
# Only a step back by more than this is a new time base.
_CLOCK_BACKWARDS_RESET_S = 1.0
_CLOCK_MAX_SLEW = 0.5        # correction may not exceed half the nominal rate,
                             # which is what keeps the clock monotonic
_CLOCK_CONF_MIN = 0.08
_CLOCK_CONF_GOOD = 0.35
_CLOCK_ACQUIRE_FLOOR = 0.12
# The clock takes a tempo from the comb only when the comb has a peak: its best
# score must stand this share above its median. With one onset, or a level that
# barely moves (a pad, a swell, a flat feed), every bin scores the same and the
# argmax is the tempo prior's own peak, 124 BPM: a steady 174 BPM feed was
# "acquired" at 124.9 two seconds in. Measured at acquisition, kicks at 70-200
# BPM give 0.47-0.70; flat and swelling input 0.00-0.02.
_CLOCK_ACQUIRE_MIN_CONTRAST = 0.10
# And the tempo it takes must be a peak of the comb itself, not only of the
# comb times the prior: a slow swell in level gives a comb that falls away
# from its lowest bin, and the prior turns that slope into a "best" tempo
# near 120. The bin must be at least as high as both neighbours and stand
# this share above the lowest score within `_CLOCK_PEAK_SPAN` (natural log,
# about 15%) of it. Kicks measure 0.75-0.9 here.
_CLOCK_PEAK_SPAN = 0.15
_CLOCK_PEAK_MIN_CONTRAST = 0.25
# The comb is weak while its onset mass is under this share of its peak over
# the last half minute or so (`_CLOCK_NORM_PEAK_TAU_S`): it has decayed through
# a breakdown and the beats are only coming back.
_CLOCK_WEAK_COMB = 0.3
_CLOCK_NORM_PEAK_TAU_S = 30.0
_CLOCK_EVIDENCE_S = 2.0
_CLOCK_CHALLENGE_RATIO = 1.10
_CLOCK_CHALLENGE_S = 0.20
_CLOCK_HARMONIC = 0.50
_CLOCK_REPORTED_WEIGHT = 0.12
# When the analyser publishes a confidence with its tempo it has heard the drums
# (`TempoTracker`) and is saying which metrical level the music is at, which a
# loudness comb cannot tell: two-step drum and bass reads at 3/4 of its tempo
# here and hip-hop at double. It then picks the level; see `_beat_clock_observe`.
_CLOCK_TEMPO_WIDTH = 0.03    # natural-log units, about 3%
# Metrical relatives of the comb's own tempo the analyser may move it to, and
# how close (natural log) one must be to the analyser's tempo to count.
_CLOCK_LEVEL_RATIOS = (1.0, 2.0, 0.5, 4.0 / 3.0, 0.75, 1.5, 2.0 / 3.0)
_CLOCK_LEVEL_MATCH = 0.06
# The comb must hear at least this share of its strongest pulse at the level the
# analyser names before the clock takes its phase from there.
_CLOCK_LEVEL_MIN_SHARE = 0.25
# #68: on real records the loudness comb's best peak is often not the beat. It
# re-took 160 and 107 (5:4 and 5:6) on a 128 BPM record whose analyser said
# 128 at full confidence, and 120, 150 and 180 on an 80 BPM one, 55-83 times
# in 150 s: none of those are relatives a ratio list could refuse. So once a
# drum-aware analyser has been trusted on a tempo (its confidence reached
# this since it last named it), that tempo anchors the clock: no comb
# challenger is taken while the clock holds it, and away from it the only
# challenger is the anchor itself. The trust is remembered while the analyser
# names the same tempo, through stretches where its confidence reads 0 (20 s
# and more on the 80 BPM record), as the tracker itself holds the tempo then.
# A real change the comb does not hear plainly (see `_CLOCK_RELEASE_STRENGTH`)
# is followed when the analyser publishes it: 4.0-4.5 s on synthetic
# 128 <-> 174 (as before #68), but 16-26 s on a hard cut from Pixelland to
# Exit the Premises, where the old clock reached 128 in 3.4 s and then kept
# re-taking 160 and 190. The clock follows within 0.2 s of the analyser.
_CLOCK_ANCHOR_TRUST = 0.35
# Within this (natural log, about 2%) of the anchor the clock is at it: the
# trim and the phase loop may move the rate only inside it. The analyser's
# tempo is good to 0.1 BPM on real records; the comb's peak near a slow
# tempo can be a slope, and adopting its edge parked 80 at 77 or 82.
_CLOCK_ANCHOR_BAND = 0.02
# But D6 re-locks a real change within 2 s, and the analyser takes 3-4 s to
# publish one, its confidence still full on the old tempo. So the comb
# overrules the anchor when it is unambiguous: a peak this strong (its score
# over the comb's onset mass), the held tempo fallen under
# `_CLOCK_RELEASE_HELD_SHARE` of the best, and the new tempo no metrical
# relative of the anchor (`_CLOCK_LEVEL_RATIOS`), for `_CLOCK_CHALLENGE_S`
# like any challenge. Measured on the five real records (150 s each) where
# the old clock challenged: best peaks 0.52 (Raving Energy), 0.60 (Exit the
# Premises) and 0.75 (Rhinoceros) at most; Electrodoodle's loud 120 grid
# reaches 1.17 but at relatives of 80, and passed this test once in 150 s
# (150 at 68.6 s). The musical 128 -> 150 change passes at +1.78 s with a
# 0.91 peak (the old clock took it at +1.76 s): the margin is thin.
_CLOCK_RELEASE_STRENGTH = 0.85
_CLOCK_RELEASE_HELD_SHARE = 0.6
# After overruling it, the anchor is set aside this long, the time the
# analyser takes to publish a real change; if it still names the old tempo
# then, the clock goes back to it.
_CLOCK_OVERRULE_S = 4.0


def _finite_or_none(value) -> Optional[float]:
    """A finite, non-negative float, or None (backlog #61 inputs never raise)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, number) if math.isfinite(number) else None


def _finite_signed_or_none(value) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return max(-120.0, min(120.0, number)) if math.isfinite(number) else None


def _unit_or_none(value) -> Optional[float]:
    number = _finite_or_none(value)
    return None if number is None else min(1.0, number)


def _clock_relative(a: float, b: float) -> bool:
    """Whether two tempi are metrical levels of one another."""
    return any(abs(math.log(a / (b * r))) < _CLOCK_TEMPO_WIDTH for r in _CLOCK_LEVEL_RATIOS)


def _clock_is_peak(score: np.ndarray, index: int) -> bool:
    """Whether comb bin `index` is on a real peak; see `_CLOCK_PEAK_MIN_CONTRAST`.

    The prior can move the weighted best a bin or so off the comb's own
    maximum, so the maximum may lie within two bins of `index`. On a slope
    the highest of those five bins is at their edge, and that is no peak.
    """
    lo, hi = max(0, index - 2), min(len(score), index + 3)
    near = lo + int(np.argmax(score[lo:hi]))
    if (near == lo and lo > 0) or (near == hi - 1 and hi < len(score)):
        return False
    top = float(score[near])
    if top <= 0.0:
        return False
    span = np.abs(_CLOCK_LOG_CAND - _CLOCK_LOG_CAND[near]) < _CLOCK_PEAK_SPAN
    return (top - float(score[span].min())) >= _CLOCK_PEAK_MIN_CONTRAST * top
_CLOCK_LOG_GAIN = 40.0
# Section detection is deliberately level-invariant, so a ballad has the same relative
# dynamics as a club track and would earn the same accents. Absolute level is what
# separates them: measured across the synthetic material, sparse acoustic playing peaks
# near 0.08 of full scale here and dance material sits above 0.25.
ACCENT_ABSOLUTE_FLOOR = 0.12
# One analysis block of RMS is a boxcar ending at the callback, and a percussive
# attack spills into the block after the one it starts in, so the positive
# difference of two blocks reports an attack about 0.7 of a block late.
_CLOCK_ONSET_LEAD = 0.20

# How long the drop look may hold the white strobe open once a drop commits.
# Shorter than the detector's own drop hold, so the flash is the front of the
# drop rather than the whole of it. It is still clamped by `strobe_hz_cap` and
# only reaches a fixture while the accent governor has strobing armed.
_SECTION_DROP_STROBE_S = 1.55

# `strobe_hz_cap` is a promise about flashes per second, and the grid frequency
# is not the same number. The flash predicate is `(t * hz) % 1 < duty` gated by
# a window that opens on a musical event, so the partial flash at the moment the
# window opens is an onset the grid never scheduled: a window opening just
# before a grid edge delivers `1 + floor(hz + duty)` onsets in its first second.
# Driven at a nominal 3.0 Hz with a 0.34 duty the rig measured four flashes in
# one second on the drop track - the general-audience limit, breached. Keeping
# `hz + duty` strictly under the cap keeps the delivered count inside it.
_STROBE_HZ_STRICT_MARGIN = 0.06

# Drop anticipation. The build is recognised many bars before the drop lands and
# dance music puts the drop on a phrase boundary, so `SectionManager.drop_prediction`
# can name the instant long before the reactive detector is willing to. The
# response is split by what being wrong costs.
#
# The dip is speculative. A short darkening a beat or two before the projected
# downbeat reads as musical intent when no drop arrives, and it is the contrast
# that makes a real one land.
_DROP_DIP_LEAD_BEATS = 2.0
_DROP_DIP_DEPTH = 0.55
_DROP_DIP_MIN_CONFIDENCE = 0.50
# Confirmation that never comes gives the build its level back over a bar, which
# is a fade rather than a snap.
_DROP_DIP_RECOVER_BARS = 1.0
# Backlog #62: a fixed-rate fade still stacks on the look's own motion. On a
# smoothly pulsing build the release adds `level * rate` to every rising frame,
# so the recovery became the biggest jump the rig made. That was hidden until
# #59: on a feed with no periodic onsets the old beat clock locked anyway, and
# the build then flashed on every beat. The release is now paced by the look.
# The rig may rise no faster than the look's own steepest recent rise (or than
# the plain one-bar fade would on a still look). Pacing may only slow the fade,
# never speed it: the whole dip takes at least the one-bar fade to come back,
# which is always longer than a beat, so a release can never read as a snap.
# (1.5 was tried and gave the musical build's dip back in 0.72 s.)
_DROP_DIP_RELEASE_MAX_RATE = 1.0
# Share of the look's steepest rise kept in hand, because the release is decided
# before this frame's look is rendered and works from last frame's slope.
_DROP_DIP_RELEASE_MARGIN = 0.05
# How long the look's steepest rise is remembered: about a phrase at 128 BPM.
# A flash many bars ago does not license a jump now.
_DROP_DIP_RISE_MEMORY_S = 8.0
# Termination: a look that only rises (a swell) leaves the paced release almost
# no room. After this many bars of releasing, the plain fade is the floor.
_DROP_DIP_RELEASE_TIMEOUT_BARS = 2.0
# The dip may not deepen faster than its own approach ramp - full depth over the
# two beats of lead. Without a bound in this direction any discontinuity in the
# projected instant, or confidence crossing the arming threshold, steps the whole
# rig in a single frame; `_clock_bar_offset` is allowed to move three beats once
# every eight bars, which is exactly such a discontinuity.
_DROP_DIP_ONSET_LEAD_BEATS = _DROP_DIP_LEAD_BEATS

# The hit is confirmed. Full level waits for the audio to agree, inside this much
# either side of the projected downbeat, and to keep agreeing for `DWELL`. One
# 60 fps sample of a decaying transient is not a drop: a lone kick over a quiet
# pad reads as almost pure bass for exactly as long as the kick rings, and
# measures 0.98 on the harness's own build/impact/breakdown.
_DROP_CONFIRM_WINDOW_S = 0.35
_DROP_CONFIRM_DWELL_S = 0.05
# What agreement means. Every term is measured against something this programme
# is already doing, so all of them read the same at -12 dB as at +9 dB:
#
# * the low end the build filtered out is back, against the build's own bass
#   reference. A build whose low end is already up moves it a couple of
#   hundredths across its own phrase boundary; only a drop moves it by
#   `AccentPosture.bass_step`, the same jump the accent governor calls a drop.
# * the moment is louder than this build has been. Measured as a ratio to the
#   build's own energy rather than against an absolute floor: `energy` is a
#   multiple of the input level, so any absolute term makes the confirmation a
#   function of the fader position. Measured across the harness drop track the
#   real drop steps the build's energy by 1.42x at -12, -6 and 0 dB and by 1.26x
#   at +9 dB, where the analyser's own ceiling compresses it; a moderate one-shot
#   over a decaying build reaches 1.07x.
# * the programme is loud in its own normalised terms.
#
# None of that is the detector's drop rule, which also weighs level, fast-band
# z-score, rise and a refractory against its running centre and spread. This is
# a narrower, cheaper question - "did the thing the projection predicted actually
# happen?" - asked only inside a window the projection already chose, and its
# answer opens a sustained level and nothing else. Accents stay with the detector.
_DROP_CONFIRM_BASS_STEP = 0.25
_DROP_CONFIRM_HEADROOM = 0.45
_DROP_CONFIRM_BASS_FLOOR = 0.45
_DROP_CONFIRM_ENERGY_STEP = 1.15
# How fast those references forget a peak, in level per second.
_DROP_BASS_REF_DECAY = 0.25
_DROP_ENERGY_REF_DECAY = 0.25
# `StreamingSectionDetector._DROP_MIN_PROGRAMME`, restated so the render path
# refuses a confirmation the detector itself would refuse on this term. A steady
# noise floor normalises to 0.5 whatever its level, so it never clears this. It
# is also re-asked on every frame of the anticipated window: a window opened by
# evidence has to close when the evidence goes away, and a build that impacts and
# then breaks down falls back under this within a few frames.
_DROP_CONFIRM_MIN_PROGRAMME = 0.60

# The drop bed. Every level in this renderer is a multiple of energy, and energy
# peaks near a third of full scale on real programme, so a drop rendered as
# `energy x 1.0` was no brighter than the verse it followed - which is why the
# drop used to read as a strobe rather than as a bigger room. This is the
# multiple that makes it bigger; the ceiling leaves the accents somewhere to go.
_DROP_SUSTAIN_GAIN = 2.6
_DROP_SUSTAIN_CEILING = 0.80
# How fast the rig crosses from the section's own level to that bed. The dip is
# there to make the contrast as large as possible, so without a bound the
# dip-to-commit step is the largest luminance transient the show makes - and it
# is one no strobe rule can see, because it is not a flash. At this rate the
# crossing takes an eighth of a second and no single frame moves the rig further
# than the reactive path already does at its own section boundary.
_DROP_BED_RISE_PER_S = 8.0

# Looks change on phrase lines rather than on a bar-count modulo. A phrase is
# counted from the last section change, because the section detector commits
# on bar lines and dance music changes section on phrase lines; without a
# locked clock there is no grid and the old two-bar rotation stands.
_PHRASE_BARS = 8
_PHRASE_BAR_LEAD = 0.1

# Audio loss. Music that was playing and then stops arriving at all (device
# unplugged, capture thread dead, analyser stalled) is not the end of the night,
# so the room crosses to a dim ambient look instead of freezing on stale
# analysis or going black. Digital silence that keeps arriving is different: it
# is the music stopping, and the zero floor still takes the rig dark.
_AUDIO_LOSS_AFTER_S = 2.0
_AMBIENT_HOLD_LEVEL = 0.30
_AMBIENT_FADE_IN_S = 3.0
_AMBIENT_FADE_OUT_S = 1.0
_AMBIENT_DRIFT_HZ = 0.05      # one slow sweep every twenty seconds
_AMBIENT_PAN_DEG = 10.0
_AMBIENT_TILT_DEG = 6.0

# Idle look. Silence that keeps arriving is the music stopping, and for a
# breakdown or a track change the rig stays dark. After a long silence
# (`idle_look_after_seconds`) nobody is waiting for a drop any more: the set is
# over or has not begun, and a black room reads as a system that is switched
# off. The rig then fades to one of these, and back out when music returns.
#
# Each look is a colour, the extra emitters that go with it, and whether the
# heads drift. None of them strobes or moves at tempo. A colour of None is the
# song's own colour, the look the ambient hold shows.
_IDLE_LOOKS = {
    "warm_amber": {"rgb": (1.0, 0.55, 0.12), "amber": 1.0, "white": 0.0, "drift": False},
    "warm_white": {"rgb": (1.0, 0.78, 0.52), "amber": 0.3, "white": 0.5, "drift": False},
    "cool_blue": {"rgb": (0.12, 0.32, 1.0), "amber": 0.0, "white": 0.0, "drift": False},
    "song_colour": {"rgb": None, "amber": 0.0, "white": 0.0, "drift": True},
}
_IDLE_LOOK_DEFAULT = "warm_amber"
_IDLE_FADE_OUT_S = 1.0
# The longest quiet gap that is still inside the music: the space between the
# hits of a kick playing on its own, a rest, a held breath.
_IDLE_GAP_S = 2.0
# Emitters the renderers do not write every frame. The idle look takes them
# over while it is up and puts back what it found.
_IDLE_HELD_ATTRS = ("strobe", "white", "amber", "uv", "lime", "indigo")
# The renderer's own chase breathes with the beat between this and 1.10 of a
# head's share.
_CHASE_BUMP_LOW = 0.88
# Every fixture's share of the moment's energy in a breakdown.
_BREAKDOWN_LEVEL = 0.40

# Club style, from the trained genre model. Energy and sections still decide how
# big, how bright and how fast the show is; a style only leans the colours and
# the character of the movement, the way an operator plays a techno room colder
# and tighter than a house room. `speed` and `amp` scale the section's own
# movement speed and size, `patterns` leans the look library toward looks that
# move in those ways (they are made likelier, never the only choice; see
# live_library), `palettes` are the song palettes cycled through.
_CLUB_STYLE_LOOKS = {
    # `patterns` are movements from live_looks, and only ones the look library
    # uses: a movement no look performs would lean toward nothing.
    "house": {"palettes": (ColorPalette.HOUSE, ColorPalette.POP), "speed": 1.0, "amp": 1.0,
              "patterns": ("fan_circle_ripple", "columns_circle_unison", "fan_sweep_unison", "fan_sweep_rows",
                           "centre_fly_fan", "fan_tilt_unison")},
    "techno": {"palettes": (ColorPalette.TECHNO, ColorPalette.EDM), "speed": 1.15, "amp": 0.85,
               "patterns": ("columns_tilt_rows", "columns_tilt_ripple", "cross_tilt_unison", "centre_fly_fan",
                            "cross_hold", "columns_sweep_unison")},
    "dnb": {"palettes": (ColorPalette.DUBSTEP, ColorPalette.TECHNO), "speed": 1.25, "amp": 1.1,
            "patterns": ("cross_tilt_unison", "columns_tilt_ripple", "cross_circle_rows", "centre_fly_fan",
                         "columns_fly_fan", "cross_hold")},
    "trance": {"palettes": (ColorPalette.EDM, ColorPalette.AMBIENT), "speed": 0.9, "amp": 1.15,
               "patterns": ("fan_circle_ripple", "centre_fly_fan", "fan_sweep_unison", "columns_circle_unison",
                            "fan_tilt_unison", "columns_sweep_ripple")},
    "edm": {"palettes": (ColorPalette.EDM, ColorPalette.DUBSTEP), "speed": 1.0, "amp": 1.0,
            "patterns": None},
    "hip_hop": {"palettes": (ColorPalette.HIP_HOP, ColorPalette.ROCK), "speed": 0.8, "amp": 0.85,
                "patterns": ("columns_tilt_rows", "centre_tilt_unison", "cross_tilt_unison", "fan_sweep_unison",
                             "cross_hold", "fan_tilt_unison")},
    "latin": {"palettes": (ColorPalette.HOUSE, ColorPalette.POP), "speed": 0.9, "amp": 1.05,
              "patterns": ("fan_sweep_unison", "fan_circle_ripple", "columns_circle_unison", "columns_sweep_unison",
                           "fan_sweep_rows", "fan_tilt_unison")},
    "afro": {"palettes": (ColorPalette.HOUSE, ColorPalette.HIP_HOP), "speed": 0.9, "amp": 1.0,
             "patterns": ("fan_sweep_unison", "columns_circle_unison", "columns_sweep_unison", "columns_tilt_rows",
                          "fan_sweep_rows", "columns_tilt_ripple")},
    "open_format": {"palettes": (ColorPalette.POP, ColorPalette.HOUSE), "speed": 1.0, "amp": 1.0,
                    "patterns": None},
    "rock": {"palettes": (ColorPalette.ROCK, ColorPalette.POP), "speed": 1.05, "amp": 1.0,
             "patterns": ("columns_tilt_rows", "cross_tilt_unison", "fan_sweep_unison", "cross_circle_rows",
                          "columns_fly_fan", "fan_tilt_unison")},
    "lounge": {"palettes": (ColorPalette.AMBIENT, ColorPalette.HOUSE), "speed": 0.7, "amp": 0.7,
               "patterns": ("centre_tilt_unison", "columns_tilt_ripple", "fan_sweep_unison", "columns_circle_unison",
                            "columns_sweep_ripple", "fan_tilt_unison")},
}
# A style is adopted after this many fresh, agreeing answers at or above this
# confidence (the model answers every 5 s, so about 15 s of agreement). A
# DJ blend or one odd window does not recolour the room.
_CLUB_STYLE_MIN_CONFIDENCE = 0.55
_CLUB_STYLE_VOTES = 3


class EffectsEngine:
    """
    Main effects engine coordinating all layers.
    """

    # Longest step update() will take from its own clock.
    MAX_FRAME_DELTA = 0.5

    def __init__(self, config: EffectsConfig = None):
        self.config = config or EffectsConfig()

        # Initialize components
        self.fixtures = create_demo_rig()
        self.movement = MovementEngine()
        self.dimmer = DimmerEngine()
        self.strobe = StrobeController()
        self.color = ColorMapper(self.config.palette)
        self.decision = DecisionEngine()

        # Drop sequence handler
        self.drop_sequence = DropStrobeSequence(self.strobe)

        # State
        self.running = False
        self._run_task = None
        self.time = 0.0
        # Monotonic: an NTP step when the venue network comes up moved the wall
        # clock by an hour, which made one frame's delta huge or negative.
        self.last_update = time.monotonic()

        # Audio state
        self.audio_features = AudioFeatures()
        self.audio_state = AudioState()

        # DMX output callback
        self._dmx_callback: Optional[Callable[[int, List[int]], None]] = None
        self._emitted_universes: Set[int] = set()
        self._release_callback: Optional[Callable[[int], None]] = None
        # Operator intensity controls. Both are applied at the render step, after
        # every effect layer has written its levels, so nothing the show does
        # can outvote them: a latched blackout stays black until it is released.
        self._grand_master: float = 1.0
        # kind -> (preset name, the copy a layer holds); see _take_preset.
        self._held_presets: Dict[str, tuple] = {}
        self._blackout_latched: bool = False
        # The stage in front of the wire, once one is attached. From then on it
        # holds the master and the blackout latch for every writer, not just
        # this one, and the engine renders at full and leaves the scaling to it.
        self._output_stage = None
        self._output_stage_patch_key = None
        # D9b: fixture id to the non-linear dimmer curve the stage puts on it.
        self._fit_curves: Dict[str, str] = {}
        self._output_held = False

        # Beat tracking
        self.beat_count = 0
        self.last_beat_time = 0.0

        # Phase-locked musical clock. `beat_phase` is 0 on the beat and
        # `bar_phase` 0 on the downbeat; both are published for readers.
        self.beat_phase = 0.0
        self.bar_phase = 0.0
        self._clock_beats = 0.0
        self._clock_period = 60.0 / max(1.0, float(self.config.bpm))
        self._clock_locked = False
        self._clock_conf = 0.0
        self._clock_pending = 0.0
        self._clock_absorbed = 0.0
        self._clock_hop = 1.0 / 21.5
        self._clock_last_audio_t: Optional[float] = None
        self._clock_prev_loudness = 0.0
        self._clock_evidence = 0.0
        self._clock_challenge = 0.0
        # When the clock last took a tempo from the comb; see _CLOCK_KI_PULL_IN.
        self._clock_adopted_at = -1.0e9
        self._clock_comb = np.zeros(len(_CLOCK_CAND_F), dtype=np.complex128)
        self._clock_comb2 = np.zeros(len(_CLOCK_CAND_F), dtype=np.complex128)
        self._clock_comb_norm = 1e-9
        self._clock_norm_peak = 1e-9
        self._clock_zp = 0j
        self._clock_zp_norm = 1e-9
        self._clock_bar_offset = 0
        self._clock_bar_votes = [0.0, 0.0, 0.0, 0.0]
        self._reported_tempo_confidence: Optional[float] = None
        self._clock_anchor_bpm: Optional[float] = None
        self._clock_anchor_trust = 0.0
        self._clock_overruled: Optional[Tuple[float, float]] = None   # (anchor bpm, until)
        self._clock_bar_moved_at = -1.0e9
        self._clock_last_beat_number: Optional[int] = None

        # Song change detection for color palette locking
        self._silence_start_time: Optional[float] = None
        self._current_song_palette: ColorPalette = self.config.palette
        self._palette_locked: bool = False
        self._palette_version: int = 1
        self._available_palettes = list(ColorPalette)
        self._palette_index = 0
        self._song_transition_marker: Optional[str] = None
        self._pending_palette_reseed: bool = False
        self._pending_palette_reseed_at: float = 0.0
        self._last_palette_reseed_time: float = -999.0

        # White strobe flash state
        self._white_strobe_flash = False
        self._white_strobe_decay = 0.0
        self._last_drop_strobe_time: float = -999.0
        self._safety_events: List[Dict] = []
        self._safety_event_last_time: Dict[str, float] = {}

        # Section template engine
        self._section_templates_enabled = True
        self._current_section_template_key: Optional[str] = None
        self._current_section_intensity_scale: float = 1.0
        self._song_home_section: Optional[str] = None
        self._song_home_template = None

        # True backend MIB state machine (per fixture)
        self._mib_states: Dict[str, Dict] = {}

        # Thread-safe fixture state snapshot for WebSocket readers
        self._fixture_state_lock = asyncio.Lock()
        self._fixture_state_snapshot: List[Dict] = []

        # LFO Engine (grandMA2-style effects) - initialized separately via set_lfo_engine
        self._lfo_engine: Optional[LFOEngine] = None

        # Professional lighting modules (lazy imports to avoid circular dependency)
        from ..lighting.genre_profiles import GenreProfileManager
        from ..lighting.section_manager import SectionManager
        from ..lighting.movement_patterns import ProMovementEngine
        from ..lighting.pro_effects import ProEffects
        from ..lighting.key_lighting import KeyLightingManager
        from ..lighting.beam_pattern_library import (
            BeamPatternName,
            FOCUS_POINT_ANCHORS,
            SymmetryMode,
            build_pattern_params,
        )
        from ..lighting.beam_scene_state_machine import BeamSceneStateMachine
        from ..lighting.beam_look_scheduler import BeamLookScheduler, BEAM_LOOK_LIBRARY

        self.genre_manager = GenreProfileManager()
        self.section_manager = SectionManager(bpm=self.config.bpm)
        self.pro_movement = ProMovementEngine()
        self.pro_effects = ProEffects(bpm=self.config.bpm)
        self.key_lighting = KeyLightingManager()

        # Beam pattern library + scene timing state machine (pro movement layer)
        self._beam_pattern_enum = BeamPatternName
        self._beam_symmetry_enum = SymmetryMode
        self._beam_focus_anchors = FOCUS_POINT_ANCHORS
        self._beam_scene_machine = BeamSceneStateMachine(initial_pattern=BeamPatternName.CENTER_FOCUS_HOLD)
        self._beam_look_scheduler = BeamLookScheduler()
        self._beam_look_library = BEAM_LOOK_LIBRARY
        self._active_beam_look = self._beam_look_scheduler.active_look
        self._build_pattern_params = build_pattern_params
        self._clocked_symmetry_look_cycle = ["opposing_sweeps", "fan", "crisscross"]
        self._clocked_symmetry_preset_cycle = [
            "mirror_slow",
            "split_sweep_slow",
            "tilt_cross_home",
            "figure_8_chase",
            "circle_spread",
            "tilt_wave_slow",
            "mirror_fast",
        ]
        self._clocked_symmetry_active_preset: Optional[str] = None
        self._clocked_chase_cycle = [
            ("forward", "whole", 1, 0, 0.88),
            ("backward", "whole", 1, 0, 0.88),
            ("forward", "half", 1, 0, 0.92),
            ("backward", "half", 1, 0, 0.92),
        ]
        self._clocked_chase_active_index: int = -1
        self._clocked_chase_last_intensity: float = -1.0
        self._smoothed_movement_bpm: float = float(self.config.bpm)
        self._smoothed_valence: float = 0.5
        self._smoothed_arousal: float = 0.5
        self._white_accent_level: float = 0.0
        self._drop_candidate_frames: int = 0
        self._last_forced_drop_time: float = -999.0
        self._prev_energy: float = 0.0
        self._prev_bass: float = 0.0
        self._busker_section_hint: str = "verse"
        self._busker_drop_until: float = -999.0
        self._busker_last_section_change_time: float = -999.0
        self._busker_low_energy_accum: float = 0.0
        self._rebuild_busker_enabled: bool = True
        self._programme_level: Optional[float] = None
        # Backlog #61: the analyser's gain-free tier energy, None from a source without one.
        self._tier_energy: Optional[float] = None
        self._energy_relative: Optional[float] = None
        # Backlog #63: the analyser's send-corrected level, None from a source without one.
        self._level_energy: Optional[float] = None
        self._detector_raw: Optional[float] = None   # backlog #64: unclipped raw level
        self._energy_reference_db: Optional[float] = None
        self._gain_offset_db: float = 0.0
        self._level_jump: bool = False
        # A detector drop named while the level was jumping is shown as a chorus
        # until the detector leaves it (backlog #61).
        self._drop_vetoed: bool = False
        self.drops_vetoed: int = 0
        # The section detector's last frames, replayed after a fader move.
        self._detector_tape: Deque = deque()
        self._detector_offset: float = 0.0
        self._rebuild_section: str = "verse"
        self._rebuild_section_changed_at: float = 0.0
        self._rebuild_drop_until: float = -999.0
        # Operator Drop/Buildup on the autopilot: the section to show, until when,
        # and what follows it (a buildup lands on a drop).
        self._operator_section: Optional[str] = None
        self._operator_section_until: float = -999.0
        self._operator_then: Optional[Tuple[str, float]] = None
        self._rebuild_color_hold_until: float = 0.0
        self._rebuild_base_color: RGB = RGB(1.0, 1.0, 1.0)
        self._rebuild_snare_strobe_until: float = -999.0
        self._rebuild_snare_last_trigger: float = -999.0
        # The look library's current look, by name, and the movement it uses.
        self._rebuild_active_pattern: str = live_looks.DEFAULT_LOOK
        self._rebuild_look_movement: str = live_looks.DEFAULT_LOOK
        self._look_library = live_library.LibraryChooser(seed=getattr(self.config, "look_seed", None))
        # The running look's dimmer effect and chase style, the one before it,
        # and the beat the change was made on, so the two can be crossed.
        self._rebuild_dimmer: Optional[live_dimmer.DimmerLook] = None
        self._rebuild_dimmer_prev: Optional[live_dimmer.DimmerLook] = None
        self._rebuild_dimmer_changed_beats: float = 0.0
        # The beat clock as the dimmer shapes see it: it never runs a beam
        # faster than live_dimmer.MAX_CYCLES_PER_S, whatever the tempo does.
        self._rebuild_dimmer_clock = live_dimmer.PhaseClock()
        # Operator-run dimmer effects on a group (D1 beat bump; group_dimmer).
        # Off until started, and then they own their group's intensity on the
        # last step before the frame goes out.
        self.group_dimmers = group_dimmer.GroupDimmerEffects()
        # D5: the automatic layer under them, which picks group dimmer effects
        # from the section and energy during playback (dimmer_auto).
        self.auto_dimmer = dimmer_auto.AutoDimmer()
        # D11: smart automatic hits over it (dimmer_hits): drops, impacts,
        # accents and pops placed by the show itself, every one granted by a
        # ledger of the flashes the output stage would count.
        self.smart_hits = dimmer_hits.SmartHits()
        # D12 (busking): one primary look change per change point with a hold,
        # the energy tier it reads, a returning section's look recalled, the
        # big tools kept in reserve, and the club or stage/camera venue style.
        self.busk_governor = busking.ChangeGovernor(
            int(getattr(self.config, "major_change_min_bars", busking.MIN_HOLD_BARS) or busking.MIN_HOLD_BARS))
        self.busk_energy = busking.EnergyTier()
        self.restraint = busking.RestraintBudget()
        self.venue_style = busking.VenueStyle()
        self._busk_density_speed = 1.0
        self._rebuild_colour_target: Optional[RGB] = None
        self._stage_prev: Dict[str, float] = {}
        self._stage_t: Optional[float] = None
        # D12b: the palette libraries the show recalls (all off by default: the
        # designed bed colour, wheels at home, the looks' own positions).
        self.palette_settings = palettes.PaletteSettings()
        self._scheme: Optional[str] = None              # the colour scheme on stage
        self._scheme_turn = 0
        # (beams, bed, bars) while a scheme is shown, else None (the designed pair).
        self._scheme_roles: Optional[Tuple[Tuple[float, float, float], ...]] = None
        # A scheme's beam colour -> its (bed, bars), so a head held in move in
        # black shows the bed that went with the colour it holds.
        self._scheme_partner: Dict[Tuple[float, float, float], Tuple[Tuple[float, float, float], ...]] = {}
        self._beam_palette: Optional[str] = None
        self.gobo_gate = palettes.GoboGate()
        self._gobo_order: List[str] = []
        self._gobo_order_key: Optional[Tuple] = None
        self._palette_phrase_key: Optional[Tuple] = None
        self._palette_phrase_start = False
        self._position_palette: Optional[str] = None
        self._focus_anchors: Optional[Dict[str, Any]] = None
        self._library_movement: Optional[str] = None    # the look library's own movement
        # #71: the palette cap, applied once in `_emit_dmx` (palette_cap.py).
        # Each fixture's colour slot (beams 0, bed 1, bars 2) as this frame's
        # renderer gave it; the legacy renderer gives none (nearest key).
        self.palette_cap = palette_cap.PaletteCap()
        self._palette_slots: Dict[str, int] = {}
        self._palette_cap_section: Optional[str] = None   # the legacy renderer's section, as last seen
        # While the idle look has the rig: the music's palette, its turn and its
        # section, to come back to (the latest the music asked for).
        self._palette_cap_resume: Optional[Tuple[Any, int, Optional[str]]] = None
        # #72: the show-state link with the VJ app (showstate.py): what it last
        # sent, followed only when the role (a palette setting) is follow.
        self.showstate_link = showstate.ShowStateLink()
        # #75: the published show-state tier's memory (calm / mid / high / peak). Only the
        # message reads it; the dimmer and the look engine keep `busk_energy`. #76: it
        # moves once a frame in `update`, never when a message is built.
        self.showstate_tier = showstate.ShowTier()
        # #73: follow_external's capture adapters (Spout, NDI, Resolume OSC) and the
        # frame analyser. Nothing opens until the colour source is follow_external.
        self.external_source = colour_source.ExternalSource(clock=lambda: float(self.time))
        self._manual_seen: Optional[Tuple[str, ...]] = None    # the manual palette last asked for
        # D7: the layer order (look, auto, operator, safety), each layer's HTP
        # or LTP and playback level, and each group's level (dimmer_mix).
        self.dimmer_mix = dimmer_mix.DimmerMixer()
        # D8: the strobe switch (off until someone switches it on) and the
        # rate cap. Every strobe path asks `strobe_armed()` and goes through
        # `_drive_strobe`; nothing else sets a fixture strobing.
        self.strobe_safety = strobe_safety.StrobeSafety()
        self._strobe_frame_armed = False
        self._strobe_frame_dimmers = 0
        self._strobe_frame_dimmer_hz = 0.0
        self._strobe_frame_ids: set = set()
        self._auto_quiet_since: Optional[float] = None
        self._rebuild_roles: Dict[str, str] = {}
        # How much of the auto layer is on the rig (1) against the look (0),
        # crossed over AUTO_DIMMER_HANDOVER_S; and when the detector last named a drop.
        self._auto_mix: float = 0.0
        self._auto_mix_t: Optional[float] = None
        self._auto_drop_named_at: float = -999.0
        # The running look's strobe mode; the rate it named for the drop
        # strobe, held for one strobe window; and which window that was.
        self._rebuild_strobe_mode: str = "none"
        self._rebuild_strobe_mode_hz: Optional[float] = None
        self._rebuild_strobe_window: float = -999.0
        # Where each head was last sent, so the next frame can only ask for a
        # move a fixture can make. Keyed by fixture id.
        self._rebuild_head_pos: Dict[str, Tuple[float, float]] = {}
        # D10: move in black for the look engine's changes (move_in_black),
        # with the link switch; the movement as last rendered, for a linked
        # dimmer chase or wave (movement_link); and when it was last seen.
        self.move_in_black = move_in_black.MoveInBlack()
        self._rebuild_motion_used: Optional[live_looks.SectionMotion] = None
        self._rebuild_speed_used: float = 1.0
        self._rebuild_amp_used: float = 1.0
        self._rebuild_section_used: Optional[str] = None
        self._movement_wave: Optional[movement_link.MovementWave] = None
        self._movement_wave_cache: Optional[Tuple] = None
        self._movement_wave_t: Optional[float] = None
        self._movement_wave_beats: Optional[float] = None
        # Bar zero is a real bar on the locked clock, so the hold has to start
        # before any bar the clock can report.
        self._rebuild_pattern_hold_until_bar: int = -(10 ** 9)
        # Phrase grid for look changes; see `_phrase_index`.
        self._phrase_origin_bar: Optional[int] = None
        self._rebuild_pattern_key: Optional[Tuple[str, int]] = None
        self._rebuild_color_key: Optional[Tuple[str, int]] = None

        # Which record is playing, as the analyser reports it.
        self._reported_track_id: Optional[int] = None
        self._track_id: Optional[int] = None
        self._track_transition: float = 0.0

        # Audio loss: see `_audio_loss_check`.
        self._last_audio_t: Optional[float] = None
        self._music_heard: bool = False
        self._audio_lost: bool = False
        self._ambient_mix: float = 0.0

        # Idle look: see `_idle_look_step`.
        self._idle_audio_loud: bool = False
        self._idle_silence_since: Optional[float] = None
        self._idle_last_loud_t: Optional[float] = None
        self._idle_loud_time: float = 0.0
        self._idle_active: bool = False
        self._idle_mix: float = 0.0
        self._idle_held: Dict[str, Dict[str, float]] = {}
        self._idle_unknown_look: Optional[str] = None

        # Drop anticipation: speculative dip, confirmed hit.
        self._drop_dip: float = 0.0
        self._drop_armed: bool = False
        self._drop_confirm_gate: float = 1.0
        self._drop_confirm_energy_gate: float = 1.0
        self._drop_confirm_held: float = 0.0
        self._drop_bass_ref: float = 0.0
        self._drop_energy_ref: float = 0.0
        self._drop_hit_until: float = -999.0
        self._drop_bed_mix: float = 0.0
        # #62: the look under the dip, observed at the end of every rebuild frame
        # (`_drop_dip_observe_rig`), so the release can be paced by its motion.
        self._drop_look_level: Optional[float] = None
        self._drop_look_step: float = 0.0
        self._drop_look_step_prev: float = 0.0
        self._drop_look_rise: float = 0.0
        self._drop_dip_release_s: float = 0.0

        # Pro lighting integration enabled flag
        self._pro_lighting_enabled = False

        # ML emotion mapping state (set by _apply_ml_data)
        self._ml_emotion_mapping = None

        # Confidence gates for ML-driven target switching. The starting genre is
        # a default, not a detection, so it carries no confidence: seeded at
        # 1.0 it could never be beaten and detection never changed the genre.
        self._ml_genre_gate = _TargetGateState(
            current=self.genre_manager.current_genre.value,
            current_confidence=0.0,
        )
        self._ml_section_gate = _TargetGateState(
            current=self.section_manager.current_section.value,
            current_confidence=1.0,
        )
        # Club style from the trained genre model (see _CLUB_STYLE_LOOKS).
        self._genre_operator_pinned = False
        self._club_style: Optional[str] = None
        self._club_style_candidate: Optional[str] = None
        self._club_style_votes = 0
        self._club_style_seq: Optional[int] = None
        # The style's movement character in force, taken on a pattern change
        # only: speed scales a beat-locked phase, so changing it mid-pattern
        # would jump the heads.
        self._rebuild_style_speed = 1.0
        self._rebuild_style_amp = 1.0
        # The running look's own speed and size, from the look library. Taken
        # at the same moment and for the same reason.
        self._rebuild_look_speed = 1.0
        self._rebuild_look_amp = 1.0
        # What the look's speed is multiplied by so no head is asked to turn
        # faster than it can at this tempo (live_looks.speed_fit). 1.0 for
        # every look at ordinary tempos. Fitted when a look is taken, and
        # again if the section changes under it.
        self._rebuild_speed_fit = 1.0
        self._rebuild_fit_key: Optional[tuple] = None

        # Fixture phase choreography controls
        self._leader_follower_enabled: bool = True
        self._leader_follower_delay: float = 0.08  # phase cycles per follower step

        # Base layer home look; pro movement layer provides the live symmetric motion.
        self.movement.set_pattern(
            MovementType.NONE,
            base_look=StaticLook.ALL_CENTER,
        )

    def _select_clocked_symmetric_look(self):
        """Select a symmetric movement look by bar clock, not music energy/section."""
        bars = max(0, int(getattr(self.audio_state, "bars_elapsed", 0) or 0))
        stride = max(4, int(self.config.movement_rotation_bars or 16))
        idx = (bars // stride) % len(self._clocked_symmetry_look_cycle)
        name = self._clocked_symmetry_look_cycle[idx]
        return self._beam_look_library.get(name, self._active_beam_look)

    def _apply_clocked_symmetric_preset(self):
        """Apply a strict BPM-locked symmetric movement preset rotation."""
        bars = max(0, int(getattr(self.audio_state, "bars_elapsed", 0) or 0))
        stride = max(4, int(self.config.movement_rotation_bars or 16))
        idx = (bars // stride) % len(self._clocked_symmetry_preset_cycle)
        preset_name = self._clocked_symmetry_preset_cycle[idx]
        if preset_name == self._clocked_symmetry_active_preset:
            return
        preset = PRO_MOVEMENT_PRESETS.get(preset_name)
        if preset is None:
            return
        self._clocked_symmetry_active_preset = preset_name
        self.pro_movement.set_pattern(
            preset.pattern,
            beat_divisor=max(0.125, preset.beat_divisor),
            pan_amplitude=preset.pan_amplitude,
            tilt_amplitude=preset.tilt_amplitude,
            phase_spread=preset.phase_spread,
            grouping=preset.grouping,
            smoothing=max(0.12, min(0.22, preset.smoothing)),
            snap_positions=list(preset.snap_positions),
        )

    def _compute_clocked_chase_intensity(self) -> float:
        """Return a musical chase intensity for non-reactive busking mode."""
        section = self._busker_section_hint or "unknown"
        if self._pro_lighting_enabled:
            section = (self._busker_section_hint or str(self.section_manager.current_section.value or "unknown")).lower()

        # Backlog #63: the chase's level, on the send-corrected level.
        energy = self.level_energy()
        # Section rules requested:
        # - verse: chase on
        # - buildup/pre-chorus: chase on stronger
        # - drop: no chase (strobe owns drop accents)
        # - breakdown: no chase (slow/emotional)
        if section in {"breakdown", "bridge", "intro", "outro"}:
            return 0.0
        if section in {"drop", "peak"}:
            return 0.0
        if section in {"unknown"}:
            return 0.72 if energy > 0.3 else 0.62
        if section in {"buildup", "pre_chorus"}:
            return 0.90 if energy > 0.45 else 0.80
        if section in {"verse"}:
            return 0.78 if energy > 0.35 else 0.68
        if section in {"chorus"}:
            return 0.62 if energy > 0.5 else 0.52
        return 0.0

    def _update_busker_section_intent(self, delta_time: float):
        """Fast reactive section intent: verse/buildup/drop/breakdown with musical hysteresis."""
        energy = float(self.audio_features.energy)
        bass = float(self.audio_features.bass)
        flux = float(getattr(self.audio_state, "spectral_flux", 0.0) or 0.0)
        is_beat = bool(self.audio_features.is_beat)
        now = self.time

        energy_delta = energy - self._prev_energy
        bass_delta = bass - self._prev_bass

        # High-impact downbeat detector -> short protected DROP window.
        impact_drop = (
            is_beat
            and energy > 0.52
            and bass > 0.60
            and (flux > 0.055 or energy_delta > 0.055 or bass_delta > 0.08)
        )
        if impact_drop:
            self._busker_drop_until = now + 1.5

        if energy < 0.24 and bass < 0.30:
            self._busker_low_energy_accum += max(0.0, float(delta_time))
        else:
            self._busker_low_energy_accum = max(0.0, self._busker_low_energy_accum - max(0.0, float(delta_time)) * 0.5)

        if now < self._busker_drop_until:
            target = "drop"
        elif self._busker_low_energy_accum > 1.2:
            target = "breakdown"
        elif energy > 0.62 and (flux > 0.07 or energy_delta > 0.03):
            target = "buildup"
        elif energy > 0.68 and bass > 0.52:
            target = "chorus"
        else:
            target = "verse"

        # Short hold to prevent jittery thrashing.
        min_hold = 0.45 if target == "drop" else 0.85
        if target != self._busker_section_hint and (now - self._busker_last_section_change_time) >= min_hold:
            self._busker_section_hint = target
            self._busker_last_section_change_time = now

            if self._pro_lighting_enabled:
                from ..lighting.section_manager import SongSection
                map_section = {
                    "verse": SongSection.VERSE,
                    "buildup": SongSection.BUILDUP,
                    "chorus": SongSection.CHORUS,
                    "drop": SongSection.DROP,
                    "breakdown": SongSection.BREAKDOWN,
                }
                s = map_section.get(self._busker_section_hint)
                if s is not None:
                    self.section_manager.trigger_section(s, immediate=True)

        self._prev_energy = energy
        self._prev_bass = bass

    def _apply_non_reactive_strobe(self, chase_intensity: float = 0.0):
        """Use strobe only on drops, never during chase/breakdown."""
        from ..lighting.pro_effects import ProStrobeMode

        # Hard separation: no strobe while chase is active.
        if float(chase_intensity) > 0.01:
            self.pro_effects.strobe.set_mode(
                ProStrobeMode.OFF,
                frequency=0.1,
                intensity=0.0,
            )
            return

        section = (self._busker_section_hint or str(self.section_manager.current_section.value or "unknown")).lower()
        if section in {"drop"}:
            # Aggressive white drop strobe only for high-energy drops.
            in_fresh_drop_window = (time.time() - self.section_manager._section_start_time) < 1.25
            if in_fresh_drop_window or self.level_energy() >= 0.58 or self.audio_features.bass >= 0.62:
                self.pro_effects.strobe.set_mode(
                    ProStrobeMode.CONTINUOUS,
                    frequency=20.0,
                    intensity=1.0,
                )
            else:
                self.pro_effects.strobe.set_mode(
                    ProStrobeMode.OFF,
                    frequency=0.1,
                    intensity=0.0,
                )
            return
        self.pro_effects.strobe.set_mode(
            ProStrobeMode.OFF,
            frequency=0.1,
            intensity=0.0,
        )

    def _rebuild_set_section(self, section_name: str):
        """Set rebuilt busker section and sync section manager immediately.

        The sync is by comparison rather than on change, because the manager
        starts at `unknown` and can be put back there by a song change: the
        detector may legitimately hold one section for minutes, and a
        change-triggered sync would leave everything reading the manager —
        the cue templates and the decision engine — looking at `unknown` for
        all of it.
        """
        section_name = (section_name or "verse").lower()
        if section_name != self._rebuild_section:
            self._rebuild_section = section_name
            self._rebuild_section_changed_at = self.time
            # Read a little early: the detector commits on the bar line give or
            # take an analysis block, and a commit read as the tail of the
            # previous bar would start every phrase a bar late.
            self._phrase_origin_bar = self._phrase_bar(_PHRASE_BAR_LEAD)
        if (
            self._pro_lighting_enabled
            and self.section_manager.current_section.value != section_name
        ):
            from ..lighting.section_manager import SongSection
            section_map = {
                "verse": SongSection.VERSE,
                "buildup": SongSection.BUILDUP,
                "chorus": SongSection.CHORUS,
                "drop": SongSection.DROP,
                "breakdown": SongSection.BREAKDOWN,
            }
            s = section_map.get(section_name, SongSection.VERSE)
            self.section_manager.trigger_section(s, immediate=True)

    def _phrase_bar(self, lead: float = 0.0) -> Optional[int]:
        """The bar the locked clock is in, or None without a lock."""
        if not self._clock_locked:
            return None
        bars = self._beat_clock_bars()
        if not (-1.0e9 < bars < 1.0e9):
            return None
        return int(math.floor(bars + lead))

    def _phrase_index(self) -> Optional[int]:
        """Which phrase the clock is in, counted from the last section change.

        None without a locked clock, which means no phrase grid: callers fall
        back to their time-based behaviour. The origin is the bar the section
        changed on; with no section change yet heard on this clock, it is the
        first bar asked about.
        """
        bar = self._phrase_bar()
        if bar is None:
            return None
        if self._phrase_origin_bar is None:
            self._phrase_origin_bar = bar
        # A commit read early sits just before its own origin; it is phrase 0.
        return max(0, (bar - self._phrase_origin_bar) // _PHRASE_BARS)

    def _rebuild_downbeat_event(self) -> bool:
        """Is the beat the analyser is reporting right now a usable bar line?

        The analyser only counts beats, and its count is seeded by whichever
        onset it happened to detect first, so which beat is beat one has to come
        from the locked clock instead. `_beat_clock_bars` is aligned to the
        voted downbeat and good to a few milliseconds, so rounding its fraction
        to the nearest quarter identifies the beat within the bar even though
        the analyser's event arrives up to one analysis block late.

        Every bar line is offered rather than only four-bar phrase lines.
        Skipping bars to hold out for a phrase leaves a two-bar gap, and the
        detector will not wait more than one and a half bars for a boundary, so
        holding out is what puts a commit *off* the grid rather than on a better
        one.

        Without a lock there is no trustworthy bar line at all, so nothing is
        offered and the detector falls back to that bounded wait.
        """
        if not self._clock_locked:
            return False
        bars = self._beat_clock_bars()
        if not (-1.0e9 < bars < 1.0e9):
            return False
        return int(math.floor((bars % 1.0) * 4.0 + 0.5)) % 4 == 0

    def _strobe_cap_hz(self) -> float:
        """The venue's flash-rate cap, or zero if it cannot be read as one."""
        try:
            cap = float(self.config.strobe_hz_cap)
        except (TypeError, ValueError):
            return 0.0
        return cap if cap > 0.0 else 0.0

    def _strobe_grid_hz(self, target_hz: float, duty: float) -> float:
        """Grid rate that delivers no more flashes per second than the cap.

        Returns 0.0 when the cap leaves no room, and 0.0 means *no strobe*:
        the flash predicate is permanently true at zero, so a caller that ran
        the grid anyway would hold the rig at full white.
        """
        try:
            allowed = self._strobe_cap_hz() - float(duty) - _STROBE_HZ_STRICT_MARGIN
            target = float(target_hz)
        except (TypeError, ValueError):
            return 0.0
        if not (allowed > 0.0):
            return 0.0
        return min(allowed, max(0.0, target))

    def _rebuild_update_intent(self, delta_time: float):
        """Advance the live section detector and publish its answer.

        Classification, hysteresis, minimum hold, bar-line commit and the drop
        refractory all live in `StreamingSectionDetector`; this supplies the
        frame's features, the bar line and the engine clock, and does nothing
        else. Thresholds are not restated here: the detector measures every
        feature against its own running centre and spread, so it is scale free
        and a threshold written against absolute energy would undo that.

        `now` is the engine's own clock rather than the wall clock. The
        detector's filters advance on `delta_time` while its dwell, hold and
        refractory timers used to read `time.time()`, so any caller stepping the
        engine at other than real speed - the demo endpoint's fixed 1/60 per
        HTTP tick, an offline render - folded minutes of audio into a detector
        that believed it was still warming up.

        The bar clock is handed over as well. It feeds the drop predictor only -
        the section returned here is the same one it would be without it - and
        without it there is no grid to project a drop onto and no anticipation
        at all.

        Runs at 60 fps and must not raise: keeping the previous section is
        always better than dropping the frame.
        """
        bar_seconds = self._clock_period * 4.0
        try:
            detector_kwargs = dict(
                bass=float(self.audio_features.bass),
                spectral_flux=float(getattr(self.audio_state, "spectral_flux", 0.0) or 0.0),
                is_beat=bool(self.audio_features.is_beat),
                beat_number=int(getattr(self.audio_state, "beat_number", 0) or 0),
                bpm=float(self._smoothed_movement_bpm),
                is_downbeat_event=self._rebuild_downbeat_event(),
                programme_level=self._programme_level,
                now=float(self.time),
            )
            self._detector_tape_step(delta_time, detector_kwargs)
            section = self.section_manager.update_section_from_audio(
                delta_time,
                energy=self._detector_energy(),
                **detector_kwargs,
                bar_position=self._beat_clock_bars(),
                clock_locked=bool(self._clock_locked),
                clock_confidence=float(self._clock_conf),
                bar_seconds=bar_seconds,
            )
        except Exception:
            # No section this frame means no candidate either, and a dip left
            # armed by a frame that never finished would hold the rig down for
            # as long as the fault lasted.
            self._drop_dip = 0.0
            self._drop_armed = False
            self._drop_confirm_held = 0.0
            return

        self._drop_anticipation_update(delta_time, section, bar_seconds)

        # Backlog #61: a drop the detector names while the level is jumping (a
        # fader move, or a much louder record cut in) is the level, not the
        # music. It is shown as a chorus until the detector leaves it, so
        # nothing drop-shaped fires (D11's hit, the drop strobe window).
        if section == "drop":
            if self._rebuild_section != "drop" and not self._drop_vetoed and self._level_jump:
                self._drop_vetoed = True
                self.drops_vetoed += 1
            if self._drop_vetoed:
                section = "chorus"
        else:
            self._drop_vetoed = False

        # An operator's Drop or Buildup outranks the detector while it lasts.
        section = self._operator_section_for(section)

        # The strobe window stays where it always was: on the detector's own drop
        # decision. The anticipation path opens a sustained level and nothing
        # else, so a projection that turns out to be wrong cannot place an accent.
        if section == "drop" and self._rebuild_section != "drop":
            self._rebuild_drop_until = self.time + _SECTION_DROP_STROBE_S
            # D5 hands the drop's opening seconds to the look (`_auto_dimmer_yields`).
            self._auto_drop_named_at = self.time
        self._rebuild_set_section(section)

    # How long an operator Drop holds the autopilot in its drop look.
    OPERATOR_DROP_HOLD_S = 8.0

    def _force_section(self, section: str, seconds: float,
                       then: Optional[Tuple[str, float]] = None) -> None:
        """Hold the autopilot in `section` for `seconds`, then optionally another."""
        self._operator_section = section
        self._operator_section_until = self.time + max(0.0, float(seconds))
        self._operator_then = then

    def _operator_section_for(self, detected: str) -> str:
        if self._operator_section is None:
            return detected
        if self.time < self._operator_section_until:
            return self._operator_section
        if self._operator_then is not None:
            section, seconds = self._operator_then
            self._force_section(section, seconds)
            return section
        self._operator_section = None
        return detected

    def _drop_anticipation_update(self, delta_time: float, section: str, bar_seconds: float):
        """Act on the projected drop: dip on speculation, commit on confirmation.

        Runs at 60 fps and must not raise. Every failure path here leaves the dip
        at zero and the hit in the past, which is exactly the behaviour that
        predates the predictor: the reactive detector still names the drop and
        the render still responds to it, only later.
        """
        try:
            self._drop_anticipation_step(delta_time, section, bar_seconds)
        except Exception:
            self._drop_dip = 0.0
            self._drop_armed = False
            self._drop_confirm_held = 0.0
            self._drop_hit_until = -999.0

    def _drop_anticipation_step(self, delta_time: float, section: str, bar_seconds: float):
        dt = float(delta_time) if delta_time else 0.0
        if not (0.0 < dt <= 0.25):
            dt = 1.0 / 60.0
        bar_s = float(bar_seconds)
        if not (0.8 <= bar_s <= 5.0):
            bar_s = 4.0 * 60.0 / 128.0
        now = float(self.time)

        # Backlog #61: "louder than this build" on the level against the track
        # (unclipped), not the raw level. The reference forgets at an absolute
        # rate, so on the raw level the gate moved with the fader, and a hot
        # feed clipped the build and the drop to the same 1.0.
        energy = self.gain_free_level(clip=self._energy_relative is None)
        bass = max(0.0, min(1.0, float(self.audio_features.bass)))
        self._drop_bass_ref = max(bass, self._drop_bass_ref - _DROP_BASS_REF_DECAY * dt)
        self._drop_energy_ref = max(energy, self._drop_energy_ref - _DROP_ENERGY_REF_DECAY * dt)

        # An anticipated window is open on the strength of evidence the detector
        # has not seen. Ask again every frame: a build that impacts and then
        # breaks down stops being a drop long before the window would have run
        # out, and holding the rig up through the breakdown is the loudest way to
        # be wrong.
        if now < self._drop_hit_until and not self._drop_sustains():
            self._drop_hit_until = -999.0

        # Nothing holds the rig back through a drop, whether this path called it
        # or the detector did.
        if now < self._drop_hit_until or (section or "").lower() == "drop":
            self._drop_dip = 0.0
            self._drop_armed = False
            self._drop_confirm_held = 0.0
            return

        prediction = getattr(self.section_manager, "drop_prediction", None)
        seconds_to = float(getattr(prediction, "seconds_to_drop", 0.0) or 0.0)
        lead = _DROP_DIP_LEAD_BEATS * (bar_s * 0.25)
        armed = (
            prediction is not None
            and bool(getattr(prediction, "pending", False))
            and float(getattr(prediction, "confidence", 0.0) or 0.0) >= _DROP_DIP_MIN_CONFIDENCE
            and -_DROP_CONFIRM_WINDOW_S <= seconds_to <= lead
        )

        if armed:
            if not self._drop_armed:
                # Frozen at arming, so the drop's own low end and its own level
                # cannot raise the bar they have to clear.
                self._drop_armed = True
                self._drop_confirm_held = 0.0
                self._drop_confirm_gate = max(
                    _DROP_CONFIRM_BASS_FLOOR,
                    self._drop_bass_ref + _DROP_CONFIRM_BASS_STEP,
                    self._drop_bass_ref + (1.0 - self._drop_bass_ref) * _DROP_CONFIRM_HEADROOM,
                )
                self._drop_confirm_energy_gate = self._drop_energy_ref * _DROP_CONFIRM_ENERGY_STEP
            if abs(seconds_to) <= _DROP_CONFIRM_WINDOW_S and self._drop_confirms(energy, bass):
                self._drop_confirm_held += dt
            else:
                self._drop_confirm_held = 0.0
            if self._drop_confirm_held >= _DROP_CONFIRM_DWELL_S:
                self._drop_commit(now)
                return
            # Past the projected instant the dip has already bought all the
            # contrast it is going to; from there it is only a hole in the light,
            # so it starts being given back at the instant rather than at the end
            # of the confirmation window.
            if seconds_to >= 0.0:
                ramp = (lead - seconds_to) / lead
            else:
                ramp = 1.0 + seconds_to / _DROP_CONFIRM_WINDOW_S
            target = _DROP_DIP_DEPTH * max(0.0, min(1.0, ramp))
        else:
            self._drop_armed = False
            self._drop_confirm_held = 0.0
            target = 0.0

        if target >= self._drop_dip:
            onset = _DROP_DIP_DEPTH / max(0.05, _DROP_DIP_ONSET_LEAD_BEATS * bar_s * 0.25)
            self._drop_dip = min(target, self._drop_dip + onset * dt)
            self._drop_dip_release_s = 0.0
        else:
            recover = _DROP_DIP_DEPTH / max(0.5, _DROP_DIP_RECOVER_BARS * bar_s)
            self._drop_dip_release_s += dt
            give_back = self._drop_dip_release(recover * dt, bar_s)
            self._drop_dip = max(target, self._drop_dip - give_back)
            if self._drop_dip <= 0.0:
                self._drop_dip = 0.0
                self._drop_dip_release_s = 0.0

    def _drop_dip_release(self, fade: float, bar_s: float) -> float:
        """How much dip to give back this frame (#62).

        The rig under the dip is `look * (1 - dip)`, so one frame of it rises by
        `step * (1 - dip) + look * give_back`. On the look's own rising edge the
        two add, and a plain fixed-rate fade made the recovery the steepest rise
        the rig had. Here the give-back is sized so the sum stays under the
        look's steepest recent rise. That is the look's own motion, so the
        recovery hides inside it. It is given back fastest where the look is
        flat or falling. On a still look the plain one-bar fade (`fade`) is the
        allowance, which is the behaviour before #62.

        The release is decided before this frame's look is rendered, so the
        look's step is projected from the last two, with their difference as
        a guard band.
        """
        dip = max(0.0, min(1.0, float(self._drop_dip)))
        cap = fade * _DROP_DIP_RELEASE_MAX_RATE
        look = self._drop_look_level
        if look is None or not math.isfinite(look):
            return fade
        if self._drop_dip_release_s >= _DROP_DIP_RELEASE_TIMEOUT_BARS * bar_s:
            floor = fade
        else:
            floor = 0.0
        step, prev = self._drop_look_step, self._drop_look_step_prev
        bend = abs(step - prev)
        rising = max(0.0, max(step, 2.0 * step - prev) + bend)
        look_next = max(0.0, look) + rising
        if look_next <= 1e-3:
            # Nothing lit under the dip: giving it back moves no light.
            return cap
        allowance = max(self._drop_look_rise * (1.0 - _DROP_DIP_RELEASE_MARGIN),
                        look_next * fade)
        room = allowance - rising * (1.0 - dip)
        give_back = room / look_next
        return max(floor, min(cap, max(0.0, give_back)))

    def _drop_dip_observe_rig(self, delta_time: float) -> None:
        """Note the look under the dip at the end of a rebuild frame (#62).

        The rig's mean level divided by the dip's factor is the look as it
        would have rendered undipped. Fixtures the dip does not reach (operator-
        owned ones) make that an over-estimate; that only slows the release.
        Never raises: a missed observation leaves the plain fade in charge.
        """
        try:
            fixtures = self.fixtures.get_fixtures_in_group("all")
            if not fixtures:
                self._drop_look_level = None
                return
            rig = sum(float(getattr(f, "dimmer", 0.0) or 0.0) for f in fixtures) / len(fixtures)
            self._drop_dip_observe(rig, delta_time)
        except Exception:
            self._drop_look_level = None

    def _drop_dip_observe(self, rig: float, delta_time: float) -> None:
        """Record one frame's rig level (with this frame's dip in it) as the look."""
        try:
            factor = 1.0 - max(0.0, min(1.0, float(self._drop_dip)))
            if not math.isfinite(rig) or factor <= 0.05:
                self._drop_look_level = None
                return
            look = rig / factor
            dt = float(delta_time) if delta_time and 0.0 < float(delta_time) <= 0.25 else 1.0 / 60.0
            memory = self._drop_look_rise * math.exp(-dt / _DROP_DIP_RISE_MEMORY_S)
            if self._drop_look_level is None:
                self._drop_look_step = self._drop_look_step_prev = 0.0
                self._drop_look_rise = memory
            else:
                step = look - self._drop_look_level
                self._drop_look_step_prev = self._drop_look_step
                self._drop_look_step = step
                self._drop_look_rise = max(memory, step)
            self._drop_look_level = look
        except Exception:
            self._drop_look_level = None

    def _drop_sustains(self) -> bool:
        """Is the audio still behaving like the drop this path committed to?

        Cheap and level-free on purpose: it is asked on every frame of the
        anticipated window, and the one thing a build/impact/breakdown stops
        doing immediately is being loud in its own normalised terms.
        """
        programme = self._programme_level
        if programme is None:
            return False
        return float(programme) >= _DROP_CONFIRM_MIN_PROGRAMME

    def _drop_confirms(self, energy: float, bass: float) -> bool:
        """Has the audio agreed that the projected drop actually landed?

        Three refusals, and a mispredicted downbeat trips all of them: the low
        end the build filtered out has to be back, the moment has to be louder
        than this build has been, and the programme has to be loud in its own
        normalised terms. Every one is a ratio or a normalised measure, so the
        answer does not move with the fader.
        """
        if energy <= 0.0 or energy < self._drop_confirm_energy_gate:
            return False
        if not self._drop_sustains():
            return False
        return bass >= self._drop_confirm_gate

    def _drop_commit(self, now: float):
        """The audio agreed: release the dip and open the sustained drop level.

        Deliberately not the strobe window. `_rebuild_drop_until` is what arms
        the white accents, and that stays with the detector, which weighs level,
        fast-band z-score, rise and its own refractory against this track's
        running centre and spread. Being wrong here costs a second of extra
        light; being wrong there costs a flash in someone's face.
        """
        self._drop_dip = 0.0
        self._drop_armed = False
        self._drop_confirm_held = 0.0
        self._drop_hit_until = now + _SECTION_DROP_STROBE_S

    def _reset_drop_anticipation(self):
        """Forget the candidate; a new song is a new grid."""
        self._drop_dip = 0.0
        self._drop_dip_release_s = 0.0
        self._drop_armed = False
        self._drop_confirm_gate = 1.0
        self._drop_confirm_energy_gate = 1.0
        self._drop_confirm_held = 0.0
        self._drop_bass_ref = 0.0
        self._drop_energy_ref = 0.0
        self._drop_hit_until = -999.0
        self._drop_bed_mix = 0.0
        try:
            self.section_manager.reset_drop_prediction()
        except Exception:
            pass

    def _update_fixtures_rebuild(self, delta_time: float):
        """Scratch-built pro busker rendering pipeline (single source of truth)."""
        all_fixtures = self.fixtures.get_fixtures_in_group("all")
        total = len(all_fixtures)
        if total <= 0:
            self._fixture_state_snapshot = []
            return

        section = (self._rebuild_section or "verse").lower()
        bpm = max(60.0, min(190.0, float(self._smoothed_movement_bpm)))
        # Backlog #63: the look's levels (and every gate in here that changes a
        # fixture's value: the snare floor, the drop strobe's rate, the white
        # lift) scale on the send-corrected level, so the input gain does not
        # move the rig's brightness. It is the raw level until the send is
        # learned, which keeps a room tone dark and the drop contracts' contrast.
        energy = self.level_energy()
        bass = max(0.0, min(1.0, float(self.audio_features.bass)))
        high = max(0.0, min(1.0, float(self.audio_features.high)))
        flux = float(getattr(self.audio_state, "spectral_flux", 0.0) or 0.0)
        beat = bool(self.audio_features.is_beat)
        beats = float(self._clock_beats)
        beat_phase = float(self.beat_phase)

        def _is_motion_capable(fx: Fixture) -> bool:
            channels = getattr(fx, "channels", {}) or {}
            can_pan = "pan" in channels and _travel(fx, "pan_range") > 0.0
            can_tilt = "tilt" in channels and _travel(fx, "tilt_range") > 0.0
            if not (can_pan or can_tilt):
                return False
            ftype = str(getattr(fx, "fixture_type", "") or "").lower()
            if ftype in {"mover", "moving_head", "beam", "spot", "wash", "profile", "hybrid"}:
                return True
            return can_pan and can_tilt

        movers = [f for f in all_fixtures if _is_motion_capable(f)]
        if not movers:
            movers = all_fixtures

        # Use all truss rows so every motion-capable fixture participates.
        row_map: Dict[float, List[Fixture]] = {}
        for f in movers:
            row_map.setdefault(round(float(getattr(f, "z", 0.0)), 2), []).append(f)
        row_keys = sorted(row_map.keys())
        selected_rows: Dict[int, List[Fixture]] = {}
        for ridx, rk in enumerate(row_keys):
            selected_rows[ridx] = sorted(
                row_map[rk],
                key=lambda x: (float(getattr(x, "x", 0.0)), str(getattr(x, "id", ""))),
            )

        # The part each fixture plays. See live_roles: beams carry the movement
        # and the chase, washes and pars are a steady bed in a second colour,
        # bars run their own pattern, strobes wait for an accent.
        rig_has_beams = any(
            str(getattr(f, "fixture_type", "") or "").lower() != "wash"
            for f in all_fixtures if _is_motion_capable(f)
        )
        roles: Dict[str, str] = {
            str(f.id): live_roles.role_for(getattr(f, "fixture_type", ""), _is_motion_capable(f), rig_has_beams)
            for f in all_fixtures
        }
        # D5 runs its effects on the beams and leaves the other roles to this renderer.
        self._rebuild_roles = roles
        bar_places = live_roles.truss_places([f for f in all_fixtures if roles[str(f.id)] == live_roles.BAR])
        bed_places = live_roles.truss_places([f for f in all_fixtures if roles[str(f.id)] == live_roles.BED])

        # Stable fixture order for MA-style linear chase. The chase is the
        # beams' alone: a wash that chased would stop being a bed.
        chase_order: List[Fixture] = []
        for ridx in sorted(selected_rows.keys()):
            chase_order.extend(fx for fx in selected_rows[ridx] if roles.get(str(fx.id)) == live_roles.BEAM)
        chase_index = {fx.id: idx for idx, fx in enumerate(chase_order)}

        # The geometry the looks need: each head's place on its truss, which
        # way its truss faces, and the point the rig plays to. See live_looks.
        look_rig = live_looks.build_rig([f for f in movers if _is_motion_capable(f)], self._focus_anchors)

        # Movement is beat-locked and section-aware. Which look runs is the
        # look library's choice: one that fits the moment, never the one
        # already running and not one of its last few. A look is asked for on
        # a new section or a new phrase, and its movement is a position for
        # every head to aim at with a motion laid over it (live_looks).
        bar_clock = int(math.floor(self._beat_clock_bars()))
        motion = live_looks.SECTION_MOTION.get(section, live_looks.DEFAULT_MOTION)
        style_look = _CLUB_STYLE_LOOKS.get(self._club_style or "")
        style_speed = float(style_look["speed"]) if style_look else 1.0
        style_amp = float(style_look["amp"]) if style_look else 1.0
        phrase = self._phrase_index()
        # The beat clock's own tempo, the one that advances `beats`.
        clock_period = float(self._clock_period or 0.0)
        clock_bpm = (60.0 / clock_period) if clock_period > 0.0 else bpm
        # D12: the energy tier of each whole bar (with hysteresis), the restraint
        # budget it opens, and the change governor. A change point (a phrase
        # line, or every couple of bars without a lock) changes ONE of position
        # (a new look), colour or movement density, and nothing changes again
        # for two bars. A section change lands the section's whole look - the
        # one it opened with last time, if it has been heard in this song.
        # Backlog #61: the tier reads the energy against the track, not the fader.
        # #72: in follow, leaning toward the VJ app's energy.
        show_energy = self.tier_input_energy()
        tier = self.busk_energy.observe(bar_clock, show_energy)
        self.restraint.update(float(delta_time or 0.0), tier=tier, section=section,
                              playing=not self._show_quiet())
        fast_ok = self.restraint.allows(busking.FAST_CHASE)
        # D12b: the first frame of a phrase of the locked clock (a section
        # change starts phrase 0), the one lit moment a gobo may change. The
        # clock must have been locked on the frame before: a lock that arrives
        # (or comes back) mid-phrase picks its own origin, which is no phrase
        # line. And the bar must be the phrase's first.
        phrase_key = (self._phrase_origin_bar, phrase) if phrase is not None else None
        prev_key = self._palette_phrase_key
        on_line = False
        if phrase_key is not None and self._phrase_origin_bar is not None:
            pbar = self._phrase_bar()
            offset = None if pbar is None else pbar - self._phrase_origin_bar
            on_line = offset is not None and (offset <= 0 or offset % _PHRASE_BARS == 0)
        self._palette_phrase_start = (phrase_key is not None and prev_key is not None
                                      and phrase_key != prev_key and on_line)
        self._palette_phrase_key = phrase_key
        # D12b: the texture role (fixtures with a gobo wheel, in selection
        # order), and the gobo/beam palette as a primary change of its own.
        gobo_on = self.palette_settings.gobo_auto
        if gobo_on:
            selection = group_selection(self.fixtures, "all")
            order_key = (id(self.fixtures), len(all_fixtures), tuple(selection))
            if order_key != self._gobo_order_key:
                self._gobo_order_key = order_key
                self._gobo_order = palettes.gobo_fixtures(all_fixtures, selection)
        self.busk_governor.kinds = (busking.PRIMARY_CHANGES + (busking.BEAM,)
                                    if gobo_on and self._gobo_order else busking.PRIMARY_CHANGES)
        change = self.busk_governor.decide(
            section=section, phrase=phrase, bar=bar_clock, now=float(self.time), tier=tier,
            density_ceiling=len(busking.DENSITY_SPEEDS) - 1 if fast_ok else busking.DEFAULT_DENSITY)
        change_kind = change.kind if change is not None else None
        # D12b: with position palettes on, a position change point moves the
        # heads to the next focus point under the running look (its motion and
        # phase carry on); a section change still takes the section's look.
        focus_on = self.palette_settings.position_focus
        palette_move = focus_on and change_kind == busking.POSITION
        new_look = change_kind == busking.SECTION or (change_kind == busking.POSITION and not palette_move)
        moves_change = new_look or change_kind == busking.DENSITY or palette_move
        recall = change.recall if change is not None else None
        if change is not None:
            self._busk_density_speed = busking.DENSITY_SPEEDS[change.density]
        self._choose_beam_palette(change_kind, section, tier, recall, all_fixtures)
        if moves_change and not new_look:
            # D12: the club style's lean is movement too; a density change takes it.
            self._rebuild_style_speed = style_speed
            self._rebuild_style_amp = style_amp
        if moves_change and not new_look and self._mib_may_hold() and self._rebuild_motion_used is not None:
            # D10 for a density change: a lit head keeps its old speed until it is dark.
            for head in look_rig.heads:
                if head.fid in self._rebuild_head_pos:
                    self.move_in_black.hold(head.fid, move_in_black.HeldLook(
                        pattern=self._rebuild_look_movement, motion=self._rebuild_motion_used,
                        speed=self._rebuild_speed_used, amp=self._rebuild_amp_used,
                        colour=(self._rebuild_base_color.r, self._rebuild_base_color.g,
                                self._rebuild_base_color.b),
                        section=self._rebuild_section_used or section,
                        since_beats=beats, since_time=float(self.time),
                    ))
        if new_look:
            programme = self._programme_level
            look = None
            if recall is not None and recall.look is not None:
                look = self._look_library.recall(recall.look)
            if look is None:
                look = self._look_library.choose(
                    section=section,
                    energy=live_library.look_energy(section, programme),
                    mood=live_library.mood_of(self._smoothed_valence, self._smoothed_arousal),
                    characters=live_library.audio_characters(
                        energy=energy, bass=bass, flux=flux, section=section,
                        programme_level=programme, impact=self.time < self._drop_hit_until,
                    ),
                    bar=bar_clock,
                    style_movements=style_look["patterns"] if style_look else None,
                )
            movement, look_speed, look_amp = live_library.movement_of(look)
            # D10: every head already showing a look keeps it until it is dark
            # (or the wait runs out); the first look of a show has nothing to keep.
            if self._mib_may_hold() and self._rebuild_motion_used is not None:
                for head in look_rig.heads:
                    if head.fid in self._rebuild_head_pos:
                        self.move_in_black.hold(head.fid, move_in_black.HeldLook(
                            pattern=self._rebuild_look_movement, motion=self._rebuild_motion_used,
                            speed=self._rebuild_speed_used, amp=self._rebuild_amp_used,
                            colour=(self._rebuild_base_color.r, self._rebuild_base_color.g,
                                    self._rebuild_base_color.b),
                            section=self._rebuild_section_used or section,
                            since_beats=beats, since_time=float(self.time),
                        ))
            self._rebuild_active_pattern = look.name if look is not None else movement
            self._rebuild_look_movement = movement
            self._library_movement = movement
            self._rebuild_style_speed = style_speed
            self._rebuild_style_amp = style_amp
            self._rebuild_look_speed = look_speed
            self._rebuild_look_amp = look_amp
            # Only a look made for the drop names a rate for the drop's strobe.
            # Without a phrase grid a look taken in the chorus can still be
            # running when the drop lands.
            self._rebuild_strobe_mode = (
                live_strobe.mode_of(look) if look is not None and "drop" in look.sections else "none")
            self._rebuild_dimmer_prev = self._rebuild_dimmer
            # Slowed, by doubling, so no beam cycles faster than the limit at
            # this tempo. Like the movement's fit below it is made when the
            # look is taken: a chase's length scales a beat-locked phase.
            self._rebuild_dimmer = (
                live_dimmer.fit_to_tempo(live_dimmer.dimmer_of(look), clock_bpm) if look is not None else None)
        if focus_on:
            self._choose_position_palette(change_kind, section, tier, recall)
        pattern = self._rebuild_look_movement

        # Fit the look's speed to the tempo, so nothing outruns a head at any
        # BPM or under any club style. Done when the look is taken, not every
        # frame: speed scales a beat-locked phase, so changing it mid-look
        # would jump the heads. The tempo is the beat clock's own, the one
        # that advances `beats`, not the figure clamped for display. Fitted
        # again if the section or the rig changes under the look.
        # D12: the movement density (half, normal or double time) is part of the speed.
        density_speed = self._busk_density_speed
        fit_key = (pattern, section, look_rig.heads, density_speed)
        if new_look or self._rebuild_fit_key != fit_key:
            self._rebuild_fit_key = fit_key
            self._rebuild_speed_fit = live_looks.speed_fit(
                pattern, look_rig, motion,
                speed=self._rebuild_style_speed * self._rebuild_look_speed * density_speed,
                amp=self._rebuild_style_amp * self._rebuild_look_amp,
                bpm=clock_bpm,
                max_pan_deg_per_s=live_moves.MAX_PAN_DEG_PER_S,
                max_tilt_deg_per_s=live_moves.MAX_TILT_DEG_PER_S,
            )
        move_speed = (self._rebuild_style_speed * self._rebuild_look_speed * density_speed
                      * self._rebuild_speed_fit)
        move_amp = self._rebuild_style_amp * self._rebuild_look_amp
        mib = self.move_in_black
        if mib.held and not self._mib_may_hold():
            mib.release_all()
        # D10: the heads' movement as the link reads it. Not live while any
        # head is still waiting to move in black: the heads are then on two waves.
        wave_key = (pattern, look_rig.heads, motion, round(move_speed, 9))
        if wave_key != self._movement_wave_cache:
            self._movement_wave_cache = wave_key
            wave = movement_link.wave_of(pattern, look_rig.heads, motion, move_speed)
            self._movement_wave = wave if wave is not None else None
        self._movement_wave_t = float(self.time) if self._movement_wave is not None else None
        if self._movement_wave is not None:
            self._movement_wave_beats = beats
        held_section = self._rebuild_section_used or section
        self._rebuild_motion_used = motion
        self._rebuild_speed_used = move_speed
        self._rebuild_amp_used = move_amp
        self._rebuild_section_used = section

        base_floor = 0.62
        chase_floor = 0.26
        chase_steps_per_beat = 1.5
        chase_heads = 2
        chase_falloff = 0.26

        if section == "breakdown":
            base_floor = 0.26
            chase_floor = 0.18
            chase_steps_per_beat = 1.0
            chase_heads = 1
            chase_falloff = 0.22
        elif section == "verse":
            base_floor = 0.68
            chase_floor = 0.24
            chase_steps_per_beat = 1.8
            chase_heads = 2
            chase_falloff = 0.24
        elif section == "buildup":
            base_floor = 0.74
            chase_floor = 0.20
            # D12: the build's fastest chase waits until the restraint budget opens it.
            chase_steps_per_beat = 3.0 if fast_ok else 2.4
            chase_heads = 3
            chase_falloff = 0.20
        elif section == "chorus":
            base_floor = 0.78
            chase_floor = 0.22
            chase_steps_per_beat = 2.4
            chase_heads = 3
            chase_falloff = 0.22
        elif section == "drop":
            base_floor = 1.0

        # The drop look, whether the detector named it or the anticipation path
        # committed to it a beat earlier. It is one sustained level across the
        # whole rig with the accents as punctuation on top, not a square wave
        # between full and black; and it is still a multiple of energy, so
        # silence is still darkness.
        #
        # The rig crosses to that bed from wherever the section had it, at a
        # bounded rate. The dip exists to make this step as large as it can be,
        # and a step is not a flash, so no strobe rule sees it: without the bound
        # it is the largest luminance transient in the show and `no_strobe` does
        # nothing about it.
        drop_look = section == "drop" or self.time < self._drop_hit_until
        if drop_look:
            step = float(delta_time) if delta_time else 0.0
            if not (0.0 < step <= 0.25):
                step = 1.0 / 60.0
            self._drop_bed_mix = min(1.0, self._drop_bed_mix + _DROP_BED_RISE_PER_S * step)
        else:
            self._drop_bed_mix = 0.0
        drop_target = min(_DROP_SUSTAIN_CEILING, energy * _DROP_SUSTAIN_GAIN)
        # Never start the crossing above where it is going. On a saturated input
        # the ceiling sits below `energy x base_floor`, and a crossing that began
        # there would read as the rig dimming into the drop.
        drop_from = min(energy * base_floor, drop_target)
        drop_bed = drop_from + (drop_target - drop_from) * self._drop_bed_mix

        # Drop strobes: pure white only, gated by safety policy. One predicate
        # for every strobe path (D8): the strobe switch, the strobe layer, the
        # venue's profile, camera mode and the venue mode.
        strobe_enabled_runtime = self._strobe_frame_armed = self.strobe_armed()
        strobe_duty = max(0.15, min(float(self.config.strobe_max_duty_cycle), 0.75))
        drop_strobe_target_freq = 22.0 if energy > 0.65 else 18.0
        # The look's strobe mode (live_strobe) may name a slower, musical rate
        # for this strobe, and nothing else: it is used only if it is below
        # the renderer's own, it goes through the same clamp as the renderer's
        # own, and the window and every switch stay where they were. It is taken
        # once, when a strobe window opens, and held for that window: the
        # flash grid is `time x hz`, so a rate that followed the tempo frame
        # by frame would slide the grid and add flashes.
        if section == "drop" and self._rebuild_strobe_window != self._rebuild_drop_until:
            self._rebuild_strobe_window = self._rebuild_drop_until
            self._rebuild_strobe_mode_hz = None
            if bool(getattr(self.config, "look_strobe_modes", True)):
                self._rebuild_strobe_mode_hz = live_strobe.mode_hz(
                    self._rebuild_strobe_mode, clock_bpm, self._strobe_grid_hz(1.0e9, strobe_duty))
        # The venue's clamp first, as before, then D8's rate cap on top of it
        # (the configured cap, the hard maximum, half the output tick). Both
        # only ever lower the rate.
        drop_strobe_freq = self._strobe_rate(self._strobe_grid_hz(drop_strobe_target_freq, strobe_duty))
        drop_strobe_clamped = drop_strobe_freq < drop_strobe_target_freq
        # A slower grid at the same duty would be a longer flash: a flash is
        # `duty / hz` seconds, so once a beat at the venue's duty is the whole
        # rig at full white for a sixth of a second. The duty is cut by as
        # much as the rate is, so every flash is as long as the renderer's own
        # and the light a window puts out can only fall. Both numbers only go
        # down, so `hz + duty` stays under the cap.
        drop_strobe_duty = strobe_duty
        if (
            self._rebuild_strobe_mode_hz is not None
            and drop_strobe_freq > 0.0
            and self.time < self._rebuild_drop_until
        ):
            slowed = self._strobe_grid_hz(self._rebuild_strobe_mode_hz, strobe_duty)
            if 0.0 < slowed < drop_strobe_freq:
                drop_strobe_duty = strobe_duty * slowed / drop_strobe_freq
                drop_strobe_freq = slowed
        drop_strobe_on = (
            strobe_enabled_runtime
            and drop_strobe_freq > 0.0
            and section == "drop"
            and self.time < self._rebuild_drop_until
        )
        if drop_strobe_clamped:
            self._record_safety_event(
                "strobe_frequency_clamped",
                {
                    "section": section,
                    "requested_hz": round(drop_strobe_target_freq, 3),
                    "applied_hz": round(drop_strobe_freq, 3),
                    "cap_hz": round(self._strobe_cap_hz(), 3),
                },
                throttle_s=1.0,
                throttle_key="strobe_frequency_clamped_drop",
            )
        drop_strobe_flash = drop_strobe_on and ((self.time * drop_strobe_freq) % 1.0) < drop_strobe_duty

        # Snare strobe: very short fast white bursts on bright/transient hits.
        # `high` and `flux` are measured against the programme's own level, so a brushed
        # cymbal in a ballad reads as bright as a snare in a club. The absolute floor is
        # what keeps quiet material from strobing: sparse acoustic material peaks around
        # 0.08 here, while anything a room is dancing to sits above 0.25.
        snare_trigger = (
            (section in {"verse", "buildup", "chorus", "drop"})
            and energy > ACCENT_ABSOLUTE_FLOOR
            and high > 0.58
            and flux > 0.055
            and (beat or high > 0.72)
        )
        # D12: the snare strobe is a reserve tool; it waits for the budget.
        if snare_trigger and not self.restraint.allows(busking.STROBE):
            if strobe_enabled_runtime and (self.time - self._rebuild_snare_last_trigger) > 0.5:
                self.restraint.withhold(busking.STROBE)
                self._rebuild_snare_last_trigger = self.time
            snare_trigger = False
        now = self.time
        if snare_trigger and (now - self._rebuild_snare_last_trigger) > max(0.05, float(self.config.strobe_refractory_s)):
            self._rebuild_snare_last_trigger = now
            snare_burst_s = min(0.11, max(0.05, float(self.config.strobe_burst_max_s)))
            self._rebuild_snare_strobe_until = now + snare_burst_s
        snare_strobe_target_freq = 30.0 if high > 0.72 else 24.0
        snare_strobe_freq = self._strobe_rate(self._strobe_grid_hz(snare_strobe_target_freq, strobe_duty))
        snare_strobe_on = (
            strobe_enabled_runtime
            and snare_strobe_freq > 0.0
            and (not drop_strobe_on)
            and (now < self._rebuild_snare_strobe_until)
        )
        if snare_strobe_freq < snare_strobe_target_freq:
            self._record_safety_event(
                "strobe_frequency_clamped",
                {
                    "section": section,
                    "requested_hz": round(snare_strobe_target_freq, 3),
                    "applied_hz": round(snare_strobe_freq, 3),
                    "cap_hz": round(self._strobe_cap_hz(), 3),
                },
                throttle_s=1.0,
                throttle_key="strobe_frequency_clamped_snare",
            )
        snare_strobe_flash = snare_strobe_on and ((now * snare_strobe_freq) % 1.0) < strobe_duty

        strobe_on = drop_strobe_on or snare_strobe_on
        strobe_flash = drop_strobe_flash or snare_strobe_flash
        if snare_strobe_on:
            # A snare burst is shorter than one period of any rate a shutter
            # may run at, so it is one flash, and it stays on the dimmer under
            # the stage's flash limit. Only the drop's window goes to shutters.
            self._note_dimmer_strobe(snare_strobe_freq, total)

        # Hold base color for musical phrases so mood color is stable: a new
        # colour on a section change or a phrase line, and none at all while a
        # DJ is blending into the next record (that gets one when it lands).
        # D12: only a section change or a colour change point recolours; the
        # governor decided which (one primary change at a time).
        recolour = change_kind in (busking.SECTION, busking.COLOUR) or self._rebuild_colour_target is None
        if self._track_transition > 0.0 and self._rebuild_color_key is not None:
            recolour = False
        if recolour:
            if self._mib_may_hold() and self._rebuild_motion_used is not None:
                # D10: a lit head keeps its colour until it is dark (the beams'
                # base colour; white accents and strobe white are not held).
                held = (self._rebuild_base_color.r, self._rebuild_base_color.g, self._rebuild_base_color.b)
                for head in look_rig.heads:
                    if head.fid in self._rebuild_head_pos:
                        mib.hold_colour(head.fid, held, held_section, beats, float(self.time))
            self._rebuild_color_key = (section, phrase)
            if self.palette_settings.colour_library:
                # D12b: a designed scheme (a pair or a triad) from the library.
                # A section change takes the section's scheme (recalled with the
                # turn it opened on, or chosen); a colour change point turns it.
                held_colour = RGB(*self._scheme_colours(change_kind, section, tier, recall))
                self._rebuild_base_color = held_colour
            elif recall is not None:
                # D12: a returning section opens in the colour it opened with.
                self._scheme_roles = None
                held_colour = RGB(*recall.colour)
                self._rebuild_base_color = held_colour
            else:
                self._scheme_roles = None
                palette_color = self.color.get_color(self.audio_features, 0, 0.0)
                held_colour = self._rebuild_get_emotional_color(section)
                section_emotion_mix = {
                    "breakdown": 0.66,
                    "verse": 0.36,
                    "buildup": 0.48,
                    "chorus": 0.56,
                    "drop": 0.62,
                }.get(section, 0.42)
                self._rebuild_base_color = palette_color.blend(held_colour, section_emotion_mix)
            # The colour settles on the mood as it was at this change, and holds
            # there until the next colour change: it no longer drifts with the mood.
            self._rebuild_colour_target = held_colour
            self._palette_cap_request(change_kind, section, tier, held_colour)
        if change_kind == busking.SECTION:
            # D12: the look this section opened with, for when it returns.
            target = self._rebuild_colour_target or self._rebuild_base_color
            self.busk_governor.remember(section, busking.LookIdentity(
                look=self._look_library.current.name if self._look_library.current is not None else None,
                colour=(target.r, target.g, target.b),
                density=change.density,
                scheme=self._scheme if self._scheme_roles is not None else None,
                scheme_turn=self._scheme_turn,
                beam=self._beam_palette if self.palette_settings.gobo_auto else None,
                position=self._position_palette if self.palette_settings.position_focus else None,
            ))

        # A gentle settle onto the held colour avoids an abrupt jump.
        if self._rebuild_colour_target is not None:
            self._rebuild_base_color = self._rebuild_base_color.blend(self._rebuild_colour_target, 0.018)
        base_color = self._rebuild_base_color
        scheme_roles = self._scheme_roles
        if scheme_roles is not None:
            # D12b: the scheme's second colour on the bed, its third on the bars.
            bed_color = scheme_roles[1]
            bar_color = scheme_roles[2]
        else:
            bed_color = live_roles.secondary_colour(base_color.r, base_color.g, base_color.b, section)
            bar_color = None
        white_accent = 0.0
        if not strobe_on:
            # Decay persistent accent envelope (lets bass hits "hang" briefly).
            self._white_accent_level = max(0.0, self._white_accent_level - max(0.0, float(delta_time)) * 1.9)
            if beat and section in {"verse", "buildup", "chorus"}:
                white_accent = 0.16 if section == "buildup" else 0.10
            # Bass-driven punch: more white on hard low-end hits.
            if bass >= 0.62:
                bass_punch = (min(1.0, bass) - 0.62) / 0.38
                bass_hit = 0.10 + 0.24 * bass_punch
                if beat:
                    bass_hit += 0.08
                self._white_accent_level = max(self._white_accent_level, min(0.42, bass_hit))
            # Extra "pro busker" white lift on high-energy movement peaks.
            # Keeps color identity while adding punch in energetic phrases.
            # D12: a full-rig tool, held in reserve until the budget opens it.
            if section in {"buildup", "chorus", "drop"} and energy > 0.68 \
                    and self.restraint.allows(busking.FULL_RIG):
                motion_peak = 0.5 + 0.5 * math.sin(2.0 * math.pi * beat_phase)
                white_accent += 0.04 + 0.10 * motion_peak
            white_accent += self._white_accent_level
            white_accent = max(0.0, min(0.40, white_accent))

        chase_active = section in {"verse", "buildup", "chorus"}
        looks_light_beams = (
            self._rebuild_dimmer is not None and bool(getattr(self.config, "look_dimmer_effects", True)))

        # The dimmer's own clock. The fit made when the look was taken trusts
        # the tempo; this does not. It follows the beat clock exactly while no
        # beam would be cycled faster than live_dimmer.MAX_CYCLES_PER_S, and
        # holds to that when the beat clock runs away or jumps. Whichever is
        # lighting the beams sets the rate it is held to: the look's shape
        # (and the one it is crossing from), or the renderer's own chase,
        # where each beam is passed by one of `chase_heads` every
        # `chase_len / chase_heads` steps. Advanced on every frame, drop
        # included, so it is still on the grid when the beams are handed back.
        if looks_light_beams:
            dimmer_rate = live_dimmer.cycles_per_beat(self._rebuild_dimmer)
            if self._rebuild_dimmer_prev is not None:
                dimmer_rate = max(dimmer_rate, live_dimmer.cycles_per_beat(self._rebuild_dimmer_prev))
        elif chase_active and chase_order:
            dimmer_rate = chase_steps_per_beat * min(chase_heads, len(chase_order)) / len(chase_order)
        else:
            dimmer_rate = 0.0
        # Once held back, the clock stays that far off the beat, so a swap no
        # longer lands on it. It is put back on the beat clock at the first
        # moment no beam is lit from it - the drop, or silence - where the
        # step cannot be seen. A crossing in progress ends with it.
        if self._rebuild_dimmer_clock.behind != 0.0 and (drop_look or energy <= 0.0):
            self._rebuild_dimmer_clock.reset()
            self._rebuild_dimmer_prev = None
        dimmer_beats = self._rebuild_dimmer_clock.advance(beats, delta_time, dimmer_rate)
        if new_look:
            self._rebuild_dimmer_changed_beats = dimmer_beats
        elif dimmer_beats - self._rebuild_dimmer_changed_beats >= live_dimmer.CROSSFADE_BEATS:
            self._rebuild_dimmer_prev = None    # crossed; the old shape no longer counts

        chase_head = -1
        chase_dir = 1
        if chase_active and chase_order:
            chase_len = len(chase_order)
            chase_tick = int(math.floor(dimmer_beats * chase_steps_per_beat))
            # Reverse direction every 2 bars for a busker-style sweep/bounce feel.
            chase_dir = -1 if (bar_clock % 4) >= 2 else 1
            chase_head = chase_tick % chase_len if chase_dir > 0 else (chase_len - 1 - (chase_tick % chase_len))

        def _own_chase_peak(idx: int) -> float:
            """A beam's share under the renderer's own chase: a few bright
            heads with short tails, stepping along the rig."""
            chase_len = max(1, len(chase_order))
            best_peak = 0.0
            spacing = max(1, chase_len // max(1, chase_heads))
            for h in range(max(1, chase_heads)):
                lead = (chase_head + (h * spacing * chase_dir)) % chase_len
                dist = min((idx - lead) % chase_len, (lead - idx) % chase_len)
                best_peak = max(best_peak, 1.0 - dist * chase_falloff)
            return max(0.0, best_peak)

        # The renderer's own chase breathes a little with the beat.
        own_chase_bump = _CHASE_BUMP_LOW + 0.22 * (0.5 + 0.5 * math.sin(2.0 * math.pi * beat_phase))

        # The look's own dimmer effect and chase style, for the beams, where
        # the renderer's one chase (or the breakdown's level rig) used to be.
        # Redistribute, never add: the beams' mean under a look is held to
        # exactly what the one chase gave them on this frame, breath included,
        # and no beam is above the moment's energy (see live_dimmer). So the
        # rig's total is what it was on every frame and only where the light
        # falls changes. A ceiling at the low point of the breath was tried:
        # it made the rig smoother, and the release of a mispredicted drop's
        # dip then became the largest rise in the build, which a contract
        # test forbids. The drop, the snare accent and every other fixture
        # family are not touched.
        beam_levels: Dict[str, float] = {}
        dimmer_look = self._rebuild_dimmer
        if (
            looks_light_beams
            and chase_order
            and not drop_look
            and not snare_strobe_on
        ):
            ceiling: Optional[float] = None
            if section == "breakdown":
                ceiling = _BREAKDOWN_LEVEL
            elif chase_active and chase_head >= 0:
                ceiling = own_chase_bump * sum(
                    _own_chase_peak(k) for k in range(len(chase_order))) / len(chase_order)
            if ceiling is not None:
                beam_levels = live_dimmer.crossfaded(
                    dimmer_look, self._rebuild_dimmer_prev, live_dimmer.beam_places(chase_order),
                    dimmer_beats, self._rebuild_dimmer_changed_beats, ceiling,
                )

        snapshot = []
        slots = self._palette_slots
        slots.clear()
        for i, fixture in enumerate(all_fixtures):
            ftype = str(getattr(fixture, "fixture_type", "") or "").lower()
            is_mover = _is_motion_capable(fixture)

            # Position: the look gives this head a point in the room to aim
            # at, moving in time with the beat clock, and the aim turns that
            # into pan and tilt from where the head hangs. The club style leans
            # the size and speed.
            head = look_rig.by_id.get(str(fixture.id)) if is_mover else None
            if head is not None:
                fid = head.fid
                target_pan, target_tilt = live_looks.head_pan_tilt(
                    pattern, head, look_rig, beats, motion, speed=move_speed, amp=move_amp,
                )
                # Never ask for a step a head cannot make: a change of pattern
                # or section is a glide to the new position, not a jump.
                last = self._rebuild_head_pos.get(fid)
                held = mib.held.get(fid) if mib.held else None
                if held is not None and held.pattern is not None and last is not None:
                    # D10: lit, it keeps running the look it shows; the move in
                    # black (after the mix, `_apply_move_in_black`) knows where
                    # the new look would have sent it.
                    mib.frame[fid] = (last, (target_pan, target_tilt), float(delta_time or 0.0))
                    target_pan, target_tilt = live_looks.head_pan_tilt(
                        held.pattern, head, look_rig, beats, held.motion, speed=held.speed, amp=held.amp)
                if last is None:
                    pan, tilt = target_pan, target_tilt
                else:
                    pan = live_moves.slew(last[0], target_pan, live_moves.MAX_PAN_DEG_PER_S, delta_time)
                    tilt = live_moves.slew(last[1], target_tilt, live_moves.MAX_TILT_DEG_PER_S, delta_time)
                self._rebuild_head_pos[fid] = (pan, tilt)

                fixture.pan = max(-270.0, min(270.0, float(pan)))
                fixture.tilt = max(-135.0, min(135.0, float(tilt)))
            else:
                fixture.pan = 0.0
                fixture.tilt = 0.0

            # Dimmer policy: chase in verse/buildup/chorus, strobe on drop, calm breakdown.
            # All paths scale from zero when no audio — beams form on activation.
            role = roles.get(str(fixture.id), live_roles.BED)
            # D8: the drop's strobe runs on the fixture's own shutter or strobe
            # channel where its profile has one that can run at this rate.
            # Its dimmer is then held steady for the window, not flicked.
            # Every other fixture flicks its dimmer, as before.
            shutter_strobe = drop_strobe_on and self._drive_strobe(fixture, drop_strobe_freq)
            if role == live_roles.ACCENT and (section == "breakdown" or not (drop_look or snare_strobe_on)):
                # A strobe is dark outside the drop. Inside it, it does exactly
                # what the rest of the rig does - the sustained drop level with
                # the governed flashes on top - so the drop is, frame for frame,
                # what it was before strobes had a role, and a strobe can never
                # deepen or add to a flash.
                dim = 0.0
            elif section == "breakdown":
                dim = energy * beam_levels.get(str(fixture.id), _BREAKDOWN_LEVEL)
            elif drop_look:
                dim = 1.0 if (strobe_flash or shutter_strobe) else drop_bed
            elif snare_strobe_on:
                dim = 1.0 if snare_strobe_flash else energy * 0.16
            elif role == live_roles.BAR:
                bar_u, bar_row = bar_places.get(str(fixture.id), (0.0, 0))
                dim = energy * base_floor * live_roles.bar_shape(bar_u, bar_row, beats, section)
            elif role == live_roles.WASH:
                dim = energy * base_floor * live_roles.WASH_LEVEL
            elif role == live_roles.BED:
                _, bed_row = bed_places.get(str(fixture.id), (0.0, 0))
                dim = energy * base_floor * live_roles.bed_shape(bed_row, beats)
            elif chase_active and is_mover and chase_head >= 0 and fixture.id in chase_index:
                if str(fixture.id) in beam_levels:
                    # The look's dimmer effect and chase style.
                    dim = min(1.0, energy * beam_levels[str(fixture.id)])
                else:
                    # Multi-head chase with short tails for stronger fixture-to-fixture bumps.
                    best_peak = _own_chase_peak(chase_index[fixture.id])
                    dim = min(1.0, best_peak * own_chase_bump * energy)
            else:
                dim = energy * base_floor
            # The speculative dip, applied as a fraction of whatever the frame
            # was going to be so a dip at zero energy is still zero.
            dim *= 1.0 - self._drop_dip
            fixture.dimmer = max(0.0, min(1.0, dim))
            audience_cap = max(0.0, min(1.0, float(self.config.audience_intensity_cap)))
            if fixture.dimmer > audience_cap:
                self._record_safety_event(
                    "audience_intensity_clamped",
                    {
                        "fixture_id": fixture.id,
                        "requested": round(float(fixture.dimmer), 3),
                        "applied": round(float(audience_cap), 3),
                    },
                    throttle_s=1.0,
                    throttle_key="audience_intensity_clamped",
                )
            fixture.dimmer = min(fixture.dimmer, audience_cap)

            # Optional "move-in-brightness restraint" policy for cleaner live looks.
            if (
                not self.config.movement_when_bright
                and (not strobe_on)
                and fixture.dimmer >= float(self.config.bright_movement_dimmer_threshold)
            ):
                cap = max(0.0, float(self.config.bright_movement_pan_tilt_cap_deg))
                fixture.pan = max(-cap, min(cap, fixture.pan))
                fixture.tilt = max(-cap, min(cap, fixture.tilt))

            # Color policy: stable mood color + beat accents, pure white only on strobe flash.
            if (strobe_on and strobe_flash) or shutter_strobe:
                fixture.red = 1.0
                fixture.green = 1.0
                fixture.blue = 1.0
            else:
                # The bed takes the second colour; beams and bars take the first.
                if role in (live_roles.WASH, live_roles.BED):
                    cr, cg, cb = bed_color
                    slots[str(fixture.id)] = palette_cap.BED
                elif role == live_roles.BAR and bar_color is not None:
                    cr, cg, cb = bar_color
                    slots[str(fixture.id)] = palette_cap.BARS
                else:
                    cr, cg, cb = base_color.r, base_color.g, base_color.b
                    # #71: the bars show the beams' colour in the designed look.
                    slots[str(fixture.id)] = palette_cap.BARS if role == live_roles.BAR else palette_cap.BEAMS
                fixture.red = max(0.0, min(1.0, cr * (1.0 - white_accent) + white_accent))
                fixture.green = max(0.0, min(1.0, cg * (1.0 - white_accent) + white_accent))
                fixture.blue = max(0.0, min(1.0, cb * (1.0 - white_accent) + white_accent))
                # Apply section narrative shaping (saturation/whiteness/accent behavior).
                # D12b: a designed scheme is shown as designed; the narrative's
                # desaturation and red/blue swaps would undo the pair.
                if scheme_roles is None:
                    self._apply_palette_narrative_to_fixture(fixture, i, section)
                if head is not None and (mib.held or mib.fades):
                    self._mib_colour(fixture, i, role, white_accent)

            snapshot.append({
                'id': fixture.id,
                'dmx_address': int(getattr(fixture, 'dmx_address', 0) or 0),
                'universe': int(getattr(fixture, 'universe', 0) or 0),
                'pan': fixture.pan,
                'tilt': fixture.tilt,
                'dimmer': fixture.dimmer,
                'r': fixture.red,
                'g': fixture.green,
                'b': fixture.blue,
            })
        self._fixture_state_snapshot = snapshot

    # Audio older than this is treated as lost.
    AUDIO_STALE_S = _AUDIO_LOSS_AFTER_S
    # Where the analysed levels settle while the feed is gone, for renderers
    # that read them directly: a calm, lit room rather than a dark one (the
    # cable may be the only thing that stopped) and rather than the last beat
    # replayed for ever. The rebuild renderer shows the ambient hold instead.
    AUDIO_IDLE_LEVEL = 0.25
    AUDIO_IDLE_SETTLE_S = 3.0

    @property
    def audio_age(self) -> Optional[float]:
        """Seconds since the last audio update, or None before any arrived."""
        if self._last_audio_t is None:
            return None
        return max(0.0, self.time - self._last_audio_t)

    def _settle_if_audio_lost(self, delta_time: float) -> None:
        """Stop following music that is no longer arriving, on every renderer.

        Nothing refreshed the audio state when the feed died (capture thread
        gone, cable out, sender crashed), so the show kept dancing to the last
        chunk all night: energy frozen, and is_beat stuck on, which also counted
        a new bar every frame and broke every bar-based hold.
        """
        age = self.audio_age
        if age is None or age < self.AUDIO_STALE_S:
            return
        self.audio_features.is_beat = False
        self.audio_features.beat_intensity = 0.0
        self.audio_state.is_beat = False
        # A room that never heard music before the feed went has nothing to
        # hold, and stays dark, the same rule as the ambient hold.
        idle = self.AUDIO_IDLE_LEVEL if self._music_heard else 0.0
        pull = min(1.0, max(0.0, float(delta_time or 0.0)) / self.AUDIO_IDLE_SETTLE_S)
        for target in (self.audio_features, self.audio_state):
            for band in ("energy", "bass", "mid", "high"):
                value = float(getattr(target, band, 0.0) or 0.0)
                setattr(target, band, value + (idle - value) * pull)
        # Backlog #63: the level the rig renders at settles the same way.
        if self._level_energy is not None:
            self._level_energy += (idle - self._level_energy) * pull
        # Backlog #64: and so does the section detector's unclipped input.
        if self._detector_raw is not None:
            self._detector_raw += (idle - self._detector_raw) * pull
        if hasattr(self.audio_state, "spectral_flux"):
            self.audio_state.spectral_flux = 0.0

    def _audio_loss_check(self) -> None:
        """Notice audio that was playing and has stopped arriving at all.

        Only after music has been heard: a rig with no audio source yet, or one
        the operator stopped, has nothing to hold. Only when nothing arrives:
        silence that keeps arriving is music that stopped, and stays dark.
        """
        if self._audio_lost or not self._music_heard or self._last_audio_t is None:
            return
        if (self.time - self._last_audio_t) < _AUDIO_LOSS_AFTER_S:
            return
        self._audio_lost = True
        logger.warning(
            "No audio for %.1f s after music was playing; holding an ambient look",
            self.time - self._last_audio_t,
        )
        # The last analysis frame is stale. Nothing may fire from it: no beat,
        # no accent window, no drop dip left half applied.
        self.audio_features.is_beat = False
        self.audio_state.is_beat = False
        self._rebuild_drop_until = -999.0
        self._rebuild_snare_strobe_until = -999.0
        self._drop_hit_until = -999.0
        self._drop_dip = 0.0
        self._drop_armed = False

    def _apply_ambient_hold(self, delta_time: float) -> None:
        """Cross the rendered frame to the ambient look while audio is lost.

        The look is the song's current colour at a fixed low level, with movers
        drifting slowly around home: what an operator would leave up while the
        DJ fixes a cable. It fades in over `_AMBIENT_FADE_IN_S` and back out over
        `_AMBIENT_FADE_OUT_S` once audio returns. Blackout and the grand master
        still apply on top, at the render step.
        """
        dt = float(delta_time) if delta_time else 0.0
        if not (0.0 < dt <= 0.25):
            dt = 1.0 / 60.0
        if self._audio_lost:
            self._ambient_mix = min(1.0, self._ambient_mix + dt / _AMBIENT_FADE_IN_S)
        else:
            self._ambient_mix = max(0.0, self._ambient_mix - dt / _AMBIENT_FADE_OUT_S)
        mix = self._ambient_mix
        if mix <= 0.0:
            return

        fixtures = self.fixtures.get_fixtures_in_group("all")
        base = self._rebuild_base_color
        audience_cap = max(0.0, min(1.0, float(self.config.audience_intensity_cap)))
        level = min(_AMBIENT_HOLD_LEVEL, audience_cap)
        drift = 2.0 * math.pi * _AMBIENT_DRIFT_HZ * self.time
        count = max(1, len(fixtures))
        by_id = {}
        for i, fixture in enumerate(fixtures):
            offset = 2.0 * math.pi * i / count
            fixture.dimmer = max(0.0, min(1.0, fixture.dimmer + (level - fixture.dimmer) * mix))
            fixture.red = fixture.red + (base.r - fixture.red) * mix
            fixture.green = fixture.green + (base.g - fixture.green) * mix
            fixture.blue = fixture.blue + (base.b - fixture.blue) * mix
            if "pan" in (getattr(fixture, "channels", {}) or {}):
                pan = _AMBIENT_PAN_DEG * math.sin(drift + offset)
                tilt = _AMBIENT_TILT_DEG * math.sin(0.5 * drift + offset)
                fixture.pan = fixture.pan + (pan - fixture.pan) * mix
                fixture.tilt = fixture.tilt + (tilt - fixture.tilt) * mix
            by_id[fixture.id] = fixture
        for entry in self._fixture_state_snapshot or []:
            fixture = by_id.get(entry.get("id"))
            if fixture is None:
                continue
            entry.update(
                pan=fixture.pan, tilt=fixture.tilt, dimmer=fixture.dimmer,
                r=fixture.red, g=fixture.green, b=fixture.blue,
            )

    # ------------------------------------------------------------------
    # Idle look
    # ------------------------------------------------------------------

    def _idle_look_after_s(self) -> float:
        """Seconds of silence before the idle look, or 0 when it is switched off."""
        try:
            after = float(self.config.idle_look_after_seconds)
        except (TypeError, ValueError):
            return 0.0
        return after if math.isfinite(after) and after > 0.0 else 0.0

    @property
    def silence_seconds(self) -> float:
        """How long the audio has been below the silence threshold, on engine time."""
        if self._idle_silence_since is None:
            return 0.0
        return max(0.0, self.time - self._idle_silence_since)

    @property
    def idle_look_active(self) -> bool:
        """True while a long silence has the rig on its idle look."""
        return bool(self._idle_active)

    def _idle_look_step(self, delta_time: float) -> None:
        """Decide whether the room has been silent long enough for the idle look.

        Counted on engine time, from the level each audio block arrived at:

        * a quiet block starts the count, and it runs until music returns;
        * music has returned once `idle_look_resume_seconds` of level above
          the threshold have added up. They need not be unbroken: a dry kick
          on its own is quiet between the hits, so quiet gaps of up to
          `_IDLE_GAP_S` are forgiven. A longer gap starts the sum again, so
          a blip neither drops the look nor restarts the count;
        * an input that never arrived, or that the operator stopped, counts
          nothing: there the room stays dark, as it always has;
        * a feed that dies mid-silence keeps counting, so the look holds. One
          that dies mid-music is the ambient hold's business, not this one's.

        Only in auto mode. A look the operator set by hand is theirs.
        """
        after = self._idle_look_after_s()
        if after <= 0.0 or self._last_audio_t is None:
            self._idle_silence_since = None
            self._idle_last_loud_t = None
            self._idle_loud_time = 0.0
            self._idle_active = False
            return
        dt = float(delta_time) if delta_time else 0.0
        if not (0.0 < dt <= self.MAX_FRAME_DELTA):
            dt = 0.0

        now = self.time
        loud = self._idle_audio_loud
        if loud:
            self._idle_loud_time += dt
            self._idle_last_loud_t = now
        elif self._idle_last_loud_t is None or now - self._idle_last_loud_t > _IDLE_GAP_S:
            self._idle_loud_time = 0.0
        try:
            resume = max(0.0, float(self.config.idle_look_resume_seconds))
        except (TypeError, ValueError):
            resume = 0.0
        if self._idle_loud_time > 0.0 and self._idle_loud_time >= resume:
            # Music, and it stays music through the gaps between its notes.
            self._idle_silence_since = None
        elif not loud and self._idle_silence_since is None:
            # Counted from the last sound, not from when the gap ran out.
            last = self._idle_last_loud_t
            self._idle_silence_since = now if last is None else min(now, last)

        active = (
            bool(self.config.auto_mode)
            and self._idle_silence_since is not None
            and (now - self._idle_silence_since) >= after
        )
        if active != self._idle_active:
            self._idle_active = active
            if active:
                logger.info("Silent for %.0f s; fading to the idle look", after)
            else:
                logger.info("Leaving the idle look")

    def _idle_look_spec(self) -> Tuple[str, dict]:
        """The configured idle look, or the default when the name is not one."""
        name = str(getattr(self.config, "idle_look_name", "") or "").strip().lower()
        spec = _IDLE_LOOKS.get(name)
        if spec is not None:
            return name, spec
        if name != self._idle_unknown_look:
            self._idle_unknown_look = name
            logger.warning(
                "Unknown idle look %r; using %r. Known looks: %s",
                name, _IDLE_LOOK_DEFAULT, ", ".join(sorted(_IDLE_LOOKS)),
            )
        return _IDLE_LOOK_DEFAULT, _IDLE_LOOKS[_IDLE_LOOK_DEFAULT]

    def _apply_idle_look(self, delta_time: float) -> None:
        """Cross the rendered frame to the idle look after a long silence.

        Runs after the renderer and after the ambient hold, on the fixtures
        themselves, so what it leaves goes out through `_emit_dmx` and the
        output stage like any other frame: the grand master scales it, a
        latched blackout holds it dark and strobe fixtures stay off.

        Every fixture but a dedicated strobe sits at one low level in one
        colour, with its strobe at zero. Heads go home, or drift slowly round
        it. It fades in over `idle_look_fade_seconds` and out over
        `_IDLE_FADE_OUT_S`, and neither is a flash.
        """
        dt = float(delta_time) if delta_time else 0.0
        if not (0.0 < dt <= 0.25):
            dt = 1.0 / 60.0
        if self._idle_active:
            try:
                fade = float(self.config.idle_look_fade_seconds)
            except (TypeError, ValueError):
                fade = 0.0
            if math.isfinite(fade) and fade > 0.0:
                self._idle_mix = min(1.0, self._idle_mix + dt / fade)
            else:
                self._idle_mix = 1.0
        else:
            self._idle_mix = max(0.0, self._idle_mix - dt / _IDLE_FADE_OUT_S)
        mix = self._idle_mix

        fixtures = self.fixtures.get_fixtures_in_group("all")
        if mix <= 0.0:
            if self._idle_held:
                # Hand back the emitters the look was holding.
                for fixture in fixtures:
                    for attr, value in self._idle_held.get(fixture.id, {}).items():
                        setattr(fixture, attr, value)
                self._idle_held = {}
            return

        _, spec = self._idle_look_spec()
        rgb = spec["rgb"]
        if rgb is None:
            base = self._rebuild_base_color
            rgb = (base.r, base.g, base.b)
        targets = {"white": spec["white"], "amber": spec["amber"]}
        try:
            level = float(self.config.idle_look_level)
        except (TypeError, ValueError):
            level = 0.0
        if not math.isfinite(level):
            level = 0.0
        audience_cap = max(0.0, min(1.0, float(self.config.audience_intensity_cap)))
        level = max(0.0, min(1.0, level, audience_cap))
        drift = 2.0 * math.pi * _AMBIENT_DRIFT_HZ * self.time
        count = max(1, len(fixtures))
        by_id = {}
        for i, fixture in enumerate(fixtures):
            held = self._idle_held.get(fixture.id)
            if held is None:
                held = self._idle_held[fixture.id] = {
                    attr: float(getattr(fixture, attr, 0.0) or 0.0)
                    for attr in _IDLE_HELD_ATTRS
                }
            # A strobe fixture has no gentle setting. It sits the look out.
            target = 0.0 if is_strobe_fixture(fixture) else level
            fixture.dimmer = max(0.0, min(1.0, fixture.dimmer + (target - fixture.dimmer) * mix))
            fixture.red = fixture.red + (rgb[0] - fixture.red) * mix
            fixture.green = fixture.green + (rgb[1] - fixture.green) * mix
            fixture.blue = fixture.blue + (rgb[2] - fixture.blue) * mix
            # No rate is a gentle one: the strobe is off for as long as any of
            # the look is showing.
            fixture.strobe = 0.0
            fixture.strobe_hz = 0.0
            for attr in _IDLE_HELD_ATTRS[1:]:
                was = held[attr]
                setattr(fixture, attr, was + (targets.get(attr, 0.0) - was) * mix)
            if "pan" in (getattr(fixture, "channels", {}) or {}):
                pan = tilt = 0.0
                if spec["drift"]:
                    offset = 2.0 * math.pi * i / count
                    pan = _AMBIENT_PAN_DEG * math.sin(drift + offset)
                    tilt = _AMBIENT_TILT_DEG * math.sin(0.5 * drift + offset)
                fixture.pan = fixture.pan + (pan - fixture.pan) * mix
                fixture.tilt = fixture.tilt + (tilt - fixture.tilt) * mix
            by_id[fixture.id] = fixture
        for entry in self._fixture_state_snapshot or []:
            fixture = by_id.get(entry.get("id"))
            if fixture is None:
                continue
            entry.update(
                pan=fixture.pan, tilt=fixture.tilt, dimmer=fixture.dimmer,
                r=fixture.red, g=fixture.green, b=fixture.blue,
            )

    def idle_look_status(self) -> Dict:
        """The idle look's state, for the status payloads the UI reads."""
        name, _ = self._idle_look_spec()
        return {
            "idle_look_active": self.idle_look_active,
            # How far the fade has got, 0-1. Not the look's dimmer level.
            "idle_look_mix": round(float(self._idle_mix), 3),
            "idle_look": name,
            "idle_look_after_seconds": self._idle_look_after_s(),
            "silence_seconds": round(self.silence_seconds, 2),
        }

    @property
    def audio_input_lost(self) -> bool:
        """True while music has stopped arriving and the ambient look holds."""
        return bool(self._audio_lost)

    def audio_input_stopped(self) -> None:
        """The operator stopped the audio input on purpose: hold nothing.

        Without this, stopping capture from the UI would read as a lost cable
        and light the room two seconds later. The last analysis frame is
        replaced with silence too, so the rig does not keep rendering it.
        """
        try:
            self.update_audio()
        except Exception:
            pass
        self._music_heard = False
        self._last_audio_t = None
        self._audio_lost = False
        self._ambient_mix = 0.0
        # The update_audio() above was silence of our own making; it must not
        # start the idle look's count. The look comes down with the input.
        self._idle_audio_loud = False
        self._idle_silence_since = None
        self._idle_last_loud_t = None
        self._idle_loud_time = 0.0
        self._idle_active = False
        # Whatever plays next may come from another input at another level.
        self.decision.reset_dynamics()

    def _rebuild_get_emotional_color(self, section: str) -> RGB:
        """Return mood color from valence/arousal with section-aware warmth/coolth shaping."""
        v = max(0.0, min(1.0, float(self.audio_features.valence)))
        a = max(0.0, min(1.0, float(self.audio_features.arousal)))

        calm_sad = RGB(0.24, 0.22, 0.48)      # cool violet
        calm_happy = RGB(0.30, 0.56, 0.94)    # airy blue
        hype_sad = RGB(0.92, 0.22, 0.34)      # tense red
        hype_happy = RGB(0.98, 0.52, 0.20)    # euphoric amber

        low = calm_sad.blend(calm_happy, v)
        high = hype_sad.blend(hype_happy, v)
        mood = low.blend(high, a)

        section = (section or "verse").lower()
        if section in {"breakdown", "bridge"}:
            return mood.blend(RGB(0.85, 0.88, 1.0), 0.14)
        if section in {"buildup"}:
            return mood.blend(RGB(1.0, 0.62, 0.26), 0.08)
        if section in {"drop", "chorus"}:
            return mood.blend(RGB(1.0, 0.92, 0.86), 0.05)
        return mood

    def _apply_clocked_chase_pattern(self, chase_intensity: float = 0.0):
        """Apply deterministic, in-order fixture chases for non-reactive busking mode."""
        bars = max(0, int(getattr(self.audio_state, "bars_elapsed", 0) or 0))
        stride = max(4, int(self.config.movement_rotation_bars or 16) // 2)
        idx = (bars // stride) % len(self._clocked_chase_cycle)

        direction_name, speed_name, width, tail, intensity = self._clocked_chase_cycle[idx]
        from ..lighting.pro_effects import ChaseDirection, ChaseSpeed

        direction_map = {
            "forward": ChaseDirection.FORWARD,
            "backward": ChaseDirection.BACKWARD,
            "bounce": ChaseDirection.BOUNCE,
            "center_out": ChaseDirection.CENTER_OUT,
        }
        speed_map = {
            "quarter": ChaseSpeed.QUARTER_NOTE,
            "eighth": ChaseSpeed.EIGHTH_NOTE,
            "half": ChaseSpeed.HALF_NOTE,
            "whole": ChaseSpeed.WHOLE_NOTE,
        }

        idx_changed = idx != self._clocked_chase_active_index
        if idx_changed:
            self._clocked_chase_active_index = idx
            self.pro_effects.chase.set_params(
                direction=direction_map.get(direction_name, ChaseDirection.FORWARD),
                width=int(width),
                tail_length=int(tail),
            )
            self.pro_effects.chase.set_bpm_locked_speed(
                speed_map.get(speed_name, ChaseSpeed.QUARTER_NOTE)
            )

        target_intensity = max(0.0, min(1.0, float(chase_intensity) * float(intensity)))
        if idx_changed or abs(target_intensity - self._clocked_chase_last_intensity) > 0.01:
            self._clocked_chase_last_intensity = target_intensity
            self.pro_effects.chase.set_params(intensity=target_intensity)

    def _get_chase_bump_level(self) -> float:
        """Beat-locked bump envelope for active chase steps (keeps them alive, not static)."""
        beat_phase = float(self.beat_phase)
        # Fast peak at beat start, then smooth decay.
        if beat_phase < 0.22:
            peak = 1.0 - (beat_phase / 0.22)
            return 0.72 + 0.28 * peak
        return 0.72

    # === Phase-locked musical clock ===

    def _beat_clock_advance(self, delta_time: float):
        """Advance the musical clock by one render frame.

        Runs inside the 60 fps path and must never raise: every branch here is
        a guard against a value that would otherwise poison the whole frame.
        """
        period = self._clock_period
        if not (0.02 < period < 4.0):
            period = 60.0 / 128.0
            self._clock_period = period

        dt = delta_time if delta_time else 0.0
        if not (0.0 < dt < 1.0):
            dt = 0.0
        step = dt / period

        pending = self._clock_pending
        if pending:
            if -1.0 < pending < 1.0:
                cap = _CLOCK_MAX_SLEW * step
                absorb = max(-cap, min(cap, pending))
                self._clock_pending = pending - absorb
                self._clock_absorbed += absorb
                step += absorb
            else:
                self._clock_pending = 0.0

        beats = self._clock_beats + step
        if not (-1.0e9 < beats < 1.0e9):
            beats = 0.0
            self._clock_pending = 0.0
            self._clock_absorbed = 0.0
            self._clock_locked = False
        self._clock_beats = beats
        self.beat_phase = beats % 1.0
        self.bar_phase = ((beats - self._clock_bar_offset) * 0.25) % 1.0

    def _beat_clock_bars(self) -> float:
        """Bars elapsed on the locked clock, aligned to the detected downbeat."""
        return (self._clock_beats - self._clock_bar_offset) * 0.25

    def _beat_clock_reset(self):
        """Forget everything the clock believes; the audio stream restarted."""
        self._clock_comb[:] = 0.0
        self._clock_comb2[:] = 0.0
        self._clock_comb_norm = 1e-9
        self._clock_norm_peak = 1e-9
        self._clock_zp = 0j
        self._clock_zp_norm = 1e-9
        self._clock_locked = False
        self._clock_conf = 0.0
        self._clock_pending = 0.0
        self._clock_absorbed = 0.0
        self._clock_evidence = 0.0
        self._clock_challenge = 0.0
        self._clock_prev_loudness = 0.0
        self._clock_anchor_bpm = None
        self._clock_anchor_trust = 0.0
        self._clock_overruled = None

    def _beat_clock_anchor(self, reported: float) -> Optional[float]:
        """The tempo a trusted drum-aware analyser names, or None (see `_CLOCK_ANCHOR_TRUST`)."""
        confidence = self._reported_tempo_confidence
        if confidence is None or not (40.0 <= reported <= 260.0):
            self._clock_anchor_bpm, self._clock_anchor_trust = None, 0.0
            return None
        previous = self._clock_anchor_bpm
        if previous is None or abs(math.log(reported / previous)) >= _CLOCK_SAME_TEMPO_LOG:
            self._clock_anchor_trust = float(confidence)
        else:
            self._clock_anchor_trust = max(self._clock_anchor_trust, float(confidence))
        self._clock_anchor_bpm = reported
        return reported if self._clock_anchor_trust >= _CLOCK_ANCHOR_TRUST else None

    def _beat_clock_observe(self, energy: float, bpm: float, is_beat: bool, beat_number: int):
        """Fold one analysis block into the musical clock.

        The engine never sees audio, only one loudness value per analysis block
        (~21 Hz). That is still far above the beat rate, so the positive
        difference of block loudness is an onset envelope, and a complex comb
        over it recovers tempo and phase to a few milliseconds — much finer than
        the block grid the analyser's own beat events are quantised to.
        """
        now = float(self.time) + (time.monotonic() - float(self.last_update))
        if not (float(self.time) - 1.0 < now < float(self.time) + 1.0):
            now = float(self.time)

        last = self._clock_last_audio_t
        if last is not None:
            gap = now - last
            if 0.004 < gap < 0.5:
                self._clock_hop += (gap - self._clock_hop) * 0.25
            elif gap > 2.0 or gap < -_CLOCK_BACKWARDS_RESET_S:
                self._beat_clock_reset()
            elif gap <= 0.0:
                # Stamped no later than the last block: a coarse or racing
                # clock, not a restart. Wiping the lock here made the next
                # adopt snap the phase by up to half a beat. Time only runs on.
                now = last
        self._clock_last_audio_t = now
        hop = self._clock_hop

        level = max(0.0, min(4.0, float(energy)))
        loudness = math.log1p(level * _CLOCK_LOG_GAIN)
        onset = loudness - self._clock_prev_loudness
        self._clock_prev_loudness = loudness
        if onset < 0.0:
            onset = 0.0

        t = now - (0.5 + _CLOCK_ONSET_LEAD) * hop

        if self._clock_absorbed:
            # The phase reference moved under the accumulator; rotate what it
            # already holds so the next error is measured against the new phase.
            turn = -2.0 * math.pi * self._clock_absorbed
            self._clock_zp *= complex(math.cos(turn), math.sin(turn))
            self._clock_absorbed = 0.0

        decay_comb = math.exp(-hop / _CLOCK_COMB_TAU)
        decay_phase = math.exp(-hop / _CLOCK_PHASE_TAU)
        self._clock_comb *= decay_comb
        self._clock_comb2 *= decay_comb
        self._clock_comb_norm *= decay_comb
        self._clock_zp *= decay_phase
        self._clock_zp_norm *= decay_phase

        if onset > 1e-7:
            self._clock_comb += onset * np.exp(-2j * math.pi * _CLOCK_CAND_F * t)
            self._clock_comb2 += onset * np.exp(-4j * math.pi * _CLOCK_CAND_F * t)
            self._clock_comb_norm += onset
            lead = max(-hop, min(hop, t - float(self.time)))
            phi = -2.0 * math.pi * (self._clock_beats + lead / self._clock_period)
            self._clock_zp += onset * complex(math.cos(phi), math.sin(phi))
            self._clock_zp_norm += onset
        self._clock_norm_peak = max(self._clock_norm_peak * math.exp(-hop / _CLOCK_NORM_PEAK_TAU_S),
                                    self._clock_comb_norm)

        if level > 1e-4:
            self._clock_evidence = min(30.0, self._clock_evidence + hop)
        else:
            self._clock_evidence = max(0.0, self._clock_evidence - hop)

        self._clock_conf = abs(self._clock_zp) / max(1e-9, self._clock_zp_norm)
        self._beat_clock_align_bar(is_beat, beat_number)
        anchor = self._beat_clock_anchor(float(bpm))
        overruled = self._clock_overruled
        overruling = False
        if overruled is not None:
            if anchor is not None and now < overruled[1] and abs(math.log(anchor / overruled[0])) < _CLOCK_SAME_TEMPO_LOG:
                anchor = None
                overruling = True
            elif anchor is None or now >= overruled[1] or abs(math.log(anchor / overruled[0])) >= _CLOCK_SAME_TEMPO_LOG:
                self._clock_overruled = None

        if self._clock_comb_norm < 1e-6 or self._clock_evidence < 0.2:
            return

        score = (np.abs(self._clock_comb) + _CLOCK_HARMONIC * np.abs(self._clock_comb2))
        score = score / self._clock_comb_norm
        top_score = float(score.max())
        if top_score <= 0.0 or (top_score - float(np.median(score))) < _CLOCK_ACQUIRE_MIN_CONTRAST * top_score:
            # Nothing periodic heard: no tempo to take. A locked clock runs on
            # at the tempo it holds, the phase loop idle with nothing to follow.
            return
        weight = _CLOCK_PRIOR
        reported = float(bpm)
        tempo_confidence = self._reported_tempo_confidence
        if 40.0 <= reported <= 260.0 and not tempo_confidence:
            log_reported = math.log(reported)
            bump = np.zeros_like(weight)
            for octave in (1.0, 0.5, 2.0):
                bump += np.exp(
                    -0.5 * ((_CLOCK_LOG_CAND - (log_reported + math.log(octave))) / 0.10) ** 2
                )
            weight = weight * (1.0 + _CLOCK_REPORTED_WEIGHT * bump)
        total = score * weight
        best = int(np.argmax(total))

        # The comb owns the tempo; a confident analyser only says which metrical
        # level of it the music is at. It is consulted at the two moments the
        # clock takes a tempo (acquiring, and a challenge that succeeds) and to
        # refuse a challenger that is only another level of the tempo already
        # held. It never pulls the clock anywhere the comb does not hear a
        # pulse, so while a DJ changes tempo and the analyser lags behind, the
        # new tempo is not a relative of the old, and the comb follows it alone.
        levels = bool(tempo_confidence) and 40.0 <= reported <= 260.0
        if levels:
            best = self._beat_clock_level(best, score, reported)

        if not self._clock_locked:
            if (self._clock_evidence >= _CLOCK_EVIDENCE_S and score[best] >= _CLOCK_ACQUIRE_FLOOR
                    and _clock_is_peak(score, best)):
                self._beat_clock_adopt(best, t, snap=True, score=score)
            return

        held_bpm = 60.0 / self._clock_period
        here = int(np.argmin(np.abs(_CLOCK_LOG_CAND - math.log(held_bpm))))
        same_tempo_other_level = (
            levels
            and abs(math.log(held_bpm / reported)) < _CLOCK_LEVEL_MATCH
            and _clock_relative(float(_CLOCK_CAND_BPM[best]), held_bpm)
        )
        # And the other way round: the clock locked before the analyser was
        # sure (it needs a few bars) and holds a relative of the right tempo.
        corrected = here
        if (levels
                and abs(math.log(held_bpm / reported)) >= _CLOCK_LEVEL_MATCH
                and _clock_relative(reported, held_bpm)):
            corrected = self._beat_clock_level(here, score, reported)
        # While the comb is weak (its onsets decayed below `_CLOCK_WEAK_COMB` of
        # their recent peak: the first kicks after a long breakdown), a
        # drum-aware analyser (one that publishes a tempo confidence at all,
        # even 0 through a break) still naming the held tempo keeps the clock
        # there. Those first kicks, on a comb that had decayed to almost
        # nothing, were adopted at 130 and then 116 for a second on a steady
        # 174 BPM record. A full comb is not held back here; once the
        # analyser is trusted, the #68 anchor below decides instead, and
        # only an unambiguous comb re-locks a change before the analyser.
        analyser_holds = (tempo_confidence is not None and 40.0 <= reported <= 260.0
                          and self._clock_comb_norm < _CLOCK_WEAK_COMB * self._clock_norm_peak
                          and abs(math.log(held_bpm / reported)) < _CLOCK_SAME_TEMPO_LOG)
        at_anchor = anchor is not None and abs(math.log(held_bpm / anchor)) < _CLOCK_LEVEL_MATCH
        release = False
        if anchor is not None:
            # A trusted analyser owns the tempo (#68): held at it, only an
            # unambiguous comb (see `_CLOCK_RELEASE_STRENGTH`) moves the clock;
            # away from it, only the anchor does, and only where the comb
            # hears a pulse to take the phase from.
            best_bpm = float(_CLOCK_CAND_BPM[best])
            release = at_anchor and self._beat_clock_unambiguous(best, here, score, total, held_bpm, anchor)
            if release:
                challenger = best
            elif at_anchor or not _clock_relative(best_bpm, anchor):
                # Moving the clock to the anchor needs the comb's own best at
                # the anchor or a metrical level of it, as the old level
                # correction did. In a breakdown of a 128 BPM set at -6 dB the
                # analyser published 60.3 at full confidence for a second
                # (decayed to 0 in 1.5 s) while the comb still heard 128:
                # followed, the clock sat at 60 for 14 s. Present confidence
                # is not required: Electrodoodle's analyser names 80 at 0 for
                # 20 s at a time, and the clock must come back to it then.
                challenger = None
            else:
                challenger = self._beat_clock_anchor_bin(here, score, anchor)
        elif overruling:
            # The comb overruled the anchor because it was unambiguous; the
            # tempo it took is held the same way until the anchor is back,
            # and only an equally unambiguous comb moves it again. Left to
            # the old challenge, Electrodoodle's comb flipped 120, 150 and
            # 180 every half second for the 4 s.
            challenger = (best if self._beat_clock_unambiguous(best, here, score, total, held_bpm, held_bpm)
                          else None)
        elif corrected != here:
            challenger = corrected
        elif (not same_tempo_other_level
              and not analyser_holds
              and abs(math.log(float(_CLOCK_CAND_BPM[best]) / held_bpm)) >= _CLOCK_SAME_TEMPO_LOG
              and total[best] > total[here] * _CLOCK_CHALLENGE_RATIO):
            # A neighbouring bin is the same tempo, not a new one: on a noisy
            # comb the bins either side of the held tempo trade the lead
            # several times a second, and adopting each moved the phase by up
            # to half a beat and parked the tempo on a bin. The trim below
            # follows the comb within this range instead.
            challenger = best
        else:
            challenger = None
        if (challenger is not None and anchor is None and challenger != corrected
                and not _clock_is_peak(score, challenger)):
            challenger = None
        if challenger is not None:
            self._clock_challenge += hop
            if self._clock_challenge >= _CLOCK_CHALLENGE_S:
                self._clock_challenge = 0.0
                if release:
                    self._clock_overruled = (anchor, now + _CLOCK_OVERRULE_S)
                    self._beat_clock_adopt(challenger, t, snap=False, score=score)
                elif anchor is not None:
                    self._beat_clock_adopt(challenger, t, snap=False, score=score, bpm=anchor)
                else:
                    self._beat_clock_adopt(challenger, t, snap=False, score=score)
                return
        else:
            self._clock_challenge = max(0.0, self._clock_challenge - hop)

        if at_anchor:
            # The slow trim follows the analyser's tempo, not the comb's peak
            # near it (a slope on a polyrhythm, which pinned 80 at 81.6).
            f_held = 1.0 / self._clock_period
            f = f_held + (anchor / 60.0 - f_held) * min(1.0, hop / _CLOCK_TRIM_TAU_S)
            self._clock_period = 1.0 / f
        else:
            self._beat_clock_trim(here, score, hop)

        gain =(self._clock_conf - _CLOCK_CONF_MIN) / max(1e-6, _CLOCK_CONF_GOOD - _CLOCK_CONF_MIN)
        gain = max(0.0, min(1.0, gain))
        if gain > 0.0:
            error = -math.atan2(self._clock_zp.imag, self._clock_zp.real) / (2.0 * math.pi)
            error = (error + 0.5) % 1.0 - 0.5
            loop = gain * min(1.0, hop / self._clock_period)
            self._clock_pending -= error * _CLOCK_KP * loop
            since_adopt = max(0.0, now - self._clock_adopted_at)
            ki = _CLOCK_KI + _CLOCK_KI_PULL_IN * math.exp(-since_adopt / _CLOCK_KI_PULL_IN_TAU_S)
            period = self._clock_period * (1.0 + ki * error * loop)
            self._clock_period = min(60.0 / _CLOCK_MIN_BPM, max(60.0 / _CLOCK_MAX_BPM, period))

        if at_anchor:
            # Rate only, never the phase: the trim and the loop keep their
            # say inside the band, and the band is the analyser's tempo.
            lo, hi = (60.0 / anchor) * math.exp(-_CLOCK_ANCHOR_BAND), (60.0 / anchor) * math.exp(_CLOCK_ANCHOR_BAND)
            self._clock_period = min(hi, max(lo, self._clock_period))

    @staticmethod
    def _beat_clock_unambiguous(best: int, here: int, score: np.ndarray, total: np.ndarray,
                                held_bpm: float, relative_to: float) -> bool:
        """Whether the comb's best is a new tempo plain enough to overrule an anchor.

        See `_CLOCK_RELEASE_STRENGTH`: a strong peak, the held tempo fallen
        well behind it, and no metrical level of `relative_to`.
        """
        best_bpm = float(_CLOCK_CAND_BPM[best])
        return (abs(math.log(best_bpm / held_bpm)) >= _CLOCK_SAME_TEMPO_LOG
                and total[best] > total[here] * _CLOCK_CHALLENGE_RATIO
                and score[best] >= _CLOCK_RELEASE_STRENGTH
                and score[here] <= _CLOCK_RELEASE_HELD_SHARE * float(score.max())
                and not _clock_relative(best_bpm, relative_to)
                and _clock_is_peak(score, best))

    def _beat_clock_anchor_bin(self, here: int, score: np.ndarray, anchor: float) -> Optional[int]:
        """The comb bin to take the anchor's phase from, or None when the comb hears too little there."""
        window = np.abs(_CLOCK_LOG_CAND - math.log(anchor)) < _CLOCK_TEMPO_WIDTH
        if not np.any(window):
            return None
        candidates = np.flatnonzero(window)
        peak = int(candidates[np.argmax(score[candidates])])
        if score[peak] < _CLOCK_LEVEL_MIN_SHARE * score[here]:
            return None
        return peak

    def _beat_clock_level(self, index: int, score: np.ndarray, reported: float) -> int:
        """The comb peak at the relative of `index` the analyser counts, if any.

        Returns `index` unchanged when no relative of its tempo is the
        analyser's, or when the comb hears too little at that relative to take
        a phase from it.
        """
        bpm = float(_CLOCK_CAND_BPM[index])
        for ratio in _CLOCK_LEVEL_RATIOS:
            target = bpm * ratio
            if not (_CLOCK_MIN_BPM <= target <= _CLOCK_MAX_BPM):
                continue
            if abs(math.log(target / reported)) >= _CLOCK_LEVEL_MATCH:
                continue
            window = np.abs(_CLOCK_LOG_CAND - math.log(target)) < _CLOCK_TEMPO_WIDTH
            if not np.any(window):
                return index
            candidates = np.flatnonzero(window)
            peak = int(candidates[np.argmax(score[candidates])])
            if score[peak] < _CLOCK_LEVEL_MIN_SHARE * score[index]:
                return index
            return peak
        return index

    def _beat_clock_adopt(self, index: int, t: float, snap: bool, score: Optional[np.ndarray] = None,
                          bpm: Optional[float] = None):
        """Take tempo and phase from the comb's best hypothesis.

        The tempo is the comb's peak between its bins, not the bin itself:
        the bins are 0.6% apart, and taking the bin left a steady 128 BPM
        input held at 126.74 or 129.03 (the bins either side) for as long as
        the phase loop was too unsure to trim it. Or `bpm`, when a trusted
        analyser names it (#68); the phase is still the bin's.
        """
        f = float(_CLOCK_CAND_F[index])
        arg = math.atan2(self._clock_comb[index].imag, self._clock_comb[index].real)
        # The phase is the bin's own: its comb sum is what measured it.
        target = (f * t + arg / (2.0 * math.pi)) % 1.0
        if bpm is not None and _CLOCK_MIN_BPM <= bpm <= _CLOCK_MAX_BPM:
            self._clock_period = 60.0 / bpm
        else:
            self._clock_period = 1.0 / self._beat_clock_peak_f(index, score)
        here = self._clock_beats + (t - float(self.time)) / self._clock_period
        delta = (target - here + 0.5) % 1.0 - 0.5
        if snap:
            # Only while there is no lock at all, so nothing on stage is moving
            # to the old phase yet.
            self._clock_beats += delta
            self._clock_pending = 0.0
        else:
            self._clock_pending = delta
        self._clock_zp = 0j
        self._clock_zp_norm = 1e-9
        self._clock_absorbed = 0.0
        self._clock_locked = True
        self._clock_adopted_at = float(self.time)

    def _beat_clock_trim(self, here: int, score: np.ndarray, hop: float) -> None:
        """Ease the held tempo toward the comb's peak near it, whatever the phase confidence.

        The phase loop trims the tempo only as far as it trusts its phase, so
        on loose material it barely trims at all. This follows the comb's own
        peak (between bins) within `_CLOCK_SAME_TEMPO_LOG` of the held tempo,
        slowly enough to average the comb's block-to-block noise. It changes
        only the rate, never the phase.
        """
        lo = max(1, here - _CLOCK_TRIM_BINS)
        hi = min(len(score) - 1, here + _CLOCK_TRIM_BINS + 1)
        if hi - lo < 3:
            return
        window = score[lo:hi]
        peak = lo + int(np.argmax(window))
        top = float(score[peak])
        # Only a real peak: one that stands clear of its neighbourhood and is
        # higher than both of its neighbours. A comb with nothing in it (one
        # onset, a flat level) scores the same everywhere, and following its
        # float noise walked the tempo by a bin every few seconds.
        if not (top > 0.0 and (top - float(np.min(window))) >= _CLOCK_TRIM_MIN_CONTRAST * top
                and 0 < peak < len(score) - 1
                and top > float(score[peak - 1]) and top > float(score[peak + 1])):
            return
        f_peak = self._beat_clock_peak_f(peak, score)
        f_held = 1.0 / self._clock_period
        if not abs(math.log(f_peak / f_held)) < _CLOCK_SAME_TEMPO_LOG:
            return
        f = f_held + (f_peak - f_held) * min(1.0, hop / _CLOCK_TRIM_TAU_S)
        self._clock_period = min(60.0 / _CLOCK_MIN_BPM, max(60.0 / _CLOCK_MAX_BPM, 1.0 / f))

    @staticmethod
    def _beat_clock_peak_f(index: int, score: Optional[np.ndarray]) -> float:
        """The comb's peak frequency near bin `index`, by a parabola through it and its neighbours.

        On the log-tempo axis the bins are evenly spaced, so the vertex of the
        parabola through three scores is the peak to a small fraction of a
        bin. Falls back to the bin when it is not a local peak of the score.
        """
        f = float(_CLOCK_CAND_F[index])
        if score is None or not (0 < index < len(score) - 1):
            return f
        left, mid, right = float(score[index - 1]), float(score[index]), float(score[index + 1])
        curve = left - 2.0 * mid + right
        if not (mid >= left and mid >= right and curve < 0.0):
            return f
        shift = max(-0.5, min(0.5, 0.5 * (left - right) / curve))
        return f * (_CLOCK_BIN_RATIO ** shift)

    def _beat_clock_align_bar(self, is_beat: bool, beat_number: int):
        """Vote the four-beat bar into line with the analyser's downbeat count.

        Deliberately indirect: the engine cannot see the audio, so which beat is
        beat one has to come from the analyser. Votes decay, and the incumbent
        has to be clearly beaten, so a run of missed or doubled beats cannot
        shift the bar line under a running phrase.
        """
        if not is_beat or not self._clock_locked:
            return
        number = int(beat_number)
        if number == self._clock_last_beat_number:
            return
        self._clock_last_beat_number = number

        index = int(math.floor(self._clock_beats + 0.3))
        slot = (index - number) % 4
        votes = self._clock_bar_votes
        for i in range(4):
            votes[i] *= 0.97
        votes[slot] += 1.0

        best = max(range(4), key=lambda i: votes[i])
        if best == self._clock_bar_offset:
            return
        if votes[best] <= votes[self._clock_bar_offset] * 2.0 + 1.0:
            return
        # Moving the bar line moves every phrase boundary with it, so it may not
        # happen inside a phrase.
        if (self._clock_beats * 0.25) - self._clock_bar_moved_at < 8.0:
            return
        self._clock_bar_offset = best
        self._clock_bar_moved_at = self._clock_beats * 0.25

    def set_dmx_callback(self, callback: Callable[[int, List[int]], None]):
        """
        Set callback for DMX output.

        Args:
            callback: Function(universe, dmx_frame) to send DMX data
        """
        self._dmx_callback = callback

    def set_dmx_release_callback(self, callback: Optional[Callable[[int], None]]):
        """
        Set callback that retires a universe the rig no longer drives.

        Without one, a dropped universe gets a single zero frame through the DMX
        callback; with one, the output side blacks it out and stops sending it.
        """
        self._release_callback = callback

    def attach_output_stage(self, stage) -> None:
        """Hand the grand master and the blackout latch to the output stage.

        The engine applied both itself, at its own render step, which left
        every other writer outside them: a raw channel write lit a fixture
        through a latched blackout. The stage sits in the transmitter, after
        all of them. Whatever the operator had already set carries over.
        """
        self._output_stage = stage
        self._output_stage_patch_key = None
        self._fit_curves = {}  # D9b: no stage, no curve on the wire
        if stage is None:
            return
        stage.set_master(self._grand_master)
        if self._blackout_latched:
            stage.blackout()
        self._sync_output_stage()

    def _beat_output_stage(self) -> None:
        """Tell the stage's watchdog the loop has just finished a frame.

        Called from the loop and nowhere else. A frame emitted by hand, or by
        an API call such as a blackout, says nothing about whether the loop is
        still running.
        """
        beat = getattr(self._output_stage, "heartbeat", None)
        if beat is not None:
            beat()

    def set_output_held(self, held: bool) -> None:
        """Say whether this rig is being kept off the wire (the unpatched demo)."""
        self._output_held = bool(held)

    def _strobe_blocked_by(self, standing: bool = False) -> Optional[str]:
        """Why no strobe may run right now, in words, or None if one may.

        `standing`: read the strobe layer as the operator left it, not as it
        is on this frame. The accent governor holds `strobe_enabled` False
        between accents and True inside one, so on a governed engine the
        frame's answer flickers; the standing answer is what the status and
        the test pattern go by.
        """
        if not self.strobe_safety.enabled:
            return "strobe is switched off"
        layer_on = bool(self.config.strobe_enabled)
        if standing:
            governor = getattr(self, "accent_governor", None)
            if governor is not None and bool(getattr(self.config, "auto_mode", True)):
                layer_on = bool(getattr(governor, "_master_enable", layer_on))
        if not layer_on:
            return "the strobe layer is switched off"
        # Named rather than excluded: a profile this does not recognise is not
        # a licence to strobe.
        policy = str(getattr(self.config, "accessibility_mode", "no_strobe")).lower()
        if policy not in {"conservative", "performance"}:
            return f"the venue's safety profile is {policy}"
        if bool(getattr(self.config, "camera_mode", False)):
            return "camera mode is on"
        # D12: stage/camera venue style: no rapid shutter effects at all.
        style = getattr(self, "venue_style", None)
        if style is not None and style.stage:
            return "the venue style is stage"
        venue_mode = str(getattr(self.config, "venue_mode", "concert") or "concert").lower()
        if venue_mode in {"theatre", "broadcast", "corporate"}:
            return f"the venue mode is {venue_mode}"
        return None

    def strobe_armed(self) -> bool:
        """May anything strobe right now? The one predicate every strobe path asks.

        D8's switch (off by default) and everything a strobe needed before it:
        the strobe layer on, a venue profile that allows strobing, no camera
        mode, not a theatre, broadcast or corporate room.
        """
        return self._strobe_blocked_by() is None

    def strobe_ready(self) -> bool:
        """Is the rig set up so that a strobe may run when the show asks for one?

        `strobe_armed()` with the strobe layer read as the operator left it.
        On a governed engine `strobe_armed()` is only True inside an accent;
        this is True for as long as nothing standing is in the way. It is what
        the status calls ARMED. It never lets a strobe through by itself:
        every frame is still gated on `strobe_armed()`.
        """
        return self._strobe_blocked_by(standing=True) is None

    def strobe_max_hz(self) -> float:
        """The fastest any strobe may run (D8): the lowest of the configured
        cap, the hard maximum, half the output tick and the venue's flash cap."""
        return self.strobe_safety.effective_max_hz(self._strobe_cap_hz())

    def flash_policy(self) -> Tuple[bool, float]:
        """Whether strobing is allowed right now, and the flash-rate cap.

        The cap is the venue's, for the stage's flash limit. D8's rate cap is
        not passed here: it bounds a strobe's rate and never raises the limit.
        """
        return self.strobe_armed(), self._strobe_cap_hz()

    # --- D8: the one strobe path -------------------------------------------

    def _begin_strobe_frame(self) -> None:
        """Start a frame with no fixture strobing; a renderer asks again each frame."""
        self._strobe_frame_armed = self.strobe_armed()
        self._strobe_frame_dimmers = 0
        self._strobe_frame_dimmer_hz = 0.0
        self._strobe_frame_ids = set()

    def _strobe_rate(self, hz: float) -> float:
        """A requested strobe rate, clamped (D8). 0.0: no strobe."""
        return self.strobe_safety.clamp(hz, self._strobe_cap_hz())

    def _drive_strobe(self, fixture, hz: float) -> bool:
        """Ask for a strobe at `hz` on one fixture, for this frame.

        True: the fixture's own shutter or strobe channel runs it (at the
        clamped rate), and the caller holds its dimmer steady. False: the
        caller may flick the dimmer instead, under the stage's flash limit as
        before, if `strobe_armed()`; with strobes off, or a rate of zero, the
        caller must not flash it at all.
        """
        if not self._strobe_frame_armed:
            return False
        rate = self._strobe_rate(hz)
        if rate <= 0.0:
            return False
        if strobe_drive_channel(fixture, rate) is None:
            self._note_dimmer_strobe(rate)
            return False
        fixture.strobe_hz = rate
        self._strobe_frame_ids.add(fixture.id)
        return True

    def _note_dimmer_strobe(self, hz: float, fixtures: int = 1) -> None:
        """A strobe is being made on a dimmer this frame (for the status only)."""
        self._strobe_frame_dimmers += int(fixtures)
        self._strobe_frame_dimmer_hz = max(self._strobe_frame_dimmer_hz, float(hz))

    def _finish_strobe_frame(self) -> None:
        """The last word on every fixture's strobe before a frame is rendered.

        Whatever asked, a fixture strobes only if `_drive_strobe` was asked
        for it on this frame, strobes are armed, there is no blackout and the
        idle look is not showing; and never above the cap. A strobe that is
        not asked for again on the next frame is gone on the next frame, so
        nothing is left strobing by a renderer that stopped asking.
        """
        armed = self.strobe_armed()
        quiet = (not armed) or self.blackout_active or bool(getattr(self, "_idle_active", False))
        asked = self._strobe_frame_ids
        shutters = 0
        top = 0.0
        for fixture in self.fixtures.fixtures.values():
            if quiet or fixture.id not in asked:
                fixture.strobe_hz = 0.0
                # The older 0-1 strobe level has no rate to clamp: off with it.
                fixture.strobe = 0.0
                continue
            rate = getattr(fixture, "strobe_hz", 0.0) or 0.0
            if rate:
                rate = self._strobe_rate(rate)
                fixture.strobe_hz = rate
                if rate > 0.0 and strobe_drive_channel(fixture, rate) is not None:
                    shutters += 1
                    top = max(top, rate)
        dimmers = 0 if quiet else self._strobe_frame_dimmers
        if dimmers:
            top = max(top, self._strobe_frame_dimmer_hz)
        self.strobe_safety.note_frame(float(self.time), top, shutters, dimmers)
        # The next frame asks again.
        self._strobe_frame_ids = set()
        self._strobe_frame_dimmers = 0
        self._strobe_frame_dimmer_hz = 0.0

    def strobe_safety_status(self) -> Dict:
        """D8: the switch, the cap and each limit under it, and what is strobing."""
        status = self.strobe_safety.status(
            float(self.time), armed=self.strobe_ready(),
            venue_cap_hz=self._strobe_cap_hz(), blocked_by=self._strobe_blocked_by(standing=True),
        )
        status["flash_limit_hz"] = (
            float(self._output_stage.flash_limit_hz) if self._output_stage is not None
            else group_dimmer.stage_flash_hz(*self.flash_policy())
        )
        return status

    def set_strobe_safety(self, enabled: Optional[bool] = None, cap_hz: Optional[float] = None) -> Dict:
        """D8: switch strobes on or off and set the rate cap. Raises ValueError
        for a cap outside the allowed range; nothing is changed then."""
        if cap_hz is not None:
            self.strobe_safety.set_cap_hz(cap_hz)
        if enabled is not None:
            self.strobe_safety.set_enabled(bool(enabled))
            if not enabled:
                self._clear_strobes()
        self._record_safety_event("strobe_safety_set", {
            "enabled": bool(self.strobe_safety.enabled), "cap_hz": float(self.strobe_safety.cap_hz)})
        self._sync_output_stage()
        return self.strobe_safety_status()

    def _clear_strobes(self) -> None:
        """Stop every strobe source and take the strobe off every fixture."""
        self.strobe.stop()
        self.config.manual_strobe = None
        self.drop_sequence.phase = "idle"
        try:
            self.pro_effects.strobe.stop()
        except Exception:
            logger.exception("Could not stop the pro strobe")
        self._rebuild_drop_until = -999.0
        self._rebuild_snare_strobe_until = -999.0
        self._white_strobe_flash = False
        self._white_strobe_decay = 0.0
        self._strobe_frame_dimmers = 0
        self._strobe_frame_dimmer_hz = 0.0
        self._strobe_frame_ids = set()
        for fixture in self.fixtures.fixtures.values():
            fixture.strobe_hz = 0.0
            fixture.strobe = 0.0
        self.strobe_safety.clear_activity()

    def stop_all_fx(self) -> Dict:
        """D8 safety control: stop every dimmer effect and every strobe, and
        hand the rig back to the base look. Not a blackout.

        * every operator group dimmer effect (D1-D4) stops;
        * the automatic dimmer layer (D5) is switched off and released (left
          on, it would start again on the next bar);
        * every strobe source stops, every shutter goes to open, and strobes
          are switched off (D8's switch, remembered), so the next drop does
          not start one again;
        * a forced section (an operator drop or build) is handed back.

        The look itself, the layer and group levels (D7), the grand master
        and the blackout latch are left as they are. One frame is emitted at
        once, through the output stage like every other.
        """
        stopped = self.group_dimmers.stop(None)
        auto_was_on = bool(getattr(self.config, "auto_dimmer_effects", True))
        self.config.auto_dimmer_effects = False
        self.auto_dimmer.release()
        self._auto_mix = 0.0
        # D11: the smart hits are switched off too (a drain in progress glides back).
        hits_were_on = bool(self.smart_hits.settings.enabled)
        self.smart_hits.configure(enabled=False)
        self.clear_operator_section()
        was_enabled = bool(self.strobe_safety.enabled)
        self._clear_strobes()
        self.strobe_safety.set_enabled(False)
        self._record_safety_event("stop_all_fx", {
            "stopped_groups": [str(g) for g in stopped],
            "auto_dimmer_was_on": auto_was_on, "strobe_was_enabled": was_enabled})
        self._emit_dmx()
        return {
            "stopped_groups": [str(g) for g in stopped],
            "auto_dimmer_was_on": auto_was_on,
            "auto_dimmer_enabled": False,
            "smart_hits_were_on": hits_were_on,
            "smart_hits_enabled": False,
            "strobe_was_enabled": was_enabled,
            "blackout": bool(self.blackout_active),
            "strobe_safety": self.strobe_safety_status(),
        }

    def _sync_output_stage(self) -> None:
        """Keep the stage's flash policy and patch in step with the show.

        Runs every frame, whether or not the engine is the one writing, so the
        limit a manual or raw write meets is the one the venue has set now.
        """
        stage = self._output_stage
        if stage is None:
            return
        try:
            armed, venue_cap = self.flash_policy()
            stage.set_flash_policy(armed, venue_cap)
            # D8: the rate a fixture's own strobe may run at goes to the stage
            # on its own setter. It is not the flash limit and never raises it.
            set_strobe_limit = getattr(stage, "set_strobe_limit", None)
            if set_strobe_limit is not None:
                set_strobe_limit(self.strobe_max_hz() if armed else None)
            fixtures = self.fixtures.fixtures
            held = self._output_held
            key = (held, id(self.fixtures), tuple(
                (f.id, getattr(f, "universe", 0), f.dmx_address, len(f.channels),
                 str(getattr(f, "fixture_type", "")),
                 # The shutter guard is built from the profile's ranges.
                 id(getattr(f, "range_values", None)), len(getattr(f, "range_values", None) or ()),
                 # D9: a curve set on the profile re-patches the stage.
                 str(getattr(f, "dimmer_curve", "linear")))
                for f in fixtures.values()
            ))
            if key != self._output_stage_patch_key:
                # A rig that is rendered but kept off the wire says nothing
                # about what is plugged in. Its pan slot may be a dimmer on the
                # real rig, so the stage is told nothing and treats every slot
                # as light.
                # For the same reason it names no strobe fixtures.
                # D9b: the flash fits read the curves the stage is given,
                # fixture by fixture, so they judge the light that goes out.
                self._fit_curves = {} if held else self._stage_curve_map()
                if held:
                    stage.set_patch({})
                else:
                    guards = getattr(self.fixtures, "shutter_guard_patch", None)
                    curves = getattr(self.fixtures, "dimmer_curve_patch", None)
                    guard_patch = guards() if guards is not None else None
                    try:
                        stage.set_patch(self.fixtures.light_patch(), self.fixtures.strobe_patch(),
                                        shutter_guards=guard_patch,
                                        dimmer_curves=curves() if curves is not None else None)
                    except TypeError:
                        try:
                            # A stage that knows nothing of dimmer curves.
                            stage.set_patch(self.fixtures.light_patch(), self.fixtures.strobe_patch(),
                                            shutter_guards=guard_patch)
                        except TypeError:
                            # Nor of the shutter guard.
                            stage.set_patch(self.fixtures.light_patch(), self.fixtures.strobe_patch())
                self._output_stage_patch_key = key
        except Exception:
            # The stage keeps its last policy and patch; unpatched slots are
            # treated as light, so a failure here errs towards dark.
            logger.exception("Could not sync the output stage")

    def group_dimmer_beat(self) -> group_dimmer.BeatInput:
        """The beat as the group dimmer effects see it on this frame.

        The beat clock counts only while audio is actually arriving; without
        it the effects fall back to a tapped tempo, or hold their floor.
        """
        age = self.audio_age
        audio_ok = age is not None and age < self.AUDIO_STALE_S and not self._audio_lost
        period = self._clock_period if 0.02 < self._clock_period < 4.0 else 60.0 / 128.0
        allowed, cap = self.flash_policy()
        # D10: the heads' wave for a linked chase or wave. Live only when the
        # renderer moved the heads with it on this very frame and no head is
        # still waiting to move in black; the last one is passed either way,
        # so a linked effect can run on from it.
        if self._output_stage is not None and self._output_stage_patch_key is None and not self._output_held:
            # D9b: the stage is patched when this frame is emitted, after the
            # effects run. Read the curves now so the first fit already knows
            # them, rather than fit linear and wait a long step to correct.
            self._fit_curves = self._stage_curve_map()
        wave = self._movement_wave if self.move_in_black.settings.link_enabled else None
        live = (wave is not None and self._movement_wave_t is not None
                and self._movement_wave_t == float(self.time)
                and not self.move_in_black.moving_heads_held)
        return group_dimmer.BeatInput(
            audio_beats=float(self._clock_beats) if audio_ok else None,
            bar_offset=int(self._clock_bar_offset),
            bpm=60.0 / period,
            flash_hz=group_dimmer.stage_flash_hz(allowed, cap),
            rig_size=len(self.fixtures.fixtures),
            movement=wave,
            movement_live=live,
            curves=self._fit_curves,
        )

    def _stage_curve_map(self) -> Dict[str, str]:
        """D9b: each fixture the stage curves, to its curve. Linear and raw fixtures are left out."""
        out: Dict[str, str] = {}
        for fid, fixture in self.fixtures.fixtures.items():
            try:
                patch = fixture_dimmer_curve(fixture)
            except Exception:
                patch = None
            if patch:
                out[fid] = str(patch["curve"])
        return out

    # --- D10: move in black and the movement link ---------------------------

    def _mib_may_hold(self) -> bool:
        """May a look change be held for a dark moment? Not while the ambient
        hold or the idle look have the rig: both move the heads themselves."""
        return (self.move_in_black.settings.mib_enabled and not self._idle_active
                and self._ambient_mix <= 0.0)

    def _mib_colour(self, fixture: Fixture, index: int, role: str, white_accent: float) -> None:
        """A waiting head shows its old colour (the new one is kept for the dark
        frame); a head that waited too long crosses to the new one over a beat."""
        mib = self.move_in_black
        fid = str(fixture.id)
        held = mib.held.get(fid)
        new_rgb = (fixture.red, fixture.green, fixture.blue)
        if held is not None and held.colour is not None:
            r, g, b = held.colour
            held_section = held.section or self._rebuild_section_used or "verse"
            # D12b: a colour held from a scheme keeps the bed and bars that went with it.
            partner = self._scheme_partner_of((r, g, b))
            if role in (live_roles.WASH, live_roles.BED):
                r, g, b = partner[0] if partner else live_roles.secondary_colour(r, g, b, held_section)
            elif role == live_roles.BAR and partner:
                r, g, b = partner[1]
            fixture.red = max(0.0, min(1.0, r * (1.0 - white_accent) + white_accent))
            fixture.green = max(0.0, min(1.0, g * (1.0 - white_accent) + white_accent))
            fixture.blue = max(0.0, min(1.0, b * (1.0 - white_accent) + white_accent))
            if partner is None:
                self._apply_palette_narrative_to_fixture(fixture, index, held_section)
            mib.frame_colour[fid] = new_rgb
            mib.shown_colour[fid] = (fixture.red, fixture.green, fixture.blue)
            return
        if fid in mib.fades:
            crossing = mib.fade_weight(fid, float(self._clock_beats), float(self.time))
            if crossing is not None:
                (r, g, b), w = crossing
                fixture.red = r + (new_rgb[0] - r) * w
                fixture.green = g + (new_rgb[1] - g) * w
                fixture.blue = b + (new_rgb[2] - b) * w

    def _apply_move_in_black(self) -> None:
        """D10: after the mix, decide every head waiting for a dark moment.

        Dark on this frame (the engine's level 0.0, which the output stage
        always sends as DMX 0, or a master of 0): it starts toward its new
        position on this frame, at the rate a head can turn, and takes its new
        colour. Waited `max_wait_beats`: from the next frame it glides there
        lit and its colour crosses over a beat. Intensity is never touched.
        """
        mib = self.move_in_black
        if not mib.held:
            mib.frame.clear()
            mib.frame_colour.clear()
            return
        fixtures = self.fixtures.fixtures
        levels = {fid: (float(fixtures[fid].dimmer) if fid in fixtures else None) for fid in mib.held}
        dark, timed_out = mib.resolve(levels, float(self.output_master), float(self._clock_beats),
                                      float(self.time))
        moved: Dict[str, Fixture] = {}
        for fid in dark:
            fixture = fixtures.get(fid)
            if fixture is None:
                continue
            move = mib.frame.get(fid)
            if move is not None:
                last, target, dt = move
                pan = live_moves.slew(last[0], target[0], live_moves.MAX_PAN_DEG_PER_S, dt)
                tilt = live_moves.slew(last[1], target[1], live_moves.MAX_TILT_DEG_PER_S, dt)
                self._rebuild_head_pos[fid] = (pan, tilt)
                fixture.pan = max(-270.0, min(270.0, float(pan)))
                fixture.tilt = max(-135.0, min(135.0, float(tilt)))
            colour = mib.frame_colour.get(fid)
            if colour is not None:
                fixture.red, fixture.green, fixture.blue = colour
            mib.shown_colour.pop(fid, None)
            moved[fid] = fixture
        for fid in timed_out:
            mib.shown_colour.pop(fid, None)
        mib.frame.clear()
        mib.frame_colour.clear()
        if moved:
            for row in self._fixture_state_snapshot or ():
                fixture = moved.get(row.get('id'))
                if fixture is not None:
                    row.update(pan=fixture.pan, tilt=fixture.tilt, r=fixture.red, g=fixture.green, b=fixture.blue)

    def move_link_status(self) -> Dict:
        """D10, read only: move in black (on, the wait, how many heads wait in
        black) and the movement a linked dimmer effect would follow."""
        wave = self._movement_wave
        beat = self.group_dimmer_beat()
        linked = [
            {"group": e["group"], "effect": e["effect"], "state": e.get("link_state"),
             "look": e.get("link_look"), "order": e.get("link_order", []),
             "phase": e.get("link_phase"), "lap_beats": e.get("link_lap_beats")}
            for e in self.group_dimmers.status()["effects"] if e.get("linked")
        ]
        return {
            "mib": self.move_in_black.status(),
            "link_enabled": self.move_in_black.settings.link_enabled,
            "movement": {
                "running": bool(beat.movement_live),
                "look": wave.look if wave is not None else None,
                "motion": wave.motion if wave is not None else None,
                "cycle_beats": round(wave.cycle_beats, 4) if wave is not None else None,
                "heads": len(wave.tops) if wave is not None else 0,
                "phases": wave.distinct_phases([fid for fid, _ in wave.tops]) if wave is not None else 0,
            },
            "linked": linked,
            "auto_linked": bool(getattr(self.auto_dimmer.director.current, "linked", False)),
        }

    def set_move_link(self, mib_enabled: Optional[bool] = None, max_wait_beats: Optional[float] = None,
                      link_enabled: Optional[bool] = None) -> Dict:
        """D10: set any of move in black, its wait (beats) and the movement link. Raises ValueError."""
        self.move_in_black.configure(mib_enabled=mib_enabled, max_wait_beats=max_wait_beats,
                                     link_enabled=link_enabled)
        return self.move_link_status()

    # D5 lets go of the rig after this long below the silence threshold: the gap
    # between two songs is not a breakdown to breathe through.
    AUTO_DIMMER_SILENCE_S = 2.0
    # The drop's opening belongs to the look: the speculative dip before it and
    # its sustained lift for this long after the detector names it. Measured
    # from the naming, which a render with the predictor silenced shares, so
    # the handback lands at the same moment either way.
    AUTO_DIMMER_DROP_YIELD_S = 4.0
    AUTO_DIMMER_HANDOVER_S = 0.15

    def _auto_dimmer_yields(self) -> bool:
        """Is the look's drop lift on the rig this frame?

        Not the speculative dip before it: that scales the auto levels the way
        it scales the look's, so a drop that never comes only ever takes light
        away, never adds the look's in place of a chase's black.
        """
        now = float(self.time)
        return (
            now < float(self._drop_hit_until)
            or now < float(self._rebuild_drop_until)
            or 0.0 <= now - float(self._auto_drop_named_at) < self.AUTO_DIMMER_DROP_YIELD_S
        )

    def show_energy(self) -> float:
        """The 0..1 energy the tiers read (backlog #61).

        The analyser's level against the track itself when it publishes one,
        so the input gain moves no tier; otherwise the raw energy, as before.
        """
        value = self._tier_energy
        if value is None:
            value = self.audio_features.energy
        try:
            value = float(value)
        except (TypeError, ValueError):
            return 0.0
        return max(0.0, min(1.0, value)) if math.isfinite(value) else 0.0

    def _showstate_following(self) -> bool:
        return getattr(self.palette_settings, "role", showstate.ROLE_LEAD) == showstate.ROLE_FOLLOW

    # --- #73: colour and energy source modes (colour_source.py) ----------------------

    def _colour_source(self) -> str:
        return getattr(self.palette_settings, "colour_source", colour_source.LEAD)

    def source_keys(self, now: float) -> Optional[Tuple[Tuple[float, float, float], ...]]:
        """#73: the colours the colour source leads with now (0-1 RGB), or None (lead,
        or a follow source that is stale or has no colour)."""
        mode = self._colour_source()
        if mode == colour_source.FOLLOW_VJ:
            return self.showstate_link.follow_keys(now)
        if mode == colour_source.FOLLOW_EXTERNAL:
            return self.external_source.follow_keys(now)
        if mode == colour_source.MANUAL:
            return colour_source.manual_keys(self.palette_settings.manual_colours)
        return None

    def source_level(self, now: float) -> Optional[float]:
        """#73: the colour source's own energy 0-1, fresh, or None (lead and manual have none)."""
        mode = self._colour_source()
        if mode == colour_source.FOLLOW_VJ:
            return self.showstate_link.follow_level(now)
        if mode == colour_source.FOLLOW_EXTERNAL:
            return self.external_source.follow_level(now)
        return None

    def _source_following(self, now: float) -> bool:
        """A follow colour source with a fresh reading."""
        mode = self._colour_source()
        if mode == colour_source.FOLLOW_VJ:
            return self.showstate_link.fresh(now) is not None
        if mode == colour_source.FOLLOW_EXTERNAL:
            return self.external_source.fresh(now) is not None
        return False

    def tier_input_energy(self) -> float:
        """#72/#73: the energy the tiers read. `show_energy()`, except with the energy
        source follow_source, a fresh source energy and music playing: moved part of
        the way toward the source's (`showstate.bias_energy`). Levels, drops and hits
        never read it."""
        energy = self.show_energy()
        if getattr(self.palette_settings, "energy_source", colour_source.ENERGY_LOCAL) != colour_source.ENERGY_FOLLOW:
            return energy
        followed = self.source_level(float(self.time))
        if followed is None or self._show_quiet():
            return energy
        return showstate.bias_energy(energy, followed)

    # Backlog #61: the raw level (rms x 2) the loud part of a track reads at on
    # the reference renders the drop and hit constants were tuned on
    # (tests/musical, peak 0.35: drops about 0.2 to 0.25). `gain_free_level`
    # puts the level-ratio consumers on that scale at any input gain, so their
    # tuned behaviour at 0 dB is what every gain gets. (0.7, a released club
    # master's raw drop, made the drop anticipation's absolute-rate build
    # reference forget three times too slowly against it, and its drops stopped
    # confirming on the reference renders.)
    GAIN_FREE_LEVEL_AT_REFERENCE = 0.25

    def gain_free_level(self, clip: bool = True) -> float:
        """The raw-scale energy as the track's reference would give it at full scale.

        For the consumers that compare levels with each other (D11's onsets and
        drop confirmation, the drop anticipation, the accent governor): their
        constants were tuned on a full-level feed, and this reproduces that feed
        whatever the booth sends. Without a gain-free source it is the raw energy.
        """
        relative = self._energy_relative
        if relative is None:
            value = float(self.audio_features.energy or 0.0)
        else:
            value = self.GAIN_FREE_LEVEL_AT_REFERENCE * float(relative)
        if not math.isfinite(value):
            return 0.0
        value = max(0.0, value)
        return min(1.0, value) if clip else value

    def level_energy(self) -> float:
        """The 0..1 energy the rig's levels scale on (backlog #63).

        The analyser's raw level corrected to the send the look was tuned on
        (`GainFreeEnergy.level_energy`), so the input gain does not move the
        rig's brightness once the send is learned; exactly the raw level until
        then, and for a source with no reference (a hand-driven engine, the demo).
        Exactly 0 under the analyser's noise floor.
        """
        value = self._level_energy
        if value is None:
            value = self.audio_features.energy
        try:
            value = float(value)
        except (TypeError, ValueError):
            return 0.0
        return max(0.0, min(1.0, value)) if math.isfinite(value) else 0.0

    def _hit_trend_level(self) -> Optional[float]:
        """D11's build watch compares bars on this (backlog #70); None: its own `energy`.

        The raw level, unclipped, with the fader moves the analyser recognised
        taken out: linear in the signal, so a bar's level over the last one's is
        the same ratio at any input gain, and nothing in it moves by itself. The
        level against the track (`gain_free_level`) is gain free too, but its
        reference moves on its own; on a flat record it climbs 8 dB as the cold
        start headroom fades, which the build watch read as a build. Only with a
        gain-free source, so a hand-driven engine keeps its own level.
        """
        if self._energy_relative is None or self._detector_raw is None:
            return None
        value = float(self._detector_raw) * 10.0 ** (-float(self._gain_offset_db) / 20.0)
        return value if math.isfinite(value) and value > 0.0 else 0.0

    def _detector_raw_level(self) -> float:
        """The raw level the section detector reads: unclipped when the analyser gives it (#64)."""
        if self._detector_raw is not None:
            return float(self._detector_raw)
        return float(self.audio_features.energy or 0.0)

    def _detector_energy(self, raw: Optional[float] = None, factor: float = 1.0) -> float:
        """The section detector's input: the raw level (times `factor` on a replay).

        Backlog #64: unclipped when the analyser publishes the unclipped level.
        The detector measures every feature against its own running centre and
        spread, so its decisions follow the input gain only where the input
        clips. Without that source the 0..1 clip stays, as before.
        """
        raw = self._detector_raw_level() if raw is None else float(raw)
        if not math.isfinite(raw):
            return 0.0
        value = max(0.0, raw * factor)
        return value if self._detector_raw is not None else min(1.0, value)

    # How long the detector tape keeps: more than the analyser needs to decide
    # a fader move (GainFreeEnergy.FADER_POST_S) plus a frame or two.
    DETECTOR_TAPE_S = 1.6

    def _detector_tape_step(self, delta_time: float, kwargs: Dict) -> None:
        """Backlog #61: keep the detector's recent frames, and replay them after a fader move.

        The detector measures every feature against its own running centre, so
        a steady gain does not move it, but a step in the gain does: the
        analyser recognises a fader move FADER_POST_S after it happened, and by
        then the detector has taken that second's jump into its running
        averages (enough to read a build that is not there). So each frame's
        detector state and inputs are kept for a moment. When a new fader move
        arrives, the detector is put back to just before it, its level history
        is rescaled to the new gain, and the frames since are run again: the
        move is as if the music had always been at that gain. No offset is
        kept, so a cut to another record mistaken for a fader move costs the
        detector nothing but the old record's level. Only for a gain-free
        source; a hand-driven engine keeps no tape.
        """
        if self._tier_energy is None:
            self._detector_tape.clear()
            self._detector_offset = self._gain_offset_db
            return
        now = float(self.time)
        offset = self._gain_offset_db
        tape = self._detector_tape
        if offset != self._detector_offset:
            step_db = offset - self._detector_offset
            self._detector_offset = offset
            factor = 10.0 ** (step_db / 20.0)
            split = now - GainFreeEnergy.FADER_POST_S
            records = [r for r in tape if r[0] >= split - 0.05]
            if records:
                frames = []
                for t, _snapshot, dt, raw, kw in records:
                    # Frames before the move are taken at the new gain too.
                    frames.append(dict(kw, delta_time=dt,
                                       energy=self._detector_energy(raw, 1.0 if t >= split else factor)))
                try:
                    self.section_manager.replay_detector(copy.copy(records[0][1]), frames,
                                                         level_factor=factor)
                except Exception:
                    pass
            tape.clear()
        tape.append((now, self.section_manager.detector_snapshot(), delta_time,
                     self._detector_raw_level(), dict(kwargs)))
        while tape and now - tape[0][0] > self.DETECTOR_TAPE_S:
            tape.popleft()

    def _show_quiet(self, raw: Optional[float] = None) -> bool:
        """No music: under the analyser's noise floor, or (no gain-free source) under the raw silence line."""
        try:
            line = float(self.config.silence_threshold)
            if self._tier_energy is not None:
                return self._tier_energy < line
            return float(self.audio_features.energy if raw is None else raw) < line
        except (TypeError, ValueError):
            return False

    def _auto_dimmer_playing(self) -> bool:
        """Is this a frame the automatic dimmer layer (D5) may run on?

        Only during playback in auto mode: audio arriving and not silent, the
        clock locked (to engage; a brief loss of lock once running is ridden
        through), and neither the ambient hold nor the idle look on the rig.
        Without that the look keeps the fixtures, so a lost feed or a silent
        room is never held dark by an effect waiting for a beat.
        """
        # Counted here, not read from the idle look's count, which stops when
        # the idle look is switched off.
        quiet = self._show_quiet()
        if not quiet:
            self._auto_quiet_since = None
        elif self._auto_quiet_since is None:
            self._auto_quiet_since = float(self.time)
        if not bool(getattr(self.config, "auto_dimmer_effects", True)) or not self.config.auto_mode:
            return False
        age = self.audio_age
        if age is None or age >= self.AUDIO_STALE_S or self._audio_lost:
            return False
        if self._idle_active or self._ambient_mix > 0.0:
            return False
        if self._auto_quiet_since is not None and self.time - self._auto_quiet_since >= self.AUTO_DIMMER_SILENCE_S:
            return False
        return bool(self._clock_locked) or self.auto_dimmer.engaged

    def _auto_dimmer_selection(self, manual: Iterable) -> List:
        """The fixtures the automatic layer runs on, less those a manual effect has.

        The beams (live_roles.BEAM: the moving heads that carry the chase).
        The other roles stay with the look: the washes and pars are the room's
        steady bed, the bars run their own pattern, and the strobes carry the
        accents. A rig with no beams gives the layer every fixture but strobes.
        """
        taken = set(manual)
        ids = group_selection(self.fixtures, "all") or list(self.fixtures.fixtures)
        fixtures = self.fixtures.fixtures
        roles = getattr(self, "_rebuild_roles", None) or {}
        usable = [fid for fid in ids
                  if fid in fixtures and fid not in taken and not is_strobe_fixture(fixtures[fid])]
        beams = [fid for fid in usable if roles.get(str(fid)) == live_roles.BEAM]
        self.auto_dimmer.group_label = "beams" if beams else "all"
        return beams or usable

    def _apply_group_dimmers(self, auto_allowed: bool = False) -> None:
        """Hand each running group dimmer effect its fixtures' intensity.

        The last step before the frame is emitted, after the ambient hold and
        the idle look (both lift dimmers), so the effect's black is exactly 0.
        The audience cap still applies; the grand master, blackout and flash
        limit are the output stage's, downstream of this.

        `auto_allowed`: the look engine's section is live on this path, so the
        automatic layer (D5) may run under the operator's effects. With the
        operator layer on LTP (the default) a fixture in an operator-started
        group is the operator's, never the layer's; on HTP the layer keeps it
        and the operator's effect only adds light over it.

        D7: this is the one place the layers meet (dimmer_mix). Each effect
        level is scaled by its group level and its layer's playback level, the
        layers combine HTP or LTP in their fixed order over the look, then the
        audience cap. The grand master stays in the output stage, applied once.
        """
        fx = self.group_dimmers
        auto = self.auto_dimmer
        mixer = self.dimmer_mix
        now = float(self.time)
        mixer.advance(now)
        beat = None
        operator: Dict = {}
        if fx.active:
            beat = self.group_dimmer_beat()
            operator = mixer.operator_levels(fx.render_groups(beat, now))
        auto_levels: Dict = {}
        mix = 0.0
        dt = 0.0 if self._auto_mix_t is None else max(0.0, min(0.25, now - self._auto_mix_t))
        self._auto_mix_t = now
        if auto_allowed and self._auto_dimmer_playing():
            beat = beat or self.group_dimmer_beat()
            manual = set(fx.owned_fixtures()) if mixer.mode(dimmer_mix.LAYER_OPERATOR) == dimmer_mix.LTP else set()
            # Backlog #61: the look is picked on the energy against the track (gain
            # free). #63: its levels scale on the send-corrected level, like the
            # rest of the look. #72: its tier leans toward the VJ app's in follow,
            # the same as the look layer's, so the two change tier together.
            energy = self.tier_input_energy()
            level_energy = self.level_energy()
            if self._auto_quiet_since is not None:
                energy = level_energy = 0.0  # silence is dark at once
            # D12: the reserve tools the restraint budget has not opened yet.
            auto.director.fast_chase_allowed = self.restraint.allows(busking.FAST_CHASE)
            auto.director.wide_chase_allowed = self.restraint.allows(busking.FULL_RIG)
            # The director keeps deciding while the look has the drop, so the
            # handback is already on the bar grid.
            auto_levels = auto.render(
                self._rebuild_section, energy, beat, now,
                self._auto_dimmer_selection(manual), self.fixtures.fixtures,
                level_energy=level_energy,
            )
            yields = self._auto_dimmer_yields()
            auto.yielding = yields
            target = 0.0 if yields or not auto_levels else 1.0
            step = dt / self.AUTO_DIMMER_HANDOVER_S
            self._auto_mix = (min(target, self._auto_mix + step) if target > self._auto_mix
                              else max(target, self._auto_mix - step))
            mix = self._auto_mix
            if auto_levels and mix > 0.0:
                fixtures = self.fixtures.fixtures
                dip = 1.0 - max(0.0, min(1.0, float(self._drop_dip)))
                auto_levels = {fid: level * dip for fid, level in auto_levels.items()
                               if fid in fixtures and fid not in manual}
            else:
                auto_levels = {}
        else:
            self._auto_mix = 0.0
            if auto.engaged:
                auto.release()
        # D11: the smart hits, over the automatic layer and under the operator's.
        hits = self.smart_hits
        hit_frame = None
        try:
            if auto_allowed and self._smart_hits_playing():
                beat = beat or self.group_dimmer_beat()
                manual = set(fx.owned_fixtures()) if mixer.mode(dimmer_mix.LAYER_OPERATOR) == dimmer_mix.LTP else set()
                hit_frame = hits.render(self._smart_hits_input(beat, manual))
            else:
                if hits.engaged:
                    hits.release()
                hit_frame = hits.release_frame(now)
        except Exception:
            # A hit that cannot be worked out is no hit; a drain lets go.
            logger.exception("Smart hits failed on this frame")
            hits.release()
            try:
                # A blackout that was up glides back; it does not snap up in one frame.
                hit_frame = hits.release_frame(now)
            except Exception:
                hit_frame = None
        hit_levels = hit_frame.levels if hit_frame else {}
        hit_ceilings = hit_frame.ceilings if hit_frame else {}
        if operator or auto_levels or hit_levels or hit_ceilings:
            fixtures = self.fixtures.fixtures
            # The look's level under every fixture a layer touches.
            base = {fid: float(fixtures[fid].dimmer)
                    for fid in (*auto_levels, *hit_levels, *hit_ceilings, *operator) if fid in fixtures}
            levels = mixer.mix(base, auto=auto_levels, auto_mix=mix, operator=operator,
                               hits=hit_levels, hit_ceilings=hit_ceilings)
            cap = max(0.0, min(1.0, float(self.config.audience_intensity_cap)))
            for fid, level in levels.items():
                fixture = fixtures.get(fid)
                if fixture is not None:
                    fixture.dimmer = min(cap, max(0.0, level))
            for row in self._fixture_state_snapshot or ():
                fixture = fixtures.get(row.get('id'))
                if fixture is not None and row.get('id') in levels:
                    row['dimmer'] = fixture.dimmer
        if auto_allowed:
            # D12: stage/camera mode fades and floors the frame before anything
            # downstream (the flash ledger, move in black, the stage) sees it.
            self._apply_venue_style(now)
            self._observe_hit_ledger(now)

    # --- D12: busking parity ---------------------------------------------------------

    def _stage_key_fixtures(self) -> Set[str]:
        """The key light in stage mode: fixtures assigned to a performer zone,
        otherwise the room-facing bed (static washes and pars), otherwise the
        moving washes. Never a strobe."""
        fixtures = self.fixtures.fixtures
        key: Set[str] = set()
        try:
            for zone in list(getattr(self.key_lighting, "_configs", {}) or {}):
                key.update(str(fid) for fid in self.key_lighting.get_zone_fixtures(zone) or ())
        except Exception:
            key = set()
        key = {fid for fid in key if fid in fixtures}
        if not key:
            roles = getattr(self, "_rebuild_roles", None) or {}
            key = {fid for fid in fixtures if roles.get(str(fid)) == live_roles.BED}
            if not key:
                key = {fid for fid in fixtures if roles.get(str(fid)) == live_roles.WASH}
        return {fid for fid in key if not is_strobe_fixture(fixtures[fid])}

    def _apply_venue_style(self, now: float) -> None:
        """Stage/camera mode on the final frame: every dimmer fades (a full move
        takes busking.STAGE_FADE_S at least) and the key light never falls below
        busking.STAGE_KEY_FLOOR. Club mode touches nothing."""
        dt = 0.0 if self._stage_t is None else max(0.0, min(0.25, now - self._stage_t))
        self._stage_t = now
        self.config.venue_style = self.venue_style.style
        if not self.venue_style.stage:
            self._stage_prev = {}
            return
        try:
            fixtures = self.fixtures.fixtures
            levels = {fid: float(f.dimmer) for fid, f in fixtures.items() if not is_strobe_fixture(f)}
            out = busking.stage_frame(levels, self._stage_prev, self._stage_key_fixtures(), dt)
            cap = max(0.0, min(1.0, float(self.config.audience_intensity_cap)))
            for fid, level in out.items():
                fixtures[fid].dimmer = min(cap, level)
            self._stage_prev = {fid: float(fixtures[fid].dimmer) for fid in out}
            for row in self._fixture_state_snapshot or ():
                fixture = fixtures.get(row.get('id'))
                if fixture is not None and row.get('id') in out:
                    row['dimmer'] = fixture.dimmer
        except Exception:
            logger.exception("Could not apply the stage style on this frame")

    # --- D12b: palette libraries -------------------------------------------------------

    def _scheme_colours(self, change_kind: Optional[str], section: str, tier: int,
                        recall: Optional[busking.LookIdentity]) -> Tuple[float, float, float]:
        """The beams' colour from the scheme library, setting the bed and bars beside it.

        A section change lands the section's scheme: the one it opened with if
        it has been heard in this song, else one made for it and its tier that
        no other section of the song is using. A colour change point turns the
        scheme on stage. Anything else that recolours (the first frame, a new
        song) takes the section's scheme too."""
        scheme = palettes.SCHEMES_BY_NAME.get(self._scheme or "")
        if change_kind == busking.COLOUR and scheme is not None and self._scheme_roles is not None:
            self._scheme_turn += 1
        elif recall is not None and recall.scheme in palettes.SCHEMES_BY_NAME:
            scheme = palettes.SCHEMES_BY_NAME[recall.scheme]
            self._scheme_turn = int(recall.scheme_turn)
        else:
            in_use = {ident.scheme for ident in self.busk_governor.identities.values() if ident.scheme}
            if self._scheme:
                in_use.add(self._scheme)
            scheme = palettes.choose_scheme(section, tier, avoid=in_use)
            self._scheme_turn = 0
        self._scheme = scheme.name
        roles = scheme.roles(self._scheme_turn)
        self._scheme_roles = roles
        self._scheme_partner[roles[0]] = (roles[1], roles[2])
        if len(self._scheme_partner) > 32:
            self._scheme_partner.pop(next(iter(self._scheme_partner)))
        return roles[0]

    def _choose_beam_palette(self, change_kind: Optional[str], section: str, tier: int,
                             recall: Optional[busking.LookIdentity], all_fixtures: List[Fixture]) -> None:
        """D12b: the gobo/beam palette, chosen only on a change point the governor gave.

        A section change lands the section's palette (recalled, or one made for
        the section and tier that no other section of the song uses); a beam
        change point moves to the next palette that fits. The wheels themselves
        follow through `GoboGate`: only in the dark or on a phrase start.
        Switched off, the wheels are sent home under the same rule."""
        gate = self.gobo_gate
        if not (self.palette_settings.gobo_auto and self._gobo_order):
            self._beam_palette = None
            if gate.target and not gate.at_home:
                gate.aim({fid: palettes.OPEN_WHEEL for fid in gate.target})
            return
        current = self._beam_palette
        palette = None
        if change_kind == busking.SECTION:
            if recall is not None and recall.beam in palettes.BEAMS_BY_NAME:
                palette = palettes.BEAMS_BY_NAME[recall.beam]
            else:
                in_use = {i.beam for i in self.busk_governor.identities.values() if i.beam}
                if current:
                    in_use.add(current)
                palette = palettes.choose_beam(section, tier, avoid=in_use)
        elif change_kind == busking.BEAM or (change_kind is not None and current is None):
            palette = (palettes.next_beam(current, section, tier) if current
                       else palettes.choose_beam(section, tier))
        if palette is None:
            return
        self._beam_palette = palette.name
        by_id = {str(f.id): f for f in all_fixtures}
        # D12c: a fixture with a gobo wheel table gets its own slot by meaning.
        gate.aim({fid: palettes.wheel_for(palette, place, palettes.has_prism(by_id[fid]),
                                          getattr(by_id[fid], "gobo_table", None))
                  for place, fid in enumerate(self._gobo_order) if fid in by_id})

    def _choose_position_palette(self, change_kind: Optional[str], section: str, tier: int,
                                 recall: Optional[busking.LookIdentity]) -> None:
        """D12b: the position palette (a focus point), only on a change point that
        is a section change or a position change. The heads aim at it with the
        library look's motion and phase laid over it (`palettes.palette_look_name`)."""
        current = self._position_palette
        palette = None
        if change_kind == busking.SECTION:
            if recall is not None and recall.position in palettes.POSITIONS_BY_NAME:
                palette = palettes.POSITIONS_BY_NAME[recall.position]
            else:
                in_use = {i.position for i in self.busk_governor.identities.values() if i.position}
                if current:
                    in_use.add(current)
                palette = palettes.choose_position(section, tier, avoid=in_use)
        elif change_kind == busking.POSITION:
            palette = (palettes.next_position(current, section, tier) if current
                       else palettes.choose_position(section, tier))
        if palette is not None:
            self._position_palette = palette.name
            base = self._library_movement or self._rebuild_look_movement or live_looks.DEFAULT_LOOK
            self._rebuild_look_movement = palettes.palette_look_name(palette.name, base)

    def _apply_gobo_palettes(self) -> None:
        """D12b, last on the frame (after the mix, the stage style and move in
        black): each texture fixture's wheel takes its palette's gobo and prism
        only if the fixture is dark on this frame or this is a phrase start.
        Wheels and prisms are not light: the flash limit and D8 never see them."""
        gate = self.gobo_gate
        if not gate.target:
            return
        fixtures = self.fixtures.fixtures
        master = float(self.output_master)
        levels = {fid: (float(fixtures[fid].dimmer) if master > 0.0 else 0.0)
                  for fid in gate.target if fid in fixtures}
        gate.step(levels, self._palette_phrase_start)
        for fid, (gobo, prism) in gate.shown.items():
            fixture = fixtures.get(fid)
            if fixture is None:
                continue
            fixture.gobo = gobo
            fixture.gobo_index = gobo
            fixture.prism = prism
        if not self.palette_settings.gobo_auto and gate.at_home:
            gate.reset()      # home again: the engine stops commanding the wheels

    # --- #71: the palette cap ---------------------------------------------------------

    def _palette_cap_request(self, change_kind: Optional[str], section: str, tier: int, held: RGB) -> None:
        """A recolour asks the cap for its palette: a section change (or a drop)
        for the section's keys - the scheme in library mode, else the designed
        beams colour and its bed - and a colour change point for a turn. Either
        lands on the next downbeat (`palette_cap.PaletteCap.step`)."""
        n = self.palette_settings.cap_colours
        if n is None:
            return
        self._palette_cap_sync(n)
        cap = self.palette_cap
        resume = self._palette_cap_resume
        if change_kind == busking.COLOUR and resume is not None:
            # The idle look has the rig: the palette to come back to takes the turn.
            pal, turn, at = resume
            self._palette_cap_resume = (pal, turn + 1, at)
            return
        if change_kind == busking.COLOUR and cap.palette is not None:
            cap.request_turn(section, float(self.time))
            return
        if self._scheme_roles is not None and self._scheme in palettes.SCHEMES_BY_NAME:
            scheme = palettes.SCHEMES_BY_NAME[self._scheme]
            keys = scheme.colours
            name, label, turn = scheme.name, scheme.label, self._scheme_turn
        else:
            beams = (held.r, held.g, held.b)
            keys = (beams, live_roles.secondary_colour(held.r, held.g, held.b, section))
            name, label, turn = f"designed_{section}", f"designed {section}", 0
        if resume is not None:
            # The idle look has the rig (fading in or out): this is the palette
            # the music comes back to, not the one from before the silence.
            pal = palette_cap.CapPalette(name, label, palette_cap.distinct_keys(keys, n))
            self._palette_cap_resume = (pal, turn, section)
            return
        cap.request_palette(section, tier, keys, drop=section == "drop", now=float(self.time),
                            turn=turn, name=name, label=label)

    def _apply_palette_cap(self) -> None:
        """#71, the one choke point: every fixture's colour onto the active palette,
        on the fixtures the DMX frame is rendered from and on the previs rows, so
        the console and the previs agree. Hues only: no dimmer is touched."""
        # #73: follow_external's adapters run only while it is the colour source
        # (its energy can be followed with the cap off, so this comes first).
        try:
            self.external_source.ensure(self._colour_source() == colour_source.FOLLOW_EXTERNAL)
        except Exception:
            logger.exception("Could not start or stop the external colour source")
        n = self.palette_settings.cap_colours
        cap = self.palette_cap
        if n is None:
            self._manual_seen = None
            if cap.palette is not None or cap.pending is not None:
                cap.reset()
                self._palette_cap_section = None
            self._palette_cap_resume = None
            return
        try:
            fixtures = list(self.fixtures.fixtures.values())
            if not fixtures:
                return
            self._palette_cap_sync(n)
            now = float(self.time)
            if not (self.config.auto_mode and self._rebuild_busker_enabled):
                self._palette_slots.clear()      # the legacy renderer gives no slots
                self._palette_cap_observe_legacy(fixtures, n, now)
            self._palette_cap_idle_step(now)
            if cap.palette is None and cap.pending is None:
                # Nothing asked yet (switched on mid-song): the section's palette, now.
                section = (self._rebuild_section or "verse").lower()
                cap.request_palette(section, int(getattr(self.busk_energy, "tier", 1) or 1),
                                    palette_cap.frame_keys(fixtures, n), drop=False, now=now)
            # #72/#73: the colour source's fresh colours, for a change landing on this frame.
            self._palette_cap_source(now)
            bars = self._beat_clock_bars() if self._clock_locked else None
            beat_number = int(getattr(self.audio_state, "beat_number", 0) or 0) or None
            cap.step(now, bars, float(self._clock_period or 0.5), beat_number)
            changed = cap.apply(fixtures, self._palette_slots, now)
            if changed:
                for row in self._fixture_state_snapshot or ():
                    rgb = changed.get(str(row.get('id')))
                    if rgb is not None:
                        row.update(r=rgb[0], g=rgb[1], b=rgb[2])
        except Exception:
            logger.exception("Could not apply the palette cap on this frame")

    _SOURCE_NAMES = {
        colour_source.FOLLOW_VJ: ("follow", "followed colours"),
        colour_source.FOLLOW_EXTERNAL: ("external", "external VJ colours"),
        colour_source.MANUAL: ("manual", "manual palette"),
    }

    def _palette_cap_source(self, now: float) -> None:
        """#73: hand the cap the colour source's colours (read only when a change
        lands), and ask for a new manual palette on the next downbeat when the
        operator picks one (or switches to manual)."""
        cap = self.palette_cap
        mode = self._colour_source()
        cap.follow_keys = self.source_keys(now)
        cap.follow_name, cap.follow_label = self._SOURCE_NAMES.get(mode, ("follow", "followed colours"))
        cap.follow_hold = mode == colour_source.MANUAL
        if mode != colour_source.MANUAL:
            self._manual_seen = None
            return
        manual = tuple(self.palette_settings.manual_colours)
        if manual == self._manual_seen:
            return
        self._manual_seen = manual
        if cap.palette is None or self._palette_cap_resume is not None:
            return          # the first palette (at once) or the idle look's return takes it anyway
        p = cap.pending
        section = p.section if p is not None and p.section else (self._rebuild_section or "verse").lower()
        cap.request_palette(section, int(getattr(self.busk_energy, "tier", 1) or 1), cap.follow_keys or (),
                            drop=False, now=now, name="manual", label="manual palette", kind="manual")

    def _palette_cap_idle_step(self, now: float) -> None:
        """The idle look (a long silence) shows one colour of its own: it becomes
        the palette at once, and the music's palette comes back on the downbeat
        after the idle look has gone."""
        cap = self.palette_cap
        idle = self._idle_mix > 0.0
        if idle and self._palette_cap_resume is None:
            pal = cap.palette
            # A section still waiting for its downbeat is the palette to come back to.
            p = cap.pending
            if p is not None and p.kind in ("section", "drop") and p.keys:
                pal = palette_cap.CapPalette(p.name or "section", p.label or p.name or "section",
                                             palette_cap.distinct_keys(p.keys, cap.n))
                self._palette_cap_resume = (pal, int(p.turn or 0), p.section)
            else:
                self._palette_cap_resume = (pal, cap.turn, None)
            _, spec = self._idle_look_spec()
            rgb = spec["rgb"]
            if rgb is None:
                base = self._rebuild_base_color
                rgb = (base.r, base.g, base.b)
            cap.request_palette("idle", 0, (tuple(rgb),), drop=False, now=now, name="idle",
                                label="idle look", kind="idle")
        elif not idle and self._palette_cap_resume is not None:
            pal, turn, section = self._palette_cap_resume
            self._palette_cap_resume = None
            if pal is not None:
                section = section or (self._rebuild_section or "verse").lower()
                cap.request_palette(section, 1, pal.keys, drop=False, now=now, turn=turn,
                                    name=pal.name, label=pal.label, kind="resume")

    def _palette_cap_sync(self, n: int) -> None:
        """A new N (or the cap switched back on) starts afresh: the next palette lands at once."""
        cap = self.palette_cap
        if cap.n != n:
            cap.n = n
            cap.reset()
            self._palette_cap_section = None
            self._palette_cap_resume = None

    def _palette_cap_observe_legacy(self, fixtures: List[Fixture], n: int, now: float) -> None:
        """The legacy renderer gives no slots and no change points: a change of
        the section manager's section asks for the frame's own main hues."""
        try:
            section = str(self.section_manager.current_section.value or "verse").lower()
        except Exception:
            return
        if section != self._palette_cap_section:
            self._palette_cap_section = section
            self.palette_cap.request_palette(section, 1, palette_cap.frame_keys(fixtures, n),
                                             drop=section == "drop", now=now)

    def palette_cap_status(self) -> Dict:
        return self.palette_cap.status(self.palette_settings.cap, float(self.time))

    # --- #72: the show-state link ----------------------------------------------------

    def showstate_message(self, seq: int = 0) -> Dict:
        """The show-state published on /ws/showstate (docs/SHOWSTATE_LINK.md)."""
        return showstate.build_message(self, seq)

    def showstate_receive(self, data: Any, size: int = 0) -> bool:
        """A show-state the VJ app sent. Followed only in follow; never touches the clock."""
        return self.showstate_link.receive(data, float(self.time), self.palette_settings.role, size)

    def showstate_status(self) -> Dict:
        return self.showstate_link.status(float(self.time), self.palette_settings.role)

    def colour_source_status(self) -> Dict:
        """#73, read only: the colour and energy sources, whether a follow source is
        fresh, the manual palette, and every capture adapter (disabled ones with why)."""
        now = float(self.time)
        settings = self.palette_settings
        mode = self._colour_source()
        keys = self.source_keys(now)
        level = self.source_level(now)
        following = self._source_following(now)
        energy_following = (settings.energy_source == colour_source.ENERGY_FOLLOW and level is not None
                            and not self._show_quiet())
        return {
            "colour_source": mode,
            "energy_source": settings.energy_source,
            "choices": {"colour_source": list(colour_source.COLOUR_SOURCES),
                        "energy_source": list(colour_source.ENERGY_SOURCES)},
            "manual_colours": list(settings.manual_colours),
            "following": following,
            "keys": [showstate.rgb8(k) for k in keys] if keys else None,
            "source_level": round(level, 4) if level is not None else None,
            "energy_following": bool(energy_following),
            "external": self.external_source.status(now),
        }

    def _scheme_partner_of(self, colour: Tuple[float, float, float]):
        """The (bed, bars) that went with a scheme's beam colour, or None (a designed colour).
        Matched within a hair, not on exact floats, so a held colour always finds its bed."""
        partner = self._scheme_partner.get(colour)
        if partner is not None or not self._scheme_partner:
            return partner
        for key, value in self._scheme_partner.items():
            if max(abs(a - b) for a, b in zip(key, colour)) < 1e-6:
                return value
        return None

    def palettes_status(self) -> Dict:
        """D12b, read only: which palette libraries run and what each shows now."""
        settings = self.palette_settings
        scheme = palettes.SCHEMES_BY_NAME.get(self._scheme or "") if self._scheme_roles is not None else None
        beam = palettes.BEAMS_BY_NAME.get(self._beam_palette or "")
        position = palettes.POSITIONS_BY_NAME.get(self._position_palette or "")
        gate = self.gobo_gate
        # D12c: which of the fixtures' own slots the wheels show, in selection order.
        fixtures = self.fixtures.fixtures
        tabled = [fid for fid in self._gobo_order
                  if getattr(fixtures.get(fid), "gobo_table", None) is not None]
        slots_in_use: List[str] = []
        for fid in tabled:
            name = palettes.slot_name(fixtures[fid].gobo_table, gate.shown.get(fid, palettes.OPEN_WHEEL)[0])
            if name and name not in slots_in_use:
                slots_in_use.append(name)
        return {
            "settings": settings.as_dict(),
            "defaults": dict(palettes.DEFAULTS),
            "colour": {
                "mode": settings.colour,
                "scheme": scheme.name if scheme else None,
                "label": scheme.label if scheme else None,
                "kind": scheme.kind if scheme else None,
                "turn": self._scheme_turn if scheme else None,
                "colours": [list(c) for c in self._scheme_roles] if scheme else None,
            },
            "gobo": {
                "mode": settings.gobo,
                "palette": beam.name if (beam and settings.gobo_auto) else None,
                "label": beam.label if (beam and settings.gobo_auto) else None,
                "fixtures": len(self._gobo_order),
                "waiting": len(gate.waiting()),
                "changes_dark": gate.changes_dark,
                "changes_phrase": gate.changes_phrase,
                "tabled": len(tabled),
                "slots": slots_in_use if settings.gobo_auto else [],
            },
            "position": {
                "mode": settings.position,
                "palette": position.name if (position and settings.position_focus) else None,
                "label": position.label if (position and settings.position_focus) else None,
                "room_targets": sorted(self._focus_anchors or {}),
            },
            "cap": self.palette_cap_status(),
            "showstate": self.showstate_status(),
            "source": self.colour_source_status(),
        }

    def set_palettes(self, **changes: Any) -> Dict:
        """D12b: choose the palette libraries. Raises ValueError and changes nothing
        on a bad value. Nothing fires: the choice lands at the next change point."""
        self.palette_settings.set(**changes)
        return self.palettes_status()

    def set_focus_targets(self, targets: Optional[Iterable[Any]]) -> None:
        """D12b: the room's focus targets (focus_presets.targets) for the position
        palettes. None, or a room with none placed: the rig's own geometry."""
        anchors = palettes.anchors_from_targets(targets or ())
        self._focus_anchors = anchors or None

    def busking_status(self) -> Dict:
        """D12, read only: the change governor, the venue style and the restraint budget."""
        bar = self._phrase_bar() if self._clock_locked else None
        if bar is None:
            try:
                bar = int(math.floor(self._beat_clock_bars()))
            except Exception:
                bar = None
        governor = self.busk_governor.status(float(self.time), bar)
        governor["energy_tier"] = self.busk_energy.name
        governor["bar_energy"] = (round(self.busk_energy.bar_energy, 3)
                                  if self.busk_energy.bar_energy is not None else None)
        governor["clock_locked"] = bool(self._clock_locked)
        return {
            "governor": governor,
            "venue": self.venue_style.status(),
            "restraint": self.restraint.status(),
            "palettes": self.palettes_status(),
            "energy": self.show_energy_status(),
        }

    def show_energy_status(self) -> Dict:
        """Backlog #61, read only: what the tiers read, and what it is measured against."""
        raw = float(self.audio_features.energy or 0.0)
        gain_free = self._tier_energy is not None
        return {
            "source": "track" if gain_free else "input level",
            "tier_energy": round(self.show_energy(), 4),
            "raw_energy": round(raw if math.isfinite(raw) else 0.0, 4),
            "relative": round(self._energy_relative, 4) if self._energy_relative is not None else None,
            "reference_db": self._energy_reference_db if gain_free else None,
            "gain_offset_db": round(self._gain_offset_db, 2) if gain_free else None,
            "level_jump": bool(self._level_jump),
            "drops_vetoed": int(self.drops_vetoed),
            "music": not self._show_quiet(),
            # Backlog #63: what the rig's levels scale on.
            "level_energy": round(self.level_energy(), 4),
        }

    def set_venue_style(self, style: str) -> Dict:
        """D12: club (the default) or stage/camera. Raises ValueError; nothing changes then."""
        before = self.venue_style.style
        after = self.venue_style.set_style(style)
        self.config.venue_style = after
        if after != before:
            self._stage_prev = {}
            if self.venue_style.stage:
                # No shutter FX in stage mode: anything strobing stops now, and
                # a drain or blackout before a drop glides back.
                self._clear_strobes()
                self.smart_hits.release()
            self._record_safety_event("venue_style_set", {"style": after})
            self._sync_output_stage()
        return self.busking_status()

    # --- D11: smart automatic hits ------------------------------------------------

    def _smart_hits_playing(self) -> bool:
        """D5's playback gate, without D5's own switch: auto mode, audio arriving
        and not silent, the clock locked, no ambient hold or idle look. Call after
        `_auto_dimmer_playing`, which keeps the silence count."""
        if not self.smart_hits.settings.enabled or not self.config.auto_mode:
            return False
        age = self.audio_age
        if age is None or age >= self.AUDIO_STALE_S or self._audio_lost:
            return False
        if self._idle_active or self._ambient_mix > 0.0:
            return False
        if self._auto_quiet_since is not None and self.time - self._auto_quiet_since >= self.AUTO_DIMMER_SILENCE_S:
            return False
        return bool(self._clock_locked) or self.smart_hits.engaged

    def _hit_fixture_sets(self, manual: Iterable = ()) -> Tuple[List, List, List]:
        """(rig, accents, pops), each in selection order.

        rig: every fixture but dedicated strobes and fixtures an operator group
        holds on LTP, in the rig's stored "all" order. accents: the operator's
        accent selection when set, otherwise the room's washes and pars (the
        roles the automatic layer leaves to the look), otherwise the rig. pops:
        fixtures named or typed as blinders or audience lights, otherwise the
        static washes and pars that face the room.
        """
        taken = set(manual)
        fixtures = self.fixtures.fixtures
        ids = group_selection(self.fixtures, "all") or list(fixtures)
        rig = [fid for fid in dict.fromkeys(ids)
               if fid in fixtures and fid not in taken and not is_strobe_fixture(fixtures[fid])]
        roles = getattr(self, "_rebuild_roles", None) or {}
        in_rig = set(rig)
        chosen = self.smart_hits.settings.accent_fixtures
        if chosen:
            accents = [fid for fid in chosen if fid in in_rig]
        else:
            accents = [fid for fid in rig if roles.get(str(fid)) in (live_roles.WASH, live_roles.BED)] or list(rig)

        def audience(fid) -> bool:
            f = fixtures[fid]
            text = f"{getattr(f, 'fixture_type', '')} {getattr(f, 'name', '')}".lower()
            return "blinder" in text or "audience" in text

        pops = [fid for fid in rig if audience(fid)] or [fid for fid in rig if roles.get(str(fid)) == live_roles.BED]
        return rig, accents, pops

    def _smart_hits_input(self, beat: group_dimmer.BeatInput, manual: Iterable = ()) -> dimmer_hits.HitInput:
        rig, accents, pops = self._hit_fixture_sets(manual)
        # D12: the blinders (pops) are a reserve tool; they wait for the budget.
        if pops and not self.restraint.allows(busking.BLINDERS):
            pops = []
        prediction = getattr(self.section_manager, "drop_prediction", None)
        return dimmer_hits.HitInput(
            now=float(self.time), beats=beat.audio_beats, bar_offset=int(beat.bar_offset),
            bpm=float(beat.bpm), flash_hz=float(beat.flash_hz), section=str(self._rebuild_section or ""),
            predicted=bool(getattr(prediction, "pending", False)),
            predicted_confidence=float(getattr(prediction, "confidence", 0.0) or 0.0),
            predicted_seconds=float(getattr(prediction, "seconds_to_drop", 0.0) or 0.0),
            rig=rig, accents=accents, pops=pops,
            # D12: stage/camera mode makes no blackout of its own.
            blackout_allowed=not self.venue_style.stage,
        )

    def _observe_hit_ledger(self, now: float) -> None:
        """Every frame's final level, for the ledger of flashes the stage would count."""
        try:
            self.smart_hits.ledger.observe(now, {
                fid: float(f.dimmer) for fid, f in self.fixtures.fixtures.items() if not is_strobe_fixture(f)})
        except Exception:
            logger.exception("Could not observe the frame for the flash ledger")

    def smart_hits_status(self) -> Dict:
        """D11, read only: on, the sensitivity, the last hit, the next anticipated drop."""
        status = self.smart_hits.status(float(self.time))
        status["playing"] = bool(self.smart_hits.engaged)
        status["layer_level"] = round(self.dimmer_mix.layer_level(dimmer_mix.LAYER_HITS), 4)
        return status

    def set_smart_hits(self, enabled: Optional[bool] = None, sensitivity: Optional[float] = None,
                       accent_fixture_ids: Optional[List[str]] = None, clear_accents: bool = False) -> Dict:
        """D11: switch the hits, set the sensitivity (0-1) and the accent fixtures
        in selection order. Raises ValueError; nothing changes then."""
        if accent_fixture_ids is not None:
            known = self.fixtures.fixtures
            missing = [str(f) for f in accent_fixture_ids if str(f) not in known]
            if missing:
                raise ValueError(f"Not in the live rig: {', '.join(missing[:10])}")
        self.smart_hits.configure(enabled=enabled, sensitivity=sensitivity,
                                  accent_fixtures=accent_fixture_ids, clear_accents=clear_accents)
        return self.smart_hits_status()

    def _emit_dmx(self):
        """Send one DMX frame per universe that currently holds fixtures."""
        # #71: last on every frame, from every renderer, before anything reads the
        # fixtures: the console bytes and the previs rows take the same colours.
        self._apply_palette_cap()
        self._finish_strobe_frame()
        self._sync_output_stage()
        callback = self._dmx_callback
        if callback is None:
            return

        # With a stage attached the master is applied there, once, to every
        # writer. Applying it here as well would square it.
        master = 1.0 if self._output_stage is not None else self.output_master
        get_frames = getattr(self.fixtures, "get_dmx_frames", None)
        if get_frames is None:
            callback(0, self.fixtures.get_dmx_frame(universe=0, master=master))
            return

        for universe, frame in get_frames(master=master).items():
            self._emitted_universes.add(universe)
            callback(universe, frame)

    @staticmethod
    def _manager_universes(manager: FixtureGroupManager) -> List[int]:
        """List the universes a fixture manager occupies."""
        get_universes = getattr(manager, "get_universes", None)
        if get_universes is not None:
            return list(get_universes())
        return sorted({int(getattr(f, "universe", 0) or 0) for f in manager.fixtures.values()})

    def set_fixture_manager(self, manager: FixtureGroupManager) -> None:
        """
        Replace the active rig at runtime.

        Universes the outgoing rig occupied but the incoming rig does not are
        blacked out first; without that they would never receive another frame
        and their fixtures would stay latched at their last values. With a
        release callback they are also taken off the wire, so the box stops
        claiming a universe that another console or node may now be driving.
        """
        outgoing = self._manager_universes(self.fixtures)
        incoming = set(self._manager_universes(manager))

        for universe in outgoing:
            if universe in incoming or universe not in self._emitted_universes:
                continue
            if self._release_callback is not None:
                self._release_callback(universe)
            elif self._dmx_callback is not None:
                self._dmx_callback(universe, [0] * 512)
            else:
                continue
            self._emitted_universes.discard(universe)

        self.fixtures = manager
        # A group effect names fixtures by id, and a new rig's "rf12" may be a
        # different head: the operator starts it again on the new rig.
        self.group_dimmers.clear()
        self.auto_dimmer.forget()
        self.smart_hits.forget()
        # D12: a new rig has no look on it, and the stage fade starts from it.
        self.busk_governor.forget()
        self._stage_prev = {}
        # D12b: a new rig's wheels are at home and its texture role is its own.
        self.gobo_gate.reset()
        self._gobo_order = []
        self._gobo_order_key = None
        self._beam_palette = None
        self._position_palette = None
        self._focus_anchors = None      # the installer hands over the new rig's room

        self._mib_states.clear()
        # D10: a new rig has no positions to keep and no movement to follow.
        self.move_in_black.release_all()
        self._movement_wave = None
        self._movement_wave_cache = None
        self._fixture_state_snapshot = []
        for cache in (
            self.movement._fixture_targets,
            self.movement._fixture_current,
            self.movement._random_targets,
            self.movement._fixture_positions,
            self.movement._position_phase_cache,
            self.pro_movement._current_positions,
            self.pro_movement._rate_limited_positions,
        ):
            cache.clear()

        retain = getattr(self.key_lighting, "retain_fixtures", None)
        if callable(retain):
            retain(manager.fixtures.keys())

        if self._lfo_engine is not None:
            self._lfo_engine.set_fixture_count(len(manager.fixtures))

    def set_lfo_engine(self, lfo_engine: LFOEngine):
        """
        Set the LFO engine for grandMA2-style effects.

        Args:
            lfo_engine: LFOEngine instance
        """
        self._lfo_engine = lfo_engine
        # Sync fixture count
        fixture_count = len(self.fixtures.fixtures)
        lfo_engine.set_fixture_count(fixture_count)

    def get_lfo_engine(self) -> Optional[LFOEngine]:
        """Get the LFO engine instance."""
        return self._lfo_engine

    def enable_pro_lighting(self, enabled: bool = True):
        """Enable professional lighting integration."""
        self._pro_lighting_enabled = enabled

    def set_genre(self, genre, crossfade: bool = True, pin: Optional[bool] = True):
        """Set the active genre profile.

        `pin` says how firmly genre detection may move it afterwards. True (an
        operator's choice) holds it against detection; False (a startup
        default) lets the first confident detection replace it; None leaves the
        detection gate as it is, for detection's own switches.
        """
        from ..lighting.movement_patterns import apply_genre_defaults
        if pin is not None:
            self._genre_operator_pinned = bool(pin)
            self._ml_genre_gate.current = genre.value
            self._ml_genre_gate.current_confidence = 1.0 if pin else 0.0
            self._ml_genre_gate.pending = None
            self._ml_genre_gate.pending_count = 0
        self.genre_manager.set_genre(genre, crossfade)
        self.key_lighting.set_genre(genre.value)
        # Apply genre speed defaults to pro movement
        apply_genre_defaults(self.pro_movement.params, genre.value)
        # Sync genre to pro strobe budget and decision engine
        self.pro_effects.strobe.set_genre(genre.value)
        self.decision.set_genre(genre.value)

    def set_section(self, section, immediate: bool = False):
        """Manually trigger a song section change."""
        self.section_manager.trigger_section(section, immediate)
        # Sync to decision engine
        self.decision.set_section(section.value if hasattr(section, 'value') else str(section))

    def update_audio(
        self,
        energy: float = 0.0,
        bass: float = 0.0,
        mid: float = 0.0,
        high: float = 0.0,
        is_beat: bool = False,
        beat_number: int = 0,
        valence: float = 0.5,
        arousal: float = 0.5,
        spectral_flux: float = 0.0,
        bpm: float = 128.0,
        ml_data: dict = None,
        programme_level: Optional[float] = None,
        tempo_confidence: Optional[float] = None,
        track_id: Optional[int] = None,
        track_transition: Optional[float] = None,
        tier_energy: Optional[float] = None,
        energy_relative: Optional[float] = None,
        energy_reference_db: Optional[float] = None,
        energy_gain_offset_db: Optional[float] = None,
        level_jump: Optional[bool] = None,
        level_energy: Optional[float] = None,
        detector_energy: Optional[float] = None,
    ):
        """
        Update audio state from audio analyzer.

        Backlog #64: `detector_energy` is the raw level unclipped
        (`schemas.audio.engine_energy(..., clip=False)`), the section detector's
        input. None keeps the detector on `energy`, as before.

        Backlog #61: `tier_energy` (0..1) and `energy_relative` (an amplitude
        ratio, 1.0 = the reference) are the analyser's energy measured against
        the track itself, not the input level (`energy_reference.GainFreeEnergy`).
        When given, the tiers (D5, D12's energy tier and restraint), the
        "is music playing" gates and D11's onsets read them, so the show makes
        the same choices at any input gain. None (a source with no reference,
        or a test driving levels by hand) keeps the raw `energy` everywhere.

        Args:
            programme_level: Loudness relative to this material's own running
                reference (0.5 = the reference), or None when the source
                publishes none. Playback-level invariant, and used only where
                that invariance is what is wanted - it is deliberately not the
                energy the rig renders from; see `schemas.audio.engine_energy`.
            energy: Overall RMS energy (0-1)
            bass: Bass band energy (0-1)
            mid: Mid band energy (0-1)
            high: High band energy (0-1)
            is_beat: Beat detected this frame
            beat_number: Current beat count
            valence: Mood valence (0=sad, 1=happy)
            arousal: Mood arousal (0=calm, 1=excited)
            spectral_flux: Rate of spectral change
            bpm: Detected BPM
            ml_data: ML pipeline output (emotion_vector, emotion_mapping, structure, genre)
            tempo_confidence: The analyser's 0-1 confidence that `bpm` is the
                tempo an operator would count, or None when the source has no
                drum-aware tempo. When given, it decides the clock's metrical
                level; see `_beat_clock_level`.
            track_id: Which record is playing, from the analyser's track-change
                detector, or None when the source has none. A change starts a
                new song (palette, drop history) on the next bar line, with no
                silence needed; see `_detect_song_change`.
            track_transition: 0..1, how far a DJ blend into a new record has
                got. While it is above zero the colour holds.
        """
        # A tempo of 0, negative or NaN (silence, a detector that has not locked)
        # divided by zero in the decision engine's cooldowns and dropped frames.
        # Hold the last good tempo until a real one arrives.
        try:
            bpm = float(bpm)
        except (TypeError, ValueError):
            bpm = float("nan")
        if not (math.isfinite(bpm) and bpm > 0):
            last = getattr(self.audio_state, "bpm", 128.0)
            bpm = last if isinstance(last, (int, float)) and math.isfinite(last) and last > 0 else 128.0

        # Any call at all means audio is arriving; see `_audio_loss_check`.
        self._last_audio_t = self.time
        if self._audio_lost:
            self._audio_lost = False
            logger.info("Audio input is back; leaving the ambient hold")
        self._tier_energy = _unit_or_none(tier_energy)
        self._energy_relative = _finite_or_none(energy_relative)
        # Backlog #63: the level the rig renders at, corrected to the nominal send.
        self._level_energy = _unit_or_none(level_energy)
        detector = _finite_or_none(detector_energy)
        self._detector_raw = max(0.0, detector) if detector is not None else None
        if self._tier_energy is None:
            self._energy_relative = None
            self._level_energy = None
        try:
            ref_db = float(energy_reference_db) if energy_reference_db is not None else None
        except (TypeError, ValueError):
            ref_db = None
        self._energy_reference_db = round(ref_db, 2) if ref_db is not None and math.isfinite(ref_db) else None
        # A fader move the analyser recognised (same music, every band scaled
        # alike): the section detector's raw input is taken back by it, and no
        # drop is named while the level is jumping.
        offset = _finite_signed_or_none(energy_gain_offset_db) if self._tier_energy is not None else None
        self._gain_offset_db = offset if offset is not None else 0.0
        self._level_jump = bool(level_jump) if self._tier_energy is not None else False
        try:
            if self._tier_energy is not None:
                loud = self._tier_energy >= float(self.config.silence_threshold)
            else:
                loud = float(energy) >= float(self.config.silence_threshold)
        except (TypeError, ValueError):
            loud = False
        if loud:
            self._music_heard = True
        # The level as it arrived, for `_idle_look_step`. Not the analysed
        # energy the renderers read: that is pulled up to a resting level when
        # the feed dies, which is not music.
        self._idle_audio_loud = loud
        try:
            self._reported_track_id = int(track_id) if track_id is not None else None
        except (TypeError, ValueError):
            self._reported_track_id = None
        try:
            blend = float(track_transition) if track_transition is not None else 0.0
        except (TypeError, ValueError):
            blend = 0.0
        self._track_transition = blend if 0.0 <= blend <= 1.0 else 0.0

        try:
            conf = float(tempo_confidence) if tempo_confidence is not None else None
        except (TypeError, ValueError):
            conf = None
        if conf is not None and not (0.0 <= conf <= 1.0):
            conf = None
        self._reported_tempo_confidence = conf

        # Mood values may arrive as either [0..1] or [-1..1] depending on source.
        # Normalize once here so color logic is stable and explicit.
        raw_valence = float(valence)
        raw_arousal = float(arousal)
        if isinstance(ml_data, dict):
            ev = ml_data.get("emotion_vector", {})
            if isinstance(ev, dict):
                raw_valence = float(ev.get("valence", raw_valence))
                raw_arousal = float(ev.get("arousal", raw_arousal))

        def _norm_mood(v: float) -> float:
            if v < -0.01 or v > 1.01:
                v = (v + 1.0) * 0.5
            return max(0.0, min(1.0, v))

        norm_valence = _norm_mood(raw_valence)
        norm_arousal = _norm_mood(raw_arousal)

        # If upstream mood is flat/absent, derive a gentle fallback so colors still move.
        if abs(raw_valence) < 1e-6 and abs(raw_arousal) < 1e-6:
            norm_arousal = max(norm_arousal, min(1.0, 0.25 + energy * 0.7))
            spectral_balance = high - bass
            norm_valence = max(0.0, min(1.0, 0.5 + spectral_balance * 0.35 + (mid - 0.5) * 0.1))

        # Stabilize base song color identity: heavy smoothing + deadband on mood axes.
        valence_diff = norm_valence - self._smoothed_valence
        if abs(valence_diff) > 0.015:
            self._smoothed_valence += valence_diff * 0.03
        arousal_diff = norm_arousal - self._smoothed_arousal
        if abs(arousal_diff) > 0.015:
            self._smoothed_arousal += arousal_diff * 0.05

        # Update audio features for color mapping
        self.audio_features = AudioFeatures(
            energy=energy,
            bass=bass,
            mid=mid,
            high=high,
            valence=max(0.0, min(1.0, self._smoothed_valence)),
            arousal=max(0.0, min(1.0, self._smoothed_arousal)),
            is_beat=is_beat,
            beat_intensity=bass if is_beat else 0.0
        )

        # Update audio state for decision engine
        # Backlog #61: the decision engine's state machine (build on a rising
        # trend, drop after a build) compares raw differences against absolute
        # steps, so it reads the level as a full-scale feed would give it. Its
        # forced drop hold otherwise came and went with the input gain.
        self.audio_state.energy = self.gain_free_level() if self._energy_relative is not None else energy
        self.audio_state.bass = bass
        self.audio_state.mid = mid
        self.audio_state.high = high
        self.audio_state.spectral_flux = spectral_flux
        self.audio_state.is_beat = is_beat
        self.audio_state.beat_number = beat_number
        self.audio_state.bpm = bpm
        self._programme_level = programme_level
        # D11: the block is queued here (the audio callback) and read for onsets
        # on the next render frame, so the hit lands one frame after its onset.
        # Backlog #61: D11 reads the level against the track (unclipped), so its
        # quiet-material floor and "louder than the build" ignore the fader.
        block_energy = self.gain_free_level(clip=False) if self._energy_relative is not None else energy
        try:
            self.smart_hits.feed(dimmer_hits.AudioBlock(
                t=float(self.time), energy=float(block_energy), bass=float(bass), mid=float(mid),
                high=float(high), flux=float(spectral_flux), is_beat=bool(is_beat),
                programme=float(programme_level) if programme_level is not None else None,
                level=self._hit_trend_level()))
        except (TypeError, ValueError):
            pass

        # Update BPM (raw for reactive layers)
        self.config.bpm = bpm

        # Phase-lock the musical clock to this block. Wrapped because it runs on
        # the audio callback: a bad frame of analysis must not stop the show.
        try:
            self._beat_clock_observe(energy, bpm, is_beat, beat_number)
        except Exception:
            pass
        self._sync_section_manager_tempo(bpm)

        # Smooth BPM for non-reactive movement clock to avoid jitter from detector noise.
        target_bpm = max(60.0, min(200.0, float(bpm)))
        if self._clock_locked:
            # The locked clock is the engine's tempo; the reported BPM is only
            # the fallback for material it cannot find a pulse in.
            self._smoothed_movement_bpm = max(60.0, min(200.0, 60.0 / self._clock_period))
        elif self.config.movement_music_reactive:
            self._smoothed_movement_bpm = target_bpm
        else:
            # Heavy low-pass keeps movement steady while still following long-term tempo drift.
            self._smoothed_movement_bpm += (target_bpm - self._smoothed_movement_bpm) * 0.02

        # Handle beat triggers
        if is_beat and beat_number != self.beat_count:
            self.beat_count = beat_number
            self.last_beat_time = self.time
            self._on_beat(beat_number)

        # Song change detection for palette locking
        if self.config.lock_palette_per_song:
            self._detect_song_change(energy, ml_data)

        # Process ML pipeline data when pro lighting is enabled
        if ml_data and self._pro_lighting_enabled:
            self._apply_ml_data(ml_data)

    def _detect_song_change(self, energy: float, ml_data: dict = None):
        """Detect song changes (silence + ML transition cues) and switch color palette."""
        current_time = self.time

        # --- The analyser's track-change detector: a DJ mix has no silence ---
        track_id = self._reported_track_id
        if track_id is not None:
            if self._track_id is not None and track_id != self._track_id:
                self._pending_palette_reseed = True
                self._pending_palette_reseed_at = current_time
            self._track_id = track_id
        # The clock's own bar line is the safe place to change looks; the ML
        # structure data, when there is any, can add its boundaries to it.
        safe_boundary = self._rebuild_downbeat_event()

        # --- ML-aware song transition detection (preferred over silence heuristics) ---
        structure_data = ml_data.get("structure", {}) if isinstance(ml_data, dict) else {}
        if structure_data:
            section = str(structure_data.get("section", "unknown")).lower()
            is_boundary = bool(structure_data.get("is_section_boundary", False))
            transition = structure_data.get("transition", {}) if isinstance(structure_data.get("transition", {}), dict) else {}
            transition_window_s = float(structure_data.get("transition_window_s", transition.get("window_s", 1.25)) or 1.25)
            transition_prob = float(
                structure_data.get("song_transition_probability",
                structure_data.get("transition_probability",
                transition.get("song_change_probability", 0.0))) or 0.0
            )
            explicit_transition = bool(
                structure_data.get("is_song_transition")
                or structure_data.get("new_song")
                or transition.get("is_song_transition")
            )
            song_marker = structure_data.get("song_id") or structure_data.get("track_id")
            marker_changed = bool(song_marker and song_marker != self._song_transition_marker)
            transition_candidate = explicit_transition or transition_prob >= 0.8 or marker_changed

            if song_marker:
                self._song_transition_marker = song_marker

            if transition_candidate:
                self._pending_palette_reseed = True
                self._pending_palette_reseed_at = current_time + max(0.3, transition_window_s)

            phrase_boundary = (self.audio_state.beat_number > 0 and self.audio_state.beat_number % 16 == 0)
            safe_boundary = safe_boundary or is_boundary or phrase_boundary or section in {"intro", "outro", "breakdown"}

        if self._pending_palette_reseed and (
            (current_time >= self._pending_palette_reseed_at and safe_boundary)
            or current_time >= self._pending_palette_reseed_at + 0.75
        ):
            if current_time - self._last_palette_reseed_time > 2.0:
                self._pending_palette_reseed = False
                self._last_palette_reseed_time = current_time
                self._on_song_change()
                return

        # Backlog #61: silence is under the analyser's noise floor, not under a
        # raw level a quiet booth send already sits below.
        if self._show_quiet(energy):
            # Audio is silent
            if self._silence_start_time is None:
                self._silence_start_time = current_time
            elif current_time - self._silence_start_time >= self.config.silence_duration_for_song_change:
                # Silence long enough - song changed!
                if self._palette_locked:
                    self._on_song_change()
        else:
            # Audio playing
            self._silence_start_time = None
            if not self._palette_locked:
                # First audio after startup or song change - lock this palette
                self._palette_locked = True
                print(f"[Effects] Palette locked: {self._current_song_palette.value}")

    def _sync_section_manager_tempo(self, bpm: float) -> None:
        """Give the section manager the tempo the show is counting.

        It times its crossfades, anticipation and build-up ramps in bars, and
        it never heard a tempo after construction, so every song ran on the
        default 128 BPM: a 2-bar build at 87 BPM ended a bar and a half early.
        The locked clock's tempo is preferred over the raw detector's.
        """
        try:
            if self._clock_locked and self._clock_period > 0:
                tempo = 60.0 / self._clock_period
            else:
                tempo = float(bpm)
            if math.isfinite(tempo) and tempo > 0:
                self.section_manager.set_bpm(tempo)
        except Exception:
            pass

    def _observe_club_style(self, genre_data: Dict) -> None:
        """Count the genre model's fresh answers and adopt a style they agree on.

        The analyser repeats its last answer on every block, so only a new
        `seq` is a vote. Unsure or non-music answers keep the style in force: a
        breakdown or a talk-over says nothing about what the room is playing.
        An operator's genre choice wins and the model is not followed.
        """
        seq = genre_data.get("seq")
        if seq is not None and seq == self._club_style_seq:
            return
        self._club_style_seq = seq
        if self._genre_operator_pinned:
            return
        style = str(genre_data.get("genre") or "").lower()
        try:
            confidence = float(genre_data.get("genre_confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        if style not in _CLUB_STYLE_LOOKS or confidence < _CLUB_STYLE_MIN_CONFIDENCE:
            self._club_style_candidate = None
            self._club_style_votes = 0
            return
        if style == self._club_style:
            self._club_style_candidate = None
            self._club_style_votes = 0
            return
        if style == self._club_style_candidate:
            self._club_style_votes += 1
        else:
            self._club_style_candidate = style
            self._club_style_votes = 1
        if self._club_style_votes >= _CLUB_STYLE_VOTES:
            self._adopt_club_style(style)

    def _adopt_club_style(self, style: str) -> None:
        """Take a new club style. Colour follows on the next phrase line and
        movement on the next pattern change, so nothing jumps."""
        self._club_style = style
        self._club_style_candidate = None
        self._club_style_votes = 0
        palettes = _CLUB_STYLE_LOOKS[style]["palettes"]
        if self._current_song_palette not in palettes:
            self._palette_index = 0
            self._current_song_palette = palettes[0]
            self.color.set_palette(self._current_song_palette)
            self.config.palette = self._current_song_palette
            self._palette_version += 1
        logger.info("Club style now %s", style)

    def _on_song_change(self):
        """Handle song change - pick new color palette and reset ML state."""
        # Cycle to next palette, within the club style's palettes once one is known
        look = _CLUB_STYLE_LOOKS.get(self._club_style or "")
        palettes = list(look["palettes"]) if look else self._available_palettes
        self._palette_index = (self._palette_index + 1) % len(palettes)
        self._current_song_palette = palettes[self._palette_index]
        self._palette_locked = False  # Will lock on next audio
        self._palette_version += 1
        self._pending_palette_reseed = False
        # A new song has its own sections to remember (D5 recall).
        self.auto_dimmer.forget()
        # D11: and its own builds and onsets; a drain in progress glides back.
        self.smart_hits.release()
        self.smart_hits.build.reset()

        # Apply the new palette
        self.color.set_palette(self._current_song_palette)
        self.config.palette = self._current_song_palette

        # Reset pro lighting state for new song
        if self._pro_lighting_enabled:
            from ..lighting.section_manager import SongSection
            self.pro_effects.strobe.reset_song_budget()
            self.section_manager.trigger_section(SongSection.UNKNOWN, immediate=True)
            self.pro_effects.build.stop()
            self._ml_emotion_mapping = None

        self._reset_drop_anticipation()

        # A new record has its own loudness: the last one's reference would
        # squash a quieter intro or clip a hotter master.
        self.decision.reset_dynamics()

        # Reset section-template "home" state and MIB transitions for next song
        self._song_home_section = None
        self._song_home_template = None
        self._current_section_template_key = None
        self._mib_states.clear()

        # A new record is a new phrase grid and a fresh look.
        self._phrase_origin_bar = None
        self._rebuild_pattern_key = None
        self._rebuild_color_key = None
        self._rebuild_color_hold_until = 0.0
        # D12: its sections have looks of their own, and its budget starts closed.
        self.busk_governor.forget()
        self.restraint.forget()
        self._rebuild_colour_target = None
        # D12b: the new song's sections take palettes of their own.
        self._scheme = None
        self._scheme_turn = 0
        self._beam_palette = None
        self._position_palette = None

        print(f"[Effects] Song changed! New palette: {self._current_song_palette.value}")

    def _get_palette_narrative_variant(self, section: str) -> Dict[str, float]:
        """Section-aware palette narrative controls for one-song palette identity."""
        section = (section or "unknown").lower()
        base_variant = {
            "accent_swap": 0.0,
            "sat_mult": 1.0,
            "white_mix": 0.03,
            "color_count": 3.0,
        }
        if section in {"intro", "verse"}:
            return base_variant
        if section in {"chorus", "drop", "peak"}:
            return {
                "accent_swap": 1.0,
                "sat_mult": 1.2,
                "white_mix": 0.02,
                "color_count": 3.0,
            }
        if section in {"breakdown", "bridge"}:
            return {
                "accent_swap": 0.0,
                "sat_mult": 0.75,
                "white_mix": 0.12,
                "color_count": 1.0,
            }
        return {
            "accent_swap": 0.0,
            "sat_mult": 0.92,
            "white_mix": 0.06,
            "color_count": 2.0,
        }

    def _apply_palette_narrative_to_fixture(self, fixture: Fixture, fixture_index: int, section: str):
        """Apply section-level palette variants while preserving song-level palette identity."""
        variant = self._get_palette_narrative_variant(section)

        r, g, b = fixture.red, fixture.green, fixture.blue
        avg = (r + g + b) / 3.0

        sat_mult = max(0.0, float(variant["sat_mult"]))
        r = avg + (r - avg) * sat_mult
        g = avg + (g - avg) * sat_mult
        b = avg + (b - avg) * sat_mult

        if variant["color_count"] <= 1.0:
            r = g = b = avg
        elif variant["color_count"] <= 2.0:
            if fixture_index % 2:
                r, b = b, r

        if variant["accent_swap"] >= 0.5 and fixture_index % 2:
            r, b = b, r

        white_mix = max(0.0, min(0.4, float(variant["white_mix"])))
        r = r * (1.0 - white_mix) + white_mix
        g = g * (1.0 - white_mix) + white_mix
        b = b * (1.0 - white_mix) + white_mix

        fixture.red = max(0.0, min(1.0, r))
        fixture.green = max(0.0, min(1.0, g))
        fixture.blue = max(0.0, min(1.0, b))

    def _gate_target_switch(
        self,
        gate: _TargetGateState,
        *,
        candidate: str,
        confidence: float,
        confidence_on: float,
        confidence_off: float,
        consecutive_frames: int,
        min_hold_ms: int,
        min_confidence_delta: float,
    ) -> bool:
        """Return True when a candidate passes confidence/hold/hysteresis gates."""
        if not candidate:
            gate.pending = None
            gate.pending_count = 0
            return False

        confidence = float(confidence)
        now = self.time
        min_hold_s = max(0, int(min_hold_ms)) / 1000.0
        required_frames = max(1, int(consecutive_frames))

        # Keep current target when candidate is effectively the same/too weak.
        if gate.current == candidate:
            if confidence >= confidence_off:
                gate.current_confidence = max(gate.current_confidence * 0.9, confidence)
            gate.pending = None
            gate.pending_count = 0
            return False

        if confidence < confidence_off:
            gate.pending = None
            gate.pending_count = 0
            return False

        # Minimum hold duration before accepting another major target change.
        if now - gate.last_accept_time < min_hold_s:
            return False

        # Hysteresis: require meaningful confidence margin over current target.
        if gate.current is not None and confidence < (gate.current_confidence + min_confidence_delta):
            gate.pending = None
            gate.pending_count = 0
            return False

        # Require a strong candidate for N consecutive frames.
        if confidence >= confidence_on:
            if gate.pending == candidate:
                gate.pending_count += 1
            else:
                gate.pending = candidate
                gate.pending_count = 1
        else:
            gate.pending = None
            gate.pending_count = 0
            return False

        if gate.pending_count < required_frames:
            return False

        gate.current = candidate
        gate.current_confidence = confidence
        gate.last_accept_time = now
        gate.pending = None
        gate.pending_count = 0
        return True

    def _apply_ml_data(self, ml_data: dict):
        """Apply ML pipeline data (MERT emotion, structure, genre) to pro lighting modules.

        This is the core wiring that makes the system fully automatic:
        audio -> ML models -> lighting parameter modulation.
        """
        from ..lighting.genre_profiles import Genre
        from ..lighting.section_manager import SongSection
        from ..lighting.pro_effects import ColorTemperature

        # --- Genre auto-switching ---
        genre_data = ml_data.get("genre")
        # A heuristic guess is shown, never obeyed: it would retune the whole
        # show to the wrong genre (it reads club music as ambient). A "shadow"
        # answer is the trained model being checked on a real night: logged,
        # never obeyed. The trained
        # model's answer is a club style, which leans palette and movement only
        # and leaves strobe budget, dynamics and sections alone.
        if genre_data and genre_data.get("source") == "model":
            self._observe_club_style(genre_data)
        elif genre_data and genre_data.get("source") not in ("heuristic", "shadow"):
            detected_genre = genre_data.get("genre", "").lower()
            confidence = genre_data.get("genre_confidence", 0.0)
            gate_passed = (
                self._gate_target_switch(
                    self._ml_genre_gate,
                    candidate=detected_genre,
                    confidence=confidence,
                    confidence_on=self.config.ml_genre_confidence_on,
                    confidence_off=self.config.ml_genre_confidence_off,
                    consecutive_frames=self.config.ml_genre_consecutive_frames,
                    min_hold_ms=self.config.ml_genre_min_hold_ms,
                    min_confidence_delta=self.config.ml_genre_min_confidence_delta,
                )
                if self.config.ml_target_gating_enabled
                else confidence >= self.config.ml_genre_confidence_on
            )
            if gate_passed:
                genre_map = {
                    "edm": Genre.EDM,
                    "rock": Genre.ROCK,
                    "metal": Genre.ROCK,
                    "pop": Genre.POP,
                    "hip_hop": Genre.HIP_HOP,
                    "jazz": Genre.JAZZ,
                    "classical": Genre.JAZZ,
                    "ambient": Genre.JAZZ,
                }
                genre_enum = genre_map.get(detected_genre)
                if genre_enum and genre_enum != self.genre_manager.current_genre:
                    self.set_genre(genre_enum, pin=None)
                    # Reset strobe budget for genre change
                    self.pro_effects.strobe.set_genre(detected_genre)
                    self.pro_effects.strobe.reset_song_budget()
                    print(f"[ML] Genre auto-switched to {detected_genre} (conf={confidence:.2f})")

        # --- Structure-driven section changes ---
        structure_data = ml_data.get("structure")
        if structure_data:
            detected_section = structure_data.get("section", "unknown")
            section_confidence = structure_data.get("section_confidence", 0.0)
            is_boundary = structure_data.get("is_section_boundary", False)

            gate_passed = (
                self._gate_target_switch(
                    self._ml_section_gate,
                    candidate=detected_section,
                    confidence=section_confidence,
                    confidence_on=self.config.ml_section_confidence_on,
                    confidence_off=self.config.ml_section_confidence_off,
                    consecutive_frames=self.config.ml_section_consecutive_frames,
                    min_hold_ms=self.config.ml_section_min_hold_ms,
                    min_confidence_delta=self.config.ml_section_min_confidence_delta,
                )
                if self.config.ml_target_gating_enabled
                else section_confidence >= self.config.ml_section_confidence_on
            )

            if gate_passed:
                section_map = {
                    "intro": SongSection.INTRO,
                    "verse": SongSection.VERSE,
                    "chorus": SongSection.CHORUS,
                    "bridge": SongSection.BRIDGE,
                    "drop": SongSection.DROP,
                    "breakdown": SongSection.BREAKDOWN,
                    "build_up": SongSection.BUILDUP,
                    "outro": SongSection.OUTRO,
                    "instrumental": SongSection.VERSE,
                    "solo": SongSection.CHORUS,
                }
                section_enum = section_map.get(detected_section)
                if section_enum and section_enum != self.section_manager.current_section:
                    # Use immediate transition on section boundaries, crossfade otherwise
                    self.section_manager.trigger_section(section_enum, immediate=is_boundary)

            # Handle buildup->drop anticipation from transition predictions
            transition = structure_data.get("transition", {})
            if transition.get("is_buildup") and transition.get("buildup_progress", 0) > 0:
                buildup_progress = transition["buildup_progress"]
                if not self.pro_effects.build.is_active and buildup_progress < 0.3:
                    # Start build effect for the buildup section
                    bars_until = transition.get("bars_until", 8)
                    self.pro_effects.build.trigger(
                        duration_beats=max(4.0, bars_until * 4),
                        curve="quadratic",
                    )
                # Pre-drop blackout: trigger 0.75s before the drop hits
                if buildup_progress > 0.85 and transition.get("bars_until", 4) <= 1:
                    if self.pro_effects.get_blackout_override() is None:
                        self.pro_effects.trigger_pre_drop_blackout(duration=0.75)

        # --- MERT emotion -> lighting parameter modulation ---
        emotion_mapping = ml_data.get("emotion_mapping")
        if emotion_mapping:
            # Color temperature from valence
            warmth = emotion_mapping.get("palette_warmth", 0.5)
            if warmth > 0.65:
                self.pro_effects.wash.set_color_temperature(ColorTemperature.WARM, blend=0.25)
            elif warmth < 0.35:
                self.pro_effects.wash.set_color_temperature(ColorTemperature.COOL, blend=0.25)
            else:
                self.pro_effects.wash.set_color_temperature(ColorTemperature.NEUTRAL, blend=0.1)

            # Coverage -> fixture spread on wash
            coverage = emotion_mapping.get("coverage", 0.5)
            self.pro_effects.wash.set_fixture_spread(1.0 - coverage)

            # Store emotion mapping for use in _update_fixtures
            self._ml_emotion_mapping = emotion_mapping

    def _on_beat(self, beat_number: int):
        """Handle beat event."""
        # Trigger dimmer beat sync
        self.dimmer.trigger_beat(beat_number)

        # Trigger strobe beat if in beat-locked mode
        self.strobe.trigger_beat(beat_number)

        # Trigger movement beat (for bump patterns and beat-locked effects)
        self.movement.trigger_beat()

        # Forward beat to pro lighting modules
        if self._pro_lighting_enabled:
            if self.config.movement_music_reactive:
                self.pro_movement.trigger_beat()
            self.pro_effects.trigger_beat(beat_number)
            self.section_manager.trigger_beat(beat_number)

        # White strobe flash ONLY on extreme high energy moments (drops, climaxes)
        # Must be: every 16th beat (start of 4-bar phrase) + very high energy + high bass
        is_phrase_start = beat_number % 16 == 0
        extreme_energy = self.level_energy() > 0.85 and self.audio_features.bass > 0.85

        if is_phrase_start and extreme_energy:
            # Trigger a short white strobe burst on drops/climaxes
            self._white_strobe_flash = True
            self._white_strobe_decay = 0.08  # 80ms flash

        # Subtle reactive white accent (LD-style): brief beat lift, never full-time white.
        # Keep white accents subtle so base color remains dominant.
        accent = 0.0
        if self.audio_features.bass > 0.72:
            accent += 0.03
        if self.level_energy() > 0.82:
            accent += 0.03
        if beat_number % 4 == 0 and self.level_energy() > 0.7:
            accent += 0.02
        self._white_accent_level = max(self._white_accent_level, min(0.08, accent))

        # Update bars counter
        if beat_number % 4 == 0:
            self.decision.bars_in_state += 1
            self.audio_state.bars_elapsed += 1

    def update(self, delta_time: float = None):
        """
        Update all effect layers and generate DMX output.

        Args:
            delta_time: Time since last update (auto-calculated if None)
        """
        current_time = time.monotonic()
        if delta_time is None:
            # Bounded so a stalled loop resumes where it was instead of jumping
            # every effect phase forward by the length of the stall.
            delta_time = min(max(current_time - self.last_update, 0.0), self.MAX_FRAME_DELTA)
        elif not (0.0 <= delta_time < float("inf")):
            # One NaN step made self.time NaN for the rest of the night.
            delta_time = 0.0
        self.last_update = current_time
        self.time += delta_time
        self._begin_strobe_frame()
        self._beat_clock_advance(delta_time)
        # Every renderer, not only the rebuild path, has to stop following a
        # feed that is no longer arriving.
        self._audio_loss_check()
        self._settle_if_audio_lost(delta_time)
        # #76: the published show-state tier's memory moves every frame, read or not
        # (after the settle above, which moves the level it reads). Readers only read.
        self.showstate_tier.advance(self.show_energy())
        self._idle_look_step(delta_time)

        # Update decision engine - genre-aware mode when pro lighting is active
        if self.config.auto_mode and self._pro_lighting_enabled:
            # Sync genre and section from pro lighting modules to decision engine
            self.decision.set_genre(self.genre_manager.current_genre.value)
            self.decision.set_section(self.section_manager.current_section.value)
            self.decision.update(self.audio_state, delta_time)
            selection = self.decision.get_selection()
            self._apply_selection(selection)

            # Transition flash/blackout effects are only for reactive mode.
            if self.config.movement_music_reactive:
                self._trigger_pro_effects_from_decision()
        elif self.config.auto_mode:
            self.decision.update(self.audio_state, delta_time)
            selection = self.decision.get_selection()
            self._apply_selection(selection)

        # Apply section/genre cue templates before layer engines update.
        self._apply_section_template()

        # Sync BPM to movement engine for beat-locked patterns
        self.movement.params.bpm = self.config.bpm

        # Update all layers
        self.movement.update(delta_time)
        self.dimmer.update(delta_time)
        self.strobe.update(delta_time)
        self.color.update(delta_time)

        # Clean-slate runtime path: one renderer only, avoids conflicting overlays.
        # Respect auto/manual mode so manual controls still work when auto is disabled.
        if self.config.auto_mode and self._rebuild_busker_enabled:
            if not self._audio_lost:
                # With no audio arriving the section would be decided on stale
                # analysis; it holds where it was instead.
                self._rebuild_update_intent(delta_time)
            # D12b: set by this frame's render only; an early return leaves no stale phrase start.
            self._palette_phrase_start = False
            self._update_fixtures_rebuild(delta_time)
            self._apply_ambient_hold(delta_time)
            self._apply_idle_look(delta_time)
            self._apply_group_dimmers(auto_allowed=True)
            # #62: the frame's final intensity, so the dip's release can follow the look.
            self._drop_dip_observe_rig(delta_time)
            # D10: last, on the frame's final intensity: heads waiting for a
            # dark moment move now if they are dark. Positions and colours only.
            self._apply_move_in_black()
            # D12b: gobo wheels change only on a dark frame or a phrase start.
            self._apply_gobo_palettes()
            self._emit_dmx()
            return

        # Update pro lighting modules
        if self._pro_lighting_enabled:
            self.genre_manager.update(delta_time)
            self.section_manager.update(
                delta_time,
                energy=self.audio_features.energy,
                is_beat=self.audio_features.is_beat,
            )
            movement_bpm = self.config.bpm if self.config.movement_music_reactive else self._smoothed_movement_bpm
            self.pro_movement.set_bpm(movement_bpm)

            if self.config.movement_music_reactive:
                section_key = self.section_manager.current_section.value
                active_look = self._beam_look_scheduler.select_look(
                    section=section_key,
                    energy=self.audio_features.energy,
                    bpm=self.config.bpm,
                    bars_elapsed=self.audio_state.bars_elapsed,
                )
                self._active_beam_look = active_look
                self._beam_scene_machine.request_transition(active_look.pattern)
                scene_output = self._beam_scene_machine.update(delta_time)
                params = self._build_pattern_params(
                    scene_output.active_pattern,
                    symmetry_mode=active_look.symmetry,
                    focus_anchor=self._beam_focus_anchors[active_look.focus_anchor_name],
                    amplitude_scale=scene_output.amplitude_scale * active_look.speed_multiplier,
                )
                self.pro_movement.set_pattern(
                    params.pattern,
                    beat_divisor=max(0.125, params.beat_divisor * active_look.speed_multiplier),
                    pan_amplitude=params.pan_amplitude,
                    tilt_amplitude=params.tilt_amplitude,
                    phase_spread=params.phase_spread,
                    grouping=params.grouping,
                    smoothing=params.smoothing,
                    snap_positions=list(params.snap_positions),
                )
                self._apply_beam_look_effects(active_look)
            else:
                # Strict BPM-clocked symmetry presets; no audio-energy/section movement selection.
                self._update_busker_section_intent(delta_time)
                self._apply_clocked_symmetric_preset()
                chase_intensity = self._compute_clocked_chase_intensity()
                self._apply_clocked_chase_pattern(
                    chase_intensity=chase_intensity
                )
                # Keep non-reactive busking clean: no lingering build modulation.
                self.pro_effects.build.stop()
                self._apply_non_reactive_strobe(chase_intensity=chase_intensity)
                active_look = self._select_clocked_symmetric_look()
                self._active_beam_look = active_look
            self.pro_movement.update(delta_time)
            pro_effects_bpm = self.config.bpm if self.config.movement_music_reactive else self._smoothed_movement_bpm
            self.pro_effects.set_bpm(pro_effects_bpm)
            self.pro_effects.update(delta_time)

            # Auto-detect section from audio if no external section data.
            # Section data can still drive dimmer/effect dynamics while movement stays clocked.
            beat_number = int(getattr(self.audio_state, "beat_number", 0) or 0)
            bars_elapsed = int(getattr(self.audio_state, "bars_elapsed", 0) or 0)
            detected = self.section_manager.detect_section_from_energy(
                self.audio_features.energy,
                self.audio_features.bass,
                getattr(self.audio_state, 'spectral_flux', 0.0),
                is_beat=bool(self.audio_features.is_beat),
                beat_number=beat_number,
                bars_elapsed=bars_elapsed,
                is_downbeat_event=bool(self.audio_features.is_beat and beat_number > 0 and beat_number % 4 == 1),
                programme_level=self._programme_level,
                now=float(self.time),
            )

            # Fallback structure detector for purely reactive mode:
            # if auto/ML structure is weak, still catch drops and avoid lingering "unknown".
            from ..lighting.section_manager import SongSection
            spectral_flux = float(getattr(self.audio_state, "spectral_flux", 0.0) or 0.0)
            strong_impact = (
                self.audio_features.energy > 0.56
                and self.audio_features.bass > 0.62
                and (self.audio_features.is_beat or spectral_flux > 0.05)
            )
            if strong_impact:
                self._drop_candidate_frames += 1
            else:
                self._drop_candidate_frames = max(0, self._drop_candidate_frames - 1)

            if (
                detected is None
                and self._drop_candidate_frames >= 2
                and (self.time - self._last_forced_drop_time) > 3.0
            ):
                detected = SongSection.DROP
                self._last_forced_drop_time = self.time
                self._drop_candidate_frames = 0

            if detected is None and self.section_manager.current_section == SongSection.UNKNOWN:
                if self.audio_features.energy > 0.66:
                    detected = SongSection.CHORUS
                elif self.audio_features.energy > 0.35:
                    detected = SongSection.VERSE
                elif self.audio_features.energy < 0.22:
                    detected = SongSection.BREAKDOWN

            # Direct impact detector for reactive drop triggering (beat + bass/energy onset).
            spectral_flux = float(getattr(self.audio_state, "spectral_flux", 0.0) or 0.0)
            energy_delta = float(self.audio_features.energy - self._prev_energy)
            bass_delta = float(self.audio_features.bass - self._prev_bass)
            direct_impact_drop = (
                bool(self.audio_features.is_beat)
                and self.audio_features.energy > 0.48
                and self.audio_features.bass > 0.56
                and (energy_delta > 0.06 or bass_delta > 0.08 or spectral_flux > 0.05)
            )
            if (
                direct_impact_drop
                and (self.time - self._last_forced_drop_time) > 2.5
                and self.section_manager.current_section.value != "drop"
            ):
                detected = SongSection.DROP
                self._last_forced_drop_time = self.time
                self._drop_candidate_frames = 0

            if detected is not None:
                current_section = self.section_manager.current_section
                # Keep drop look alive long enough to read visually before auto-demotion.
                if (
                    current_section.value == "drop"
                    and detected.value != "drop"
                    and (time.time() - self.section_manager._section_start_time) < 2.0
                ):
                    detected = None
            if detected is not None:
                self.section_manager.trigger_section(
                    detected,
                    immediate=detected.value in {"drop", "buildup", "breakdown"},
                )

            self._prev_energy = float(self.audio_features.energy)
            self._prev_bass = float(self.audio_features.bass)

            # Sync section and genre to decision engine
            self.decision.set_genre(self.genre_manager.current_genre.value)
            self.decision.set_section(self.section_manager.current_section.value)

        # Update drop sequence if active
        if self.drop_sequence.is_active():
            self.drop_sequence.update()

        # Generate DMX frame
        self._update_fixtures(delta_time)
        self._apply_idle_look(delta_time)
        self._apply_group_dimmers()

        # Output DMX
        self._emit_dmx()

    def _apply_beam_look_effects(self, active_look):
        """Apply scheduler-selected look parameters as a coordinated bundle."""
        self._current_section_intensity_scale = max(0.05, min(1.25, active_look.intensity_scale))

        from ..lighting.pro_effects import ProStrobeMode

        strobe_map = {
            "off": ProStrobeMode.OFF,
            "beat_locked": ProStrobeMode.BEAT_LOCKED,
            "continuous": ProStrobeMode.CONTINUOUS,
            "burst": ProStrobeMode.BURST,
        }
        self.pro_effects.strobe.set_mode(
            strobe_map.get(active_look.strobe_mode, ProStrobeMode.OFF),
            frequency=max(0.1, active_look.strobe_frequency_hz),
            intensity=max(0.0, min(1.0, active_look.strobe_intensity)),
        )

    def _resolve_section_genre(self) -> Tuple[str, str]:
        """Resolve current section/genre for template selection."""
        section = "unknown"
        genre = "edm"
        try:
            if self._pro_lighting_enabled:
                section = self.section_manager.current_section.value
                genre = self.genre_manager.current_genre.value
            else:
                section = self.decision.state.value
                genre = getattr(self.decision, "_genre", "edm")
        except Exception:
            pass
        return section, genre

    def _apply_section_template(self):
        """Apply genre+section templates with song-home tracking."""
        if not self._section_templates_enabled:
            return

        section, genre = self._resolve_section_genre()
        template = get_section_template(genre, section)

        # Song "home" look: first intro/verse template anchors the song identity.
        if self._song_home_template is None and section in ("intro", "verse"):
            self._song_home_section = section
            self._song_home_template = template

        # Outro returns toward home identity before fade-out if available.
        if section == "outro" and self._song_home_template is not None:
            template = type(template)(
                movement_preset=self._song_home_template.movement_preset,
                dimmer_preset=template.dimmer_preset,
                strobe_preset="off",
                base_intensity_scale=min(template.base_intensity_scale, 0.45),
                blackout_policy=template.blackout_policy,
                enable_mib=template.enable_mib,
            )

        key = f"{genre}:{section}:{template.movement_preset}:{template.dimmer_preset}:{template.strobe_preset}"
        self._current_section_intensity_scale = max(0.0, min(1.25, template.base_intensity_scale))
        self.config.mib_enabled = bool(template.enable_mib)
        if key == self._current_section_template_key:
            return
        self._current_section_template_key = key

        if (
            self.config.movement_enabled
            and self.config.movement_music_reactive
            and template.movement_preset in MOVEMENT_PRESETS
        ):
            self._take_preset(self.movement, "movement", MOVEMENT_PRESETS, template.movement_preset)

        if self.config.dimmer_enabled and template.dimmer_preset in DIMMER_PRESETS:
            self._take_preset(self.dimmer, "dimmer", DIMMER_PRESETS, template.dimmer_preset)

        if self.config.strobe_enabled:
            strobe_map = {
                "off": None,
                "beat_lock": "beat_flash",
                "drop_burst": "drop_burst",
            }
            strobe_key = strobe_map.get(template.strobe_preset, template.strobe_preset)
            if strobe_key is None:
                self.strobe.stop()
            elif strobe_key in STROBE_PRESETS:
                self._take_preset(self.strobe, "strobe", STROBE_PRESETS, strobe_key)

    def _take_preset(self, layer, kind: str, table: dict, name: str) -> None:
        """Give a layer its own copy of a named preset.

        The preset tables are module-level and the layers change their params in
        place (tempo every frame, a strobe switching itself off, a static look),
        so handing out the shared object rewrote the preset for the rest of the
        process: after a few minutes "circle_slow" no longer moved. The copy is
        only remade when the selection changes, so in-place state a layer keeps
        for itself (a finished burst staying off) still holds frame to frame.
        """
        held = self._held_presets.get(kind)
        if held is not None and held[0] == name and layer.params is held[1]:
            return
        params = copy.deepcopy(table[name])
        layer.params = params
        self._held_presets[kind] = (name, params)

    def _apply_mib_transition(self, fixture: Fixture, desired_dimmer: float) -> float:
        """Per-fixture move-in-black state machine for large pan/tilt moves."""
        # In strict non-reactive busking mode we prioritize visible output over travel blackouts.
        if not self.config.movement_music_reactive:
            return desired_dimmer
        if not self.config.mib_enabled:
            return desired_dimmer

        fid = fixture.id
        state = self._mib_states.get(fid)
        if state is None:
            state = {
                "active": False,
                "end_time": 0.0,
                "last_pan": float(fixture.pan),
                "last_tilt": float(fixture.tilt),
            }

        pan = float(fixture.pan)
        tilt = float(fixture.tilt)
        delta = abs(pan - state["last_pan"]) + abs(tilt - state["last_tilt"])

        if (not state["active"]) and delta >= float(self.config.mib_pan_tilt_threshold):
            state["active"] = True
            state["end_time"] = self.time + max(0.05, self.config.mib_transition_ms / 1000.0)

        if state["active"]:
            if self.time < state["end_time"]:
                desired_dimmer = min(float(desired_dimmer), 0.02)
            else:
                state["active"] = False

        state["last_pan"] = pan
        state["last_tilt"] = tilt
        self._mib_states[fid] = state
        return desired_dimmer

    def _apply_selection(self, selection: EffectSelection):
        """Apply decision engine selection to effect layers."""
        # Movement
        if self.config.movement_enabled and self.config.movement_music_reactive:
            if selection.use_static_look:
                self.movement.set_pattern(
                    MovementType.NONE,
                    base_look=selection.static_look
                )
            elif selection.movement_preset in MOVEMENT_PRESETS:
                self._take_preset(self.movement, "movement", MOVEMENT_PRESETS, selection.movement_preset)
            else:
                self.movement.params.pattern = selection.movement
        elif self.config.movement_enabled:
            # Keep base movement parked at home; pro movement layer handles symmetric motion.
            self.movement.set_pattern(MovementType.NONE, base_look=StaticLook.ALL_CENTER)

        # Dimmer
        if self.config.dimmer_enabled:
            if selection.dimmer_preset in DIMMER_PRESETS:
                self._take_preset(self.dimmer, "dimmer", DIMMER_PRESETS, selection.dimmer_preset)
            else:
                self.dimmer.params.effect_type = selection.dimmer

            if selection.beat_pattern:
                self.dimmer.params.beat_pattern = list(selection.beat_pattern)

        # Strobe
        if self.config.strobe_enabled:
            if selection.strobe_on_drop:
                # The legacy drop strobe sequence only. `trigger_drop_strobe` is
                # the operator's Drop: it also holds the autopilot in a drop
                # section for 8 s, which from here put a drop on the decision
                # engine's own guess, past the section detector and the
                # level-jump veto, and only when the input level let its build
                # test pass (backlog #61). The detector names the drops.
                self.drop_sequence.trigger_drop()
            elif selection.strobe_preset in STROBE_PRESETS:
                self._take_preset(self.strobe, "strobe", STROBE_PRESETS, selection.strobe_preset)
            else:
                self.strobe.params.mode = selection.strobe

    def _trigger_pro_effects_from_decision(self):
        """Trigger pro effects when the decision engine detects state transitions."""
        current_state = self.decision.state
        previous_state = self.decision.previous_state

        # Only trigger on actual transitions
        if current_state == previous_state:
            return

        from ..lighting.pro_effects import ProStrobeMode

        if current_state == LightingState.PEAK:
            # Drop detected - trigger full drop sequence (flash-blackout-flash + burst)
            self.pro_effects.trigger_drop()
            # Scale build-up intensity variation for anti-fatigue
            intensity_scale = self.decision.get_dynamic_intensity_scale()
            self.decision.track_intensity(intensity_scale)

        elif current_state == LightingState.BUILDUP:
            # Build-up - trigger progressive build effect and movement speed ramp
            self.pro_effects.build.trigger(duration_beats=16.0, curve="quadratic")
            self.pro_effects.strobe.stop()
            # Accelerate movement during buildup (quarter speed -> double speed)
            buildup_secs = 16.0 * 60.0 / max(60, self.config.bpm)
            self.pro_movement.start_speed_ramp(
                duration=buildup_secs, start_mult=0.25, end_mult=2.0
            )

        elif current_state == LightingState.BREAKDOWN:
            # Breakdown - clean transition via momentary blackout, kill strobe, stop builds
            self.pro_effects.trigger_section_blackout(duration=0.3)
            self.pro_effects.strobe.stop()
            self.pro_effects.build.stop()
            self.pro_movement.stop_speed_ramp()

        elif current_state == LightingState.OUTRO:
            # Outro - stop all pro effects
            self.pro_effects.blackout()

    def _build_fixture_phase_offsets(self, fixtures: List[Fixture]) -> Dict[str, Tuple[float, float]]:
        """Build coordinated per-fixture phase offsets for motion and effect layers."""
        total = len(fixtures)
        if total <= 0:
            return {}

        mover_indices = [i for i, fx in enumerate(fixtures) if getattr(fx, "fixture_type", "mover") == "mover"]
        if not mover_indices:
            mover_indices = list(range(total))

        movers = [fixtures[i] for i in mover_indices]
        mover_count = len(movers)
        if mover_count <= 0:
            return {}

        phase_map: Dict[str, Tuple[float, float]] = {}
        quad_template = (0.0, 0.25, 0.5, 0.75)

        center_x = sum(fx.x for fx in movers) / mover_count
        left = [fx for fx in movers if fx.x < center_x]
        right = [fx for fx in movers if fx.x >= center_x]
        left_sorted = sorted(left, key=lambda fx: abs(fx.x - center_x))
        right_sorted = sorted(right, key=lambda fx: abs(fx.x - center_x))
        left_rank = {fx.id: idx for idx, fx in enumerate(left_sorted)}
        right_rank = {fx.id: idx for idx, fx in enumerate(right_sorted)}
        side_size = max(1, max(len(left_sorted), len(right_sorted)))

        leader = min(movers, key=lambda fx: (abs(fx.x - center_x), fx.id))
        follower_sorted = sorted(movers, key=lambda fx: (abs(fx.x - leader.x), fx.id))
        follower_rank = {fx.id: idx for idx, fx in enumerate(follower_sorted)}

        for local_idx, fx in enumerate(movers):
            base_phase = local_idx / mover_count

            if fx.id in left_rank:
                rank = left_rank[fx.id]
                mirror_phase = (rank / side_size) * 0.5
            else:
                rank = right_rank.get(fx.id, 0)
                mirrored_rank = max(0, side_size - 1 - rank)
                mirror_phase = (mirrored_rank / side_size) * 0.5 + 0.5

            template_phase = quad_template[local_idx % 4]
            odd_even_phase = 0.25 if local_idx % 2 else 0.0
            motion_phase = (0.35 * base_phase + 0.35 * mirror_phase + 0.30 * template_phase + odd_even_phase) % 1.0

            if self._leader_follower_enabled:
                motion_phase = (motion_phase + follower_rank[fx.id] * self._leader_follower_delay) % 1.0

            effect_phase = (motion_phase + 0.125 + template_phase * 0.5 + (0.125 if local_idx % 2 else 0.0)) % 1.0
            phase_map[fx.id] = (motion_phase, effect_phase)

        for i, fx in enumerate(fixtures):
            if fx.id not in phase_map:
                base = i / total
                phase_map[fx.id] = (base, (base + 0.125) % 1.0)

        return phase_map

    def _update_fixtures(self, delta_time: float):
        """Update all fixture values from effect layers."""
        all_fixtures = self.fixtures.get_fixtures_in_group("all")
        total = len(all_fixtures)
        phase_offsets = self._build_fixture_phase_offsets(all_fixtures)
        linear_chase_level_by_id: Dict[str, float] = {}

        # Build an explicit linear chase map (full ON/OFF alternating) for non-reactive mode.
        if (
            self._pro_lighting_enabled
            and (not self.config.movement_music_reactive)
            and self._clocked_chase_last_intensity > 0.01
        ):
            chase_idx = self._clocked_chase_active_index if self._clocked_chase_active_index >= 0 else 0
            _, speed_name, _, _, _ = self._clocked_chase_cycle[chase_idx]
            steps_per_beat = {
                "whole": 0.5,   # advance every 2 beats
                "half": 1.0,    # advance every beat
                "quarter": 2.0, # advance every 1/2 beat
                "eighth": 4.0,  # advance every 1/4 beat
            }.get(speed_name, 1.0)
            step = int(
                math.floor(
                    self.time * (max(60.0, min(200.0, float(self._smoothed_movement_bpm))) / 60.0) * steps_per_beat
                )
            )

            mover_like_types = {"mover", "moving_head", "beam", "spot"}
            rows: Dict[float, List[Fixture]] = {}
            for fixture in all_fixtures:
                ftype = str(getattr(fixture, "fixture_type", "") or "").lower()
                if ftype in mover_like_types:
                    row_key = round(float(getattr(fixture, "z", 0.0)), 2)
                    rows.setdefault(row_key, []).append(fixture)

            sorted_row_keys = sorted(rows.keys())
            for row_idx, row_key in enumerate(sorted_row_keys):
                row_fixtures = rows[row_key]
                ordered = sorted(
                    row_fixtures,
                    key=lambda f: (float(getattr(f, "x", 0.0)), str(getattr(f, "id", ""))),
                )
                row_len = len(ordered)
                if row_len == 0:
                    continue

                # True traveling chase head by fixture ID order (MA-style linear chase).
                # Alternate row direction for mirrored looks across the two trusses.
                if row_idx % 2 == 0:
                    head_idx = step % row_len
                else:
                    head_idx = (row_len - 1 - (step % row_len)) % row_len

                head_fixture = ordered[head_idx]
                linear_chase_level_by_id[head_fixture.id] = 1.0

        # =====================================================================
        # TRAINING MODE: LFO Engine takes priority for manual control
        # =====================================================================
        lfo_outputs = {}
        if self._lfo_engine:
            # Sync BPM to LFO engine
            self._lfo_engine.set_master_bpm(self.config.bpm)
            # Ensure fixture count matches
            if self._lfo_engine.fixture_count != total:
                self._lfo_engine.set_fixture_count(total)
            # Get LFO outputs for all fixtures
            lfo_outputs = self._lfo_engine.update()

        section, _ = self._resolve_section_genre()
        self._strobe_frame_armed = self.strobe_armed()
        if self._strobe_frame_armed and self.strobe.is_active():
            # D8: the manual strobe's rates are held to the cap where they are
            # kept, so its dimmer strobe runs no faster than a shutter may.
            limit = self.strobe_max_hz()
            params = self.strobe.params
            for name in ("frequency", "burst_frequency"):
                try:
                    if float(getattr(params, name)) > limit:
                        setattr(params, name, limit)
                except (TypeError, ValueError):
                    setattr(params, name, 0.0)
        for i, fixture in enumerate(all_fixtures):
            strobe_white_override = False
            motion_phase_offset, effect_phase_offset = phase_offsets.get(
                fixture.id, (i / max(1, total), i / max(1, total))
            )

            # Check if LFO has output for this fixture
            lfo_vals = lfo_outputs.get(i, {})
            has_lfo_control = bool(lfo_vals)

            if has_lfo_control:
                # LFO CONTROL MODE (training) - LFO values take priority
                if 'dimmer' in lfo_vals:
                    fixture.dimmer = max(0, min(1, lfo_vals['dimmer']))
                else:
                    fixture.dimmer = 1.0  # Default full brightness

                if 'pan' in lfo_vals:
                    # Internal pan/tilt units are degrees, not DMX bytes.
                    fixture.pan = max(-270.0, min(270.0, float(lfo_vals['pan']) * 270.0))
                if 'tilt' in lfo_vals:
                    fixture.tilt = max(-135.0, min(135.0, float(lfo_vals['tilt']) * 135.0))

                if 'red' in lfo_vals:
                    fixture.red = max(0, min(1, lfo_vals['red']))
                if 'green' in lfo_vals:
                    fixture.green = max(0, min(1, lfo_vals['green']))
                if 'blue' in lfo_vals:
                    fixture.blue = max(0, min(1, lfo_vals['blue']))

                # If no color from LFO, keep current or default to white
                if 'red' not in lfo_vals and 'green' not in lfo_vals and 'blue' not in lfo_vals:
                    if fixture.red == 0 and fixture.green == 0 and fixture.blue == 0:
                        fixture.red = 1.0
                        fixture.green = 1.0
                        fixture.blue = 1.0

            else:
                # FALLBACK MODE - use old layer system or defaults
                # Check if in training mode (all layers disabled) - set defaults
                training_mode = not (self.config.movement_enabled or
                                     self.config.dimmer_enabled or
                                     self.config.strobe_enabled)

                if training_mode:
                    # Training mode with no LFO active - show fixtures at defaults
                    fixture.dimmer = 1.0
                    fixture.pan = 0.0
                    fixture.tilt = 0.0
                    # Keep existing color or set to white
                    if fixture.red == 0 and fixture.green == 0 and fixture.blue == 0:
                        fixture.red = 1.0
                        fixture.green = 1.0
                        fixture.blue = 1.0
                else:
                    # Layer 1: Base intensity driven purely by audio energy
                    # (backlog #63: the send-corrected level, not the input gain)
                    base_intensity = self.level_energy()

                    # Layer 2: Movement (pan/tilt)
                    if self.config.movement_enabled:
                        pan, tilt = self.movement.get_position(
                            fixture.id,
                            fixture.x, fixture.y, fixture.z,
                            i, motion_phase_offset
                        )
                        fixture.pan = pan
                        fixture.tilt = tilt

                    # Layer 3: Dimmer effect
                    dimmer_multiplier = 1.0
                    if self.config.dimmer_enabled:
                        dimmer_multiplier = self.dimmer.get_intensity(
                            fixture.id, i, effect_phase_offset,
                            energy=self.level_energy()
                        )

                    # Layer 4: Strobe
                    strobe_value = 0.0
                    if self._strobe_frame_armed and self.strobe.is_active():
                        # D8: a steady rate goes to the fixture's own shutter
                        # where it has one that can run it; everything else
                        # (and every fixture without) is a dimmer strobe.
                        steady_hz = self.strobe.steady_rate_hz()
                        if steady_hz and self._drive_strobe(fixture, steady_hz):
                            strobe_value = max(0.0, min(1.0, float(self.strobe.params.strobe_intensity)))
                        else:
                            strobe_value = self.strobe.get_strobe_value(
                                fixture.id, i, total, effect_phase_offset
                            )
                            if not steady_hz:
                                self._note_dimmer_strobe(self.strobe.params.frequency)

                    # Combine layers for final intensity
                    if strobe_value > 0:
                        fixture.dimmer = strobe_value * base_intensity
                    else:
                        fixture.dimmer = base_intensity * dimmer_multiplier

                    # Color from audio (using locked palette)
                    if self.config.color_enabled:
                        color = self.color.get_color(
                            self.audio_features, i, effect_phase_offset
                        )
                        fixture.red = color.r
                        fixture.green = color.g
                        fixture.blue = color.b

                    # === Professional Lighting Layers ===
                    if self._pro_lighting_enabled:
                        # Section intensity modulation
                        section_intensity = self.section_manager.get_intensity()
                        fixture.dimmer *= section_intensity

                        # Pro movement (adds to existing movement)
                        if self.config.movement_enabled:
                            profile = get_capability_profile_for_fixture(
                                getattr(fixture, "fixture_type", None)
                            )
                            pan_off, tilt_off = self.pro_movement.get_position(
                                fixture.id,
                                i,
                                total,
                                fixture.x,
                                fixture.y,
                                fixture.z,
                                role=profile.role,
                                movement_speed_class=profile.movement_speed_class,
                            )
                            # Movement can run in strict BPM-clock mode (non-reactive),
                            # while dimmer/color continue reacting to music.
                            if self.config.movement_music_reactive:
                                move_energy = self.section_manager.get_movement_energy()
                                if self._ml_emotion_mapping is not None:
                                    ml_move = self._ml_emotion_mapping.get("movement_speed", 0.5)
                                    move_energy *= 0.5 + ml_move  # 0.5x-1.5x range
                            else:
                                move_energy = 1.0
                            pan_off *= move_energy
                            tilt_off *= move_energy
                            # Beat-hit bumps are only for reactive movement mode.
                            if self.config.movement_music_reactive:
                                bump_pan, bump_tilt = self.pro_movement.get_bump_offset()
                                pan_off += bump_pan
                                tilt_off += bump_tilt
                            # Apply as degree offsets (internal units are degrees).
                            fixture.pan = max(-270.0, min(270.0, float(fixture.pan) + float(pan_off)))
                            fixture.tilt = max(-135.0, min(135.0, float(fixture.tilt) + float(tilt_off)))

                        # Pro movement chase dimmer (chases control brightness too)
                        if self.config.movement_music_reactive:
                            chase_dim = self.pro_movement.get_chase_intensity(i, total)
                            if chase_dim < 1.0:
                                fixture.dimmer *= chase_dim  # Allow full blackout for non-active chase fixtures

                        # Pro strobe overlay
                        if self._strobe_frame_armed and self.section_manager.is_strobe_allowed():
                            pro_strobe = self.pro_effects.strobe.get_value(i, total, effect_phase_offset)
                            if pro_strobe > 0:
                                fixture.dimmer = max(fixture.dimmer, pro_strobe)
                                # Defer hard white override until end of pipeline so no later layer repaints it.
                                strobe_white_override = True

                        # Pro color wash overlay
                        wash_color = self.pro_effects.wash.get_color(i, total)
                        if wash_color and self.pro_effects.wash._colors:
                            # Blend wash color with current color
                            sat = self.section_manager.get_color_saturation()
                            fixture.red = fixture.red * (1 - sat * 0.3) + wash_color.r * sat * 0.3
                            fixture.green = fixture.green * (1 - sat * 0.3) + wash_color.g * sat * 0.3
                            fixture.blue = fixture.blue * (1 - sat * 0.3) + wash_color.b * sat * 0.3

                        # Pro chase intensity overlay
                        chase_val = self.pro_effects.chase.get_intensity(i, total)
                        if (
                            (not self.config.movement_music_reactive)
                            and self._clocked_chase_last_intensity > 0.01
                        ):
                            # Explicit linear chase: active head ON, others stay dark
                            if linear_chase_level_by_id.get(fixture.id, 0.0) >= 0.5:
                                fixture.dimmer = max(
                                    fixture.dimmer,
                                    1.0 * self._get_chase_bump_level()
                                )
                        elif chase_val > 0:
                            fixture.dimmer = max(fixture.dimmer, chase_val * section_intensity)

                        # Build-up effect modulation
                        if self.pro_effects.build.is_active:
                            fixture.dimmer *= self.pro_effects.build.get_intensity_multiplier()
                            # Fixture reveal mask (progressive center-out reveal)
                            reveal = self.pro_effects.build.get_fixture_reveal_mask(i, total)
                            fixture.dimmer *= reveal
                            desat = self.pro_effects.build.get_color_desaturation()
                            if desat > 0:
                                avg = (fixture.red + fixture.green + fixture.blue) / 3.0
                                fixture.red = fixture.red + (avg - fixture.red) * desat
                                fixture.green = fixture.green + (avg - fixture.green) * desat
                                fixture.blue = fixture.blue + (avg - fixture.blue) * desat

                        # MERT emotion modulation (when ML pipeline is active)
                        if self._ml_emotion_mapping is not None:
                            em = self._ml_emotion_mapping
                            # base_intensity modulates overall dimmer (no additive floor)
                            fixture.dimmer *= em.get("base_intensity", 1.0)
                            # color_saturation deepens or lightens colors
                            ml_sat = em.get("color_saturation", 0.7)
                            if ml_sat < 0.5:
                                # Desaturate toward white
                                desat_amount = (0.5 - ml_sat) * 0.4
                                avg = (fixture.red + fixture.green + fixture.blue) / 3.0
                                fixture.red += (avg - fixture.red) * desat_amount
                                fixture.green += (avg - fixture.green) * desat_amount
                                fixture.blue += (avg - fixture.blue) * desat_amount
                            # pulse_depth modulates beat response depth
                            # (applied via section beat_reactivity scaling already)

                        # Blackout/flash sequence override
                        blackout_val = self.pro_effects.get_blackout_override()
                        if blackout_val is not None and self.config.movement_music_reactive:
                            if blackout_val == 0.0:
                                # Blackout - all dark
                                fixture.dimmer = 0.0
                            else:
                                # Flash - full white
                                fixture.dimmer = 1.0
                                fixture.red = 1.0
                                fixture.green = 1.0
                                fixture.blue = 1.0

                        # Key lighting final pass (ensure performers always visible)
                        # In non-reactive chase mode, do not flatten chase with key-light floors.
                        if not (
                            (not self.config.movement_music_reactive)
                            and self._clocked_chase_last_intensity > 0.01
                        ):
                            key_override = self.key_lighting.get_key_light_override(
                                fixture.id, fixture.dimmer,
                                fixture.red, fixture.green, fixture.blue,
                            )
                            if key_override is not None:
                                fixture.dimmer = key_override["dimmer"]
                                fixture.red = key_override["r"]
                                fixture.green = key_override["g"]
                                fixture.blue = key_override["b"]

                    # Song-level palette lock with section-level narrative variants
                    if self.config.color_enabled:
                        self._apply_palette_narrative_to_fixture(fixture, i, section)
                        if self._white_accent_level > 0.0 and not self._white_strobe_flash:
                            accent = max(0.0, min(0.2, self._white_accent_level))
                            fixture.red = fixture.red * (1.0 - accent) + accent
                            fixture.green = fixture.green * (1.0 - accent) + accent
                            fixture.blue = fixture.blue * (1.0 - accent) + accent

            # Apply section template intensity scale across all non-training paths
            fixture.dimmer *= self._current_section_intensity_scale

            # Busking brightness: only boost if there's actual audio energy driving the system.
            if self._pro_lighting_enabled and (not self.config.movement_music_reactive):
                if section not in {"breakdown", "bridge", "outro"} and self.level_energy() > 0.05:
                    fixture.dimmer = max(fixture.dimmer, 0.45 * self.level_energy())

            # True backend move-in-black: hide major reposition travel
            if fixture.fixture_type != "bar" and fixture.id and (hasattr(fixture, "pan") and hasattr(fixture, "tilt")):
                fixture.dimmer = self._apply_mib_transition(fixture, float(fixture.dimmer))

            # Dynamic range enforcement (anti-fatigue)
            if self._pro_lighting_enabled:
                if self.config.movement_music_reactive:
                    intensity_scale = self.decision.get_dynamic_intensity_scale()
                    if intensity_scale < 1.0:
                        fixture.dimmer *= intensity_scale
                self.decision.track_intensity(fixture.dimmer)

            # Final master brightness lift for non-reactive busking (except breakdown family).
            # Only apply when audio is present to avoid idle glow.
            if self._pro_lighting_enabled and (not self.config.movement_music_reactive):
                if section not in {"breakdown", "bridge", "outro"} and self.level_energy() > 0.05:
                    fixture.dimmer = min(1.0, fixture.dimmer * 1.9)

            # FINAL pro strobe override: pure bright white must win over all color/dimmer layers.
            if strobe_white_override:
                fixture.dimmer = 1.0
                fixture.red = 1.0
                fixture.green = 1.0
                fixture.blue = 1.0

            # White strobe flash override - full white, full intensity
            if self._strobe_frame_armed and self._white_strobe_flash and self._white_strobe_decay > 0:
                fixture.dimmer = 1.0  # Full brightness
                fixture.red = 1.0    # White
                fixture.green = 1.0
                fixture.blue = 1.0

        # Decay white strobe flash
        if self._white_strobe_decay > 0:
            self._white_strobe_decay -= delta_time
            if self._white_strobe_decay <= 0:
                self._white_strobe_flash = False
                self._white_strobe_decay = 0

        # Keep white accent very short so base song color remains dominant.
        if self._white_accent_level > 0:
            self._white_accent_level = max(0.0, self._white_accent_level - delta_time * 4.0)

        # Build atomic snapshot for concurrent WebSocket readers (BUG-001 fix)
        snapshot = []
        for fixture in all_fixtures:
            snapshot.append({
                'id': fixture.id,
                'dmx_address': int(getattr(fixture, 'dmx_address', 0) or 0),
                'universe': int(getattr(fixture, 'universe', 0) or 0),
                'pan': fixture.pan,
                'tilt': fixture.tilt,
                'dimmer': fixture.dimmer,
                'r': fixture.red,
                'g': fixture.green,
                'b': fixture.blue,
            })
        self._fixture_state_snapshot = snapshot

    def get_fixture_state_snapshot(self) -> List[Dict]:
        """
        Get an atomic snapshot of all fixture states.
        Safe to call from WebSocket handlers concurrently with update().
        """
        return self._fixture_state_snapshot

    def get_pro_lighting_state(self) -> Dict:
        """Get current professional lighting state for API/WebSocket."""
        if not self._pro_lighting_enabled:
            # The live renderer runs a look whether or not the pro modules are on.
            return {
                "enabled": False,
                **self.idle_look_status(),
                "look": self._rebuild_active_pattern,
                "look_movement": self._rebuild_look_movement,
                "look_speed_fit": round(self._rebuild_speed_fit, 3),
            }
        timing_debug = self.decision.get_transition_debug()
        state = {
            "enabled": True,
            "genre": self.genre_manager.current_genre.value,
            "club_style": self._club_style,
            "section": self.section_manager.current_section.value,
            "palette_version": self._palette_version,
            "palette_locked": self._palette_locked,
            "palette": self._current_song_palette.value,
            **self.idle_look_status(),
            "section_intensity": round(self.section_manager.get_intensity(), 3),
            "movement_energy": round(self.section_manager.get_movement_energy(), 3),
            "strobe_allowed": self.section_manager.is_strobe_allowed(),
            "buildup_progress": round(self.section_manager.get_buildup_progress(), 3),
            "pro_movement_pattern": self.pro_movement.params.pattern.value,
            # What the live renderer is actually running: the look library's
            # current look, and the movement performing it.
            "look": self._rebuild_active_pattern,
            "look_movement": self._rebuild_look_movement,
            # Below 1 when the look was slowed to what a head can do at this tempo.
            "look_speed_fit": round(self._rebuild_speed_fit, 3),
            "pro_strobe_active": self.pro_effects.strobe.is_active(),
            "pro_build_active": self.pro_effects.build.is_active,
            "key_lighting_zones": [z.value for z in self.key_lighting.get_active_zones()],
            "strobe_budget_remaining": self.pro_effects.strobe.strobe_budget_remaining,
            "pending_effect": timing_debug["pending_effect"],
            "commit_in_bars": timing_debug["commit_in_bars"],
            "last_commit_bar": timing_debug["last_commit_bar"],
            "pre_cue_active": timing_debug["pre_cue_active"],
            "constraints": {
                "strobe_hz_cap": float(self.config.strobe_hz_cap),
                "strobe_max_duty_cycle": float(self.config.strobe_max_duty_cycle),
                "strobe_burst_max_s": float(self.config.strobe_burst_max_s),
                "strobe_refractory_s": float(self.config.strobe_refractory_s),
                "audience_intensity_cap": float(self.config.audience_intensity_cap),
                "movement_when_bright": bool(self.config.movement_when_bright),
                "accessibility_mode": str(self.config.accessibility_mode),
                "camera_mode": bool(self.config.camera_mode),
                "venue_mode": str(self.config.venue_mode),
            },
        }
        # Include ML emotion data if available
        if self._ml_emotion_mapping is not None:
            state["emotion_mapping"] = self._ml_emotion_mapping
        return state

    def _record_safety_event(
        self,
        event_type: str,
        details: Dict,
        throttle_s: float = 0.0,
        throttle_key: Optional[str] = None,
    ):
        """Append a bounded in-memory safety/audit event log."""
        key = throttle_key or event_type
        now = float(self.time)
        if throttle_s > 0:
            last = self._safety_event_last_time.get(key, -999.0)
            if (now - last) < throttle_s:
                return
            self._safety_event_last_time[key] = now

        self._safety_events.append(
            {
                "time_s": round(now, 3),
                "event_type": str(event_type),
                "details": dict(details or {}),
            }
        )
        if len(self._safety_events) > 300:
            self._safety_events = self._safety_events[-300:]

    def get_safety_events(self, limit: int = 50) -> List[Dict]:
        """Return most recent safety policy/clamp events."""
        n = max(1, min(300, int(limit or 50)))
        return list(self._safety_events[-n:])

    def _commit_strobe_intent(self) -> None:
        """Tell the accent governor that these two fields were set deliberately.

        The governor owns `strobe_enabled` and `audience_intensity_cap` on every
        frame, so a value it happens to have written itself is invisible to it
        when something else writes the same value — an operator switching strobe
        off between accents, or a profile tightening the cap to a number the
        build ramp already produced. Anything that means the change to *last*
        routes through here. Never raises: it sits on the operator's path, and
        a failed hand-off must not take the show down.
        """
        governor = getattr(self, "accent_governor", None)
        if governor is None:
            return
        try:
            governor.set_enabled(bool(self.config.strobe_enabled))
            governor.set_nominal_cap(float(self.config.audience_intensity_cap))
        except Exception:
            pass

    def set_strobe_layer_enabled(self, enabled: bool) -> bool:
        """Operator-level strobe switch. Durable against the accent governor."""
        self.config.strobe_enabled = bool(enabled)
        self._commit_strobe_intent()
        return bool(enabled)

    def set_safety_profile(self, profile: str, camera_mode: Optional[bool] = None, venue_mode: Optional[str] = None) -> Dict:
        """Apply research-pack safety profile presets."""
        p = str(profile or "performance").lower()
        if p in {"no_strobe", "nostrobe", "safe"}:
            self.config.accessibility_mode = "no_strobe"
            self.config.strobe_enabled = False
            self.config.strobe_hz_cap = 2.0
            self.config.strobe_max_duty_cycle = 0.30
            self.config.strobe_burst_max_s = 0.08
            self.config.strobe_refractory_s = 0.30
            self.config.audience_intensity_cap = min(self.config.audience_intensity_cap, 0.85)
        elif p in {"conservative", "broadcast"}:
            self.config.accessibility_mode = "conservative"
            self.config.strobe_enabled = True
            self.config.strobe_hz_cap = 3.0
            self.config.strobe_max_duty_cycle = 0.34
            self.config.strobe_burst_max_s = 0.10
            self.config.strobe_refractory_s = 0.22
            self.config.audience_intensity_cap = min(self.config.audience_intensity_cap, 0.90)
        else:
            self.config.accessibility_mode = "performance"
            self.config.strobe_enabled = True
            self.config.strobe_hz_cap = max(self.config.strobe_hz_cap, 18.0)
            self.config.strobe_max_duty_cycle = max(self.config.strobe_max_duty_cycle, 0.40)
            self.config.strobe_burst_max_s = max(self.config.strobe_burst_max_s, 0.11)
            self.config.strobe_refractory_s = min(self.config.strobe_refractory_s, 0.16)

        if camera_mode is not None:
            self.config.camera_mode = bool(camera_mode)
            if self.config.camera_mode:
                self.config.accessibility_mode = "conservative"
                self.config.strobe_hz_cap = min(self.config.strobe_hz_cap, 3.0)
                self.config.strobe_max_duty_cycle = min(self.config.strobe_max_duty_cycle, 0.34)

        if venue_mode is not None:
            self.config.venue_mode = str(venue_mode).lower()
            if self.config.venue_mode in {"theatre", "broadcast", "corporate"}:
                self.config.audience_intensity_cap = min(self.config.audience_intensity_cap, 0.85)

        self._commit_strobe_intent()

        self._record_safety_event(
            "safety_profile_applied",
            {
                "profile": p,
                "camera_mode": bool(self.config.camera_mode),
                "venue_mode": str(self.config.venue_mode),
                "strobe_enabled": bool(self.config.strobe_enabled),
                "strobe_hz_cap": float(self.config.strobe_hz_cap),
                "audience_intensity_cap": float(self.config.audience_intensity_cap),
            },
        )

        return {
            "accessibility_mode": self.config.accessibility_mode,
            "camera_mode": self.config.camera_mode,
            "venue_mode": self.config.venue_mode,
            "strobe_enabled": self.config.strobe_enabled,
            "strobe_hz_cap": self.config.strobe_hz_cap,
            "strobe_max_duty_cycle": self.config.strobe_max_duty_cycle,
            "audience_intensity_cap": self.config.audience_intensity_cap,
        }

    def clean_stage(self):
        """Research-pack 'clean stage' macro: stop risky FX and return safe readable base."""
        self.clear_operator_section()
        self._rebuild_set_section("verse")
        self._rebuild_drop_until = -999.0
        self._rebuild_snare_strobe_until = -999.0
        self._white_strobe_flash = False
        self._white_strobe_decay = 0.0
        self._white_accent_level = 0.0
        self.config.strobe_enabled = False
        self._commit_strobe_intent()
        self.pro_effects.strobe.stop()
        self.pro_effects.build.stop()
        # ProChase has no stop(); calling it made this safety macro raise before
        # the readable base colour below was ever applied.
        self.pro_effects.chase.set_params(intensity=0.0)
        self._rebuild_base_color = RGB(0.95, 0.95, 0.95)
        self._rebuild_color_hold_until = self.time + 1.0

    # === Manual Controls ===

    def set_movement(
        self,
        pattern: MovementType,
        base_look: StaticLook = StaticLook.ALL_CENTER,
        **kwargs
    ):
        """Manually set movement pattern."""
        self.movement.set_pattern(pattern, base_look, **kwargs)
        self.config.manual_movement = pattern

    def set_static_look(self, look: StaticLook):
        """Set a static look (stops movement)."""
        self.movement.set_pattern(MovementType.NONE, base_look=look)
        self.config.manual_static_look = look

    def set_dimmer_effect(self, effect: DimmerType, **kwargs):
        """Manually set dimmer effect."""
        self.dimmer.set_effect(effect, **kwargs)
        self.config.manual_dimmer = effect

    def set_beat_pattern(self, pattern_name: str):
        """Set beat pattern by name."""
        if pattern_name in BEAT_PATTERNS:
            self.dimmer.params.beat_pattern = BEAT_PATTERNS[pattern_name]
            self.dimmer.params.effect_type = DimmerType.BEAT_SYNC

    def set_strobe(self, mode: StrobeMode, **kwargs):
        """Manually set strobe mode."""
        self.strobe.set_mode(mode, **kwargs)
        self.config.manual_strobe = mode

    def trigger_strobe_burst(self, duration: float = 2.0, frequency: float = 12.0):
        """Trigger a strobe burst."""
        self.strobe.trigger_burst(duration, frequency)

    def trigger_drop_strobe(self):
        """Trigger full drop strobe sequence."""
        self.drop_sequence.trigger_drop()
        # The autopilot renderer never reads drop_sequence, so on its own this
        # did nothing while auto mode ran. Steer the autopilot's section as well;
        # its strobe window stays under the venue's accessibility policy.
        self._force_section("drop", self.OPERATOR_DROP_HOLD_S)

    def trigger_buildup(self, duration: float = 4.0):
        """Trigger build-up sequence."""
        self.drop_sequence.trigger_buildup(duration)
        self.decision.force_state(LightingState.BUILDUP)
        duration = self.drop_sequence.buildup_duration
        self._force_section("buildup", duration, then=("drop", self.OPERATOR_DROP_HOLD_S))

    def clear_operator_section(self) -> None:
        """Hand the section back to the detector."""
        self._operator_section = None
        self._operator_then = None

    def set_color_palette(self, palette: ColorPalette):
        """Set color palette."""
        self.color.set_palette(palette)
        self.config.palette = palette

    def blackout(self):
        """Latch an operator blackout.

        Intensity goes to zero on every fixture and stays there, whatever the
        show is doing, until restore() releases it. Heads keep their position,
        so nothing swings while the room is dark.
        """
        self._blackout_latched = True
        if self._output_stage is not None:
            self._output_stage.blackout()
        self._zero_dimmers()
        self._emit_dmx()

    def restore(self):
        """Release an operator blackout; the show comes back on the next frame."""
        self._blackout_latched = False
        if self._output_stage is not None:
            self._output_stage.restore()

    @property
    def blackout_active(self) -> bool:
        if self._output_stage is not None:
            return self._output_stage.blackout_active
        return self._blackout_latched

    def set_grand_master(self, level: float) -> float:
        """Set the grand master (0-1). Scales intensity only, never position."""
        try:
            value = float(level)
        except (TypeError, ValueError):
            raise ValueError("grand master must be a number between 0 and 1")
        if value != value:  # NaN
            raise ValueError("grand master must be a number between 0 and 1")
        self._grand_master = max(0.0, min(1.0, value))
        if self._output_stage is not None:
            return self._output_stage.set_master(self._grand_master)
        return self._grand_master

    @property
    def grand_master(self) -> float:
        if self._output_stage is not None:
            return self._output_stage.master
        return self._grand_master

    @property
    def output_master(self) -> float:
        """The intensity scale actually applied to the next frame."""
        if self._output_stage is not None:
            return self._output_stage.output_master
        return 0.0 if self._blackout_latched else self._grand_master

    def dimmer_mix_status(self) -> Dict:
        """D7, read only: the layer order, modes and levels, group levels, and
        the masters downstream of them (the stage's grand master and blackout)."""
        stage = self._output_stage
        blackout = bool(stage.blackout_active) if stage is not None else bool(self._blackout_latched)
        try:
            cap = max(0.0, min(1.0, float(self.config.audience_intensity_cap)))
        except (TypeError, ValueError):
            cap = 1.0
        return self.dimmer_mix.status(
            grand_master=self.grand_master, blackout=blackout,
            running_groups=self.group_dimmers.running_groups(), audience_cap=cap,
        )

    def _zero_dimmers(self):
        for fixture in self.fixtures.fixtures.values():
            fixture.dimmer = 0
        self.strobe.stop()

    # === State Control ===

    def set_auto_mode(self, enabled: bool):
        """Enable/disable auto-pilot mode."""
        self.config.auto_mode = enabled

    def force_state(self, state: LightingState):
        """Force a specific lighting state."""
        self.decision.force_state(state)

    def get_state(self) -> LightingState:
        """Get current lighting state."""
        return self.decision.state

    # === Async Loop ===

    async def run(self):
        """Run the effects engine loop."""
        self._run_task = asyncio.current_task()
        self.running = True
        interval = 1.0 / self.config.fps
        loop = asyncio.get_running_loop()
        next_frame = loop.time()
        error_logged = False

        try:
            while self.running:
                try:
                    self.update()
                    error_logged = False
                    # Only a frame that was finished counts. A loop that fails on
                    # every frame is still going round, with the buffers frozen.
                    self._beat_output_stage()
                except Exception:
                    # Keep loop alive in live use; one bad frame should not kill output.
                    # Logged once per failure streak, not 60 times a second.
                    if not error_logged:
                        logger.exception("EffectsEngine update error (suppressing repeats)")
                        error_logged = True
                # Pace against a deadline: sleeping a whole interval after update()
                # added the frame's own cost to every frame and ran below rate.
                next_frame += interval
                delay = next_frame - loop.time()
                if delay < -interval:
                    next_frame = loop.time()
                # Always yield a little: an overloaded frame must not starve the API.
                await asyncio.sleep(max(0.002, delay))
        finally:
            # A cancelled task used to leave running True, so /start did nothing
            # until /stop was called first.
            self.running = False
            if getattr(self, "_run_task", None) is asyncio.current_task():
                self._run_task = None

    def start_loop(self) -> asyncio.Task:
        """Start the engine loop if no live task is already running.

        After a cancelled loop, ``running`` may still be True until ``run``'s
        finally runs. A live-task check, not only the flag, decides whether
        a new task is needed.
        """
        task = getattr(self, "_run_task", None)
        if task is not None and not task.done():
            return task
        self._run_task = asyncio.create_task(self.run())
        return self._run_task

    def stop(self):
        """Stop the effects engine."""
        self.running = False
        # #73: close follow_external's capture adapters (its OSC port, its threads).
        try:
            self.external_source.ensure(False)
        except Exception:
            logger.exception("Could not stop the external colour source")
        # Stopped on purpose is not hung. Without this the watchdog would black
        # out the raw writes, test patterns and fixture tests that follow. The
        # stage refuses if the loop had already gone quiet and the fade begun.
        stand_down = getattr(self._output_stage, "stand_down_watchdog", None)
        if stand_down is not None:
            stand_down()
        # D8: the last frame stays on the wire after a stop, and a shutter
        # left strobing in it would strobe for as long as it stays. Send the
        # same look once more with every shutter open.
        if any(getattr(f, "strobe_hz", 0.0) or getattr(f, "strobe", 0.0)
               for f in self.fixtures.fixtures.values()):
            for fixture in self.fixtures.fixtures.values():
                fixture.strobe_hz = 0.0
                fixture.strobe = 0.0
            self._emit_dmx()
        # Not the operator blackout: stopping must not leave a latch behind
        # that keeps the room dark when the engine is started again.
        self._zero_dimmers()

    # === Presets ===

    def load_preset(self, preset_name: str):
        """Load a combined effect preset."""
        presets = {
            "chill": {
                "movement": ("slow_sweep", {"base_look": StaticLook.FAN_OUT}),
                "dimmer": "breathing",
                "strobe": None,
                "palette": ColorPalette.AMBIENT
            },
            "hype": {
                "movement": ("chase_left_right", {"base_look": StaticLook.X_PATTERN}),
                "dimmer": "beat_kick",
                "strobe": "slow_safe",
                "palette": ColorPalette.EDM
            },
            "drop": {
                "movement": (None, {"base_look": StaticLook.X_PATTERN}),
                "dimmer": "beat_kick",
                "strobe": "drop_burst",
                "palette": ColorPalette.EDM
            },
            "breakdown": {
                "movement": (None, {"base_look": StaticLook.ALL_CENTER}),
                "dimmer": "breathing",
                "strobe": None,
                "palette": ColorPalette.AMBIENT
            }
        }

        if preset_name not in presets:
            return

        preset = presets[preset_name]

        # Movement
        if preset["movement"]:
            move_preset, move_kwargs = preset["movement"]
            if move_preset and move_preset in MOVEMENT_PRESETS:
                self._take_preset(self.movement, "movement", MOVEMENT_PRESETS, move_preset)
            self.movement.params.base_look = move_kwargs.get("base_look", StaticLook.ALL_CENTER)

        # Dimmer
        if preset["dimmer"] and preset["dimmer"] in DIMMER_PRESETS:
            self._take_preset(self.dimmer, "dimmer", DIMMER_PRESETS, preset["dimmer"])

        # Strobe
        if preset["strobe"] and preset["strobe"] in STROBE_PRESETS:
            self._take_preset(self.strobe, "strobe", STROBE_PRESETS, preset["strobe"])
        else:
            self.strobe.stop()

        # Palette
        if preset["palette"]:
            self.color.set_palette(preset["palette"])
