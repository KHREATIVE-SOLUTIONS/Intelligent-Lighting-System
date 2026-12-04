"""D5 energy-aware automatic intensity: the show picks the group dimmer effects from the section and
the energy. A simulated timeline picks slow sines in calm, chases in builds, bumps on drops; the hold
and hysteresis stop flapping; changes land on bar lines; a returning section recalls its choice; off
fixtures read exactly 0; the order is the rig's geometry, not ids; and a frame costs well under 50 ms."""

import math
import time

import pytest

from app.services.effects import dimmer_auto as DA
from app.services.effects.dimmer_auto import (
    AutoDimmer, AutoDimmerDirector, FrameInput, available_orders, tier_for, tier_holds,
)
from app.services.effects.effects_engine import EffectsConfig, EffectsEngine
from app.services.effects.fixture_groups import Fixture, FixtureGroupManager
from app.services.effects.group_dimmer import BeatInput
from app.services.effects.selection_order import ordered_ids

FPS = 60.0
DT = 1.0 / FPS
# The main layer's chase or wave grid anchor on the frame each landing was made.
ANCHORS = {}


def scrambled_rig(n=8):
    """Ids whose number order disagrees with x and with z: f{k} sits at a shuffled place."""
    xs = [3, 7, 0, 5, 1, 6, 2, 4, 9, 8, 11, 10][:n]
    return {f"f{k}": (float(xs[k]), 0.0, float((k * 5) % 3)) for k in range(n)}


def simulate(auto, plan, *, bpm=120.0, bar_offset=0, positions=None, start_beats=0.5, section_lag_beats=0.0):
    """Drive `auto` frame by frame through `plan`: [(bars, section, energy or fn(bar_in_segment))].

    Sections change exactly on bar lines, or `section_lag_beats` after them (a late commit).
    Returns frames [(t, beats, levels, landing)] where landing is the Landing made on that frame.
    """
    positions = positions or scrambled_rig()
    selection = list(positions)
    frames = []
    beats = start_beats
    t = 0.0
    seg_start = 0  # bar index the current segment starts on
    first_bar = int(math.floor((start_beats - bar_offset) / 4.0)) + 1
    seg_start = first_bar
    segments = []
    for bars, section, energy in plan:
        segments.append((seg_start, seg_start + bars, section, energy))
        seg_start += bars
    end_bar = seg_start
    prev_section = plan[0][1]
    while True:
        bars_pos = (beats - bar_offset) / 4.0
        bar = int(math.floor(bars_pos + 1e-9))
        if bar >= end_bar:
            break
        lagged = int(math.floor((beats - section_lag_beats - bar_offset) / 4.0 + 1e-9))
        section, energy = prev_section, None
        for lo, hi, sec, en in segments:
            if lo <= max(lagged, first_bar) < hi:
                section = sec
            if lo <= max(bar, first_bar) < hi:
                energy = en(bar - lo) if callable(en) else en
        prev_section = section
        before = len(auto.director.history)
        beat = BeatInput(audio_beats=beats, bar_offset=bar_offset, bpm=bpm, flash_hz=2.0, rig_size=len(selection))
        levels = auto.render(section, energy, beat, t, selection, positions)
        landing = auto.director.history[-1] if len(auto.director.history) > before else None
        if landing is not None:
            run = auto.fx._groups.get(DA.GROUP)
            clocked = run is not None and (run.chase or run.wave)
            ANCHORS[id(landing)] = clocked.clock.anchor_beat if clocked else None
        frames.append((t, beats, levels, landing))
        t += DT
        beats += DT * bpm / 60.0
    return frames


def landings(frames):
    return [f[3] for f in frames if f[3] is not None]


def main(landing):
    return landing.choice.layers[0][1]


# --- the table on a simulated night ----------------------------------------------------


def night():
    return [
        (8, "verse", 0.55),
        (8, "breakdown", 0.2),
        (8, "buildup", lambda k: 0.45 + 0.06 * k),
        (8, "drop", 0.9),
    ]


def test_a_night_picks_sine_in_calm_odd_even_in_a_mid_verse_chases_in_the_build_and_bumps_on_the_drop():
    auto = AutoDimmer()
    frames = simulate(auto, night())
    by_family = {}
    for landing in landings(frames):
        by_family.setdefault(landing.choice.family, []).append(landing)

    verse = main(by_family["verse"][0])
    assert verse.effect == "odd_even"  # mid energy
    for landing in by_family["calm"]:
        calm = main(landing)
        assert calm.effect == "wave" and calm.shape == "sine"
        assert calm.cycle_beats in (2.0, 4.0) and calm.spread_deg >= 360.0
    # The breakdown settles into the slowest breath once its energy has been calm for a phrase.
    assert main(by_family["calm"][-1]).cycle_beats == 4.0

    build = [main(l) for l in by_family["build"]]
    assert all(s.effect == "chase" for s in build)
    assert [s.speed_beats for s in build] == [0.5, 0.25], "the build speeds up as the energy rises"

    drop = by_family["drop"][0].choice
    effects = {s.effect: s for _, s in drop.layers}
    assert effects["beat_bump"].downbeat_only and effects["chase"].speed_beats == 0.5
    assert {name for name, _ in drop.layers} == {DA.GROUP, DA.ACCENT_GROUP}


@pytest.mark.parametrize("bar_offset", [0, 1, 3])
def test_the_drop_hits_its_first_downbeat_even_inside_the_hold(bar_offset):
    auto = AutoDimmer()
    # The build lands, and the drop comes one bar later: the hold does not make it wait.
    frames = simulate(auto, [(4, "verse", 0.55), (1, "buildup", 0.6), (4, "drop", 0.9)], bar_offset=bar_offset)
    marks = landings(frames)
    build, drop = [l for l in marks if l.choice.family == "build"][0], [l for l in marks if l.choice.family == "drop"][0]
    assert drop.bar == build.bar + 1
    # The accent bump fires on the very frame the drop lands, on its bar line.
    i = next(k for k, f in enumerate(frames) if f[3] is drop)
    t, beats, levels, _ = frames[i]
    assert beats - drop.beat < DT * 2.0 + 1e-9
    bump = auto.fx._groups[DA.ACCENT_GROUP]
    assert bump.hits and bump.hits[0] == pytest.approx(t)
    # The downbeat bump lights the whole rig at its peak on that frame.
    assert len(set(levels.values())) == 1 and min(levels.values()) > 0.5


# --- anti-nervous rules -----------------------------------------------------------------


def test_the_hold_keeps_an_effect_for_two_bars_when_the_section_flaps_every_bar():
    auto = AutoDimmer()
    plan = [(1, "verse" if k % 2 == 0 else "chorus", 0.55) for k in range(16)]
    frames = simulate(auto, plan)
    marks = landings(frames)
    assert marks, "something lands"
    gaps = [b.bar - a.bar for a, b in zip(marks, marks[1:])]
    assert all(g >= DA.MIN_HOLD_BARS for g in gaps), gaps
    assert len(marks) <= 16 // DA.MIN_HOLD_BARS


def test_hysteresis_keeps_the_effect_when_the_energy_hovers_on_a_threshold():
    # Bars alternate 0.40 / 0.50 around the 0.45 line into "mid".
    auto = AutoDimmer()
    frames = simulate(auto, [(1, "verse", 0.50)] + [(1, "verse", 0.40 if k % 2 == 0 else 0.50) for k in range(24)])
    marks = landings(frames)
    assert len(marks) == 1 and main(marks[0]).effect == "odd_even"
    # Without the band the same bars would flip the tier every bar.
    assert tier_for(0.40, None) == 0 and tier_for(0.50, None) == 1
    # With it: up at 0.45, back only at 0.35; up to high at 0.70, back only at 0.58.
    assert tier_for(0.40, 1) == 1 and tier_for(0.34, 1) == 0 and tier_for(0.44, 0) == 0 and tier_for(0.46, 0) == 1
    assert tier_for(0.60, 2) == 2 and tier_for(0.57, 2) == 1 and tier_for(0.69, 1) == 1
    assert tier_holds(1, 0.40) and not tier_holds(1, 0.30) and not tier_holds(0, 0.50)


def test_a_real_energy_change_inside_a_section_waits_for_a_phrase_line():
    auto = AutoDimmer()
    frames = simulate(auto, [(3, "verse", 0.55), (9, "verse", 0.85)])
    marks = landings(frames)
    assert [main(m).effect for m in marks] == ["odd_even", "chase"]
    assert (marks[1].bar - marks[0].bar) % DA.PHRASE_BARS == 0


# --- on the bar -----------------------------------------------------------------------------


@pytest.mark.parametrize("bar_offset", [0, 1, 3])
def test_every_change_lands_on_a_bar_line_on_the_first_frame_of_the_bar(bar_offset):
    auto = AutoDimmer()
    frames = simulate(auto, night(), bar_offset=bar_offset)
    marks = landings(frames)
    assert len(marks) >= 5
    for i, (t, beats, _, landing) in enumerate(frames):
        if landing is None:
            continue
        assert (landing.beat - bar_offset) % 4.0 == 0.0
        if i == 0:
            # Engaging part way into a bar: that bar's line, if it is under half a beat ago.
            assert 0.0 <= beats - landing.beat <= DA.LATE_GRACE_BEATS
            continue
        # Otherwise the first frame at or past the line, never later.
        assert landing.beat - 1e-6 <= beats < landing.beat + DT * 2.0 + 1e-9
        assert frames[i - 1][1] < landing.beat - 1e-6
        if landing.choice.effect in ("chase", "wave"):
            # The new effect's grid starts on the line itself.
            assert ANCHORS[id(landing)] == landing.beat


def test_a_section_committed_a_little_late_still_lands_on_its_own_bar_line():
    auto = AutoDimmer()
    frames = simulate(auto, [(4, "verse", 0.55), (4, "buildup", 0.6)], section_lag_beats=0.3)
    build = [l for l in landings(frames) if l.choice.family == "build"][0]
    i = next(k for k, f in enumerate(frames) if f[3] is build)
    beats = frames[i][1]
    assert build.beat % 4.0 == 0.0 and 0.25 < beats - build.beat <= DA.LATE_GRACE_BEATS
    # The chase's grid starts on the line, so it is on the beat from the first step.
    assert auto.fx._groups[DA.GROUP].chase.clock.anchor_beat == build.beat
    assert any(v > 0.0 for v in frames[i][2].values()), "lit at once, not dark until the next beat"


def test_no_dark_gap_at_a_change():
    """From the first frame a look lands, the new effect is already lighting something."""
    auto = AutoDimmer()
    frames = simulate(auto, night())
    checked = set()
    for i, (_, _, levels, landing) in enumerate(frames):
        if landing is not None and landing.choice.effect in ("chase", "wave"):
            # A wave lands already inside its cycle: no bar-long wipe in from black.
            window = frames[i:i + 3]
            assert all(any(v > 0.0 for v in f[2].values()) for f in window), landing
            checked.add(landing.choice.effect)
    assert checked == {"chase", "wave"}


# --- recall and order -----------------------------------------------------------------------


def test_a_returning_section_recalls_the_same_choice_and_sections_get_different_orders():
    auto = AutoDimmer()
    frames = simulate(auto, [(8, "verse", 0.55), (8, "chorus", 0.6), (8, "verse", 0.55), (8, "chorus", 0.6),
                             (8, "breakdown", 0.2), (8, "chorus", 0.6)])
    marks = landings(frames)
    verse = [l.choice for l in marks if l.choice.family == "verse"]
    chorus = [l.choice for l in marks if l.choice.family == "chorus"]
    assert len(verse) == 2 and len(chorus) == 3
    assert verse[0] == verse[1]
    assert chorus[0] == chorus[1] == chorus[2]
    assert verse[0].order_mode != chorus[0].order_mode, "the order varies between sections"


def test_recall_is_forgotten_with_a_new_song():
    auto = AutoDimmer()
    simulate(auto, [(4, "verse", 0.55), (4, "chorus", 0.6)])
    assert auto.director.memo_order
    auto.forget()
    assert not auto.director.memo_order and auto.director.current is None


def test_only_orders_that_differ_on_this_rig_are_offered():
    one_row = {f"f{k}": (float(x), 0.0, 0.0) for k, x in enumerate([3, 0, 2, 1, 4])}
    assert available_orders(list(one_row), one_row) == ["left_to_right", "centre_out"]
    two_rows = scrambled_rig()
    assert available_orders(list(two_rows), two_rows) == ["left_to_right", "centre_out", "front_to_back"]


@pytest.mark.parametrize("family_plan", [
    [(4, "verse", 0.55), (8, "buildup", 0.6)],        # build gets the next order in turn
])
def test_the_chase_walks_the_geometric_order_not_the_ids(family_plan):
    positions = scrambled_rig()
    auto = AutoDimmer()
    frames = simulate(auto, family_plan, positions=positions)
    build = [l for l in landings(frames) if l.choice.family == "build"][0]
    order = ordered_ids(list(positions), positions, build.choice.order_mode)
    assert order != sorted(positions), "the rig is laid out so that geometry and ids disagree"
    assert order != list(positions)
    pattern = auto.fx._groups[DA.GROUP].chase.pattern
    assert pattern.ids == order
    assert auto.status(True)["order"] == order
    # On the wire: after the landing, fixtures first light in that order.
    i = next(k for k, f in enumerate(frames) if f[3] is build)
    first_lit = {}
    for n, (_, _, levels, _) in enumerate(frames[i:]):
        for fid, v in levels.items():
            if v > 0.0 and fid not in first_lit:
                first_lit[fid] = n
    seen = sorted(first_lit, key=lambda fid: (first_lit[fid], order.index(fid)))
    assert seen == order


# --- full black -----------------------------------------------------------------------------


def test_off_fixtures_read_exactly_zero_throughout_a_night():
    auto = AutoDimmer()
    positions = scrambled_rig()
    frames = simulate(auto, night(), positions=positions)
    reached_zero = {fid: False for fid in positions}
    for _, _, levels, _ in frames:
        if not levels:
            continue
        assert all(v >= 0.0 for v in levels.values())
        for fid, v in levels.items():
            if v == 0.0:
                reached_zero[fid] = True
    assert all(reached_zero.values())
    # In a chase most of the rig is exactly 0 on every frame, not "nearly dark".
    build_landing = [l for l in landings(frames) if l.choice.family == "build"][0]
    start = next(k for k, f in enumerate(frames) if f[3] is build_landing)
    for _, _, levels, landing in frames[start:start + 240]:
        width = main(build_landing).width
        zeros = sum(1 for v in levels.values() if v == 0.0)
        assert zeros >= len(positions) - width - 1, (zeros, width)


def test_silence_takes_the_loudness_to_zero_at_once():
    auto = AutoDimmer()
    simulate(auto, [(4, "chorus", 0.7)])
    t = 100.0
    auto._follow(0.0, t)
    assert auto.gain == 0.0


# --- speed ------------------------------------------------------------------------------------


def test_a_frame_costs_well_under_50_ms_with_200_fixtures_and_no_frame_is_added():
    positions = {f"f{k}": (float((k * 37) % 200), 0.0, float(k % 4)) for k in range(200)}
    auto = AutoDimmer()
    worst = 0.0
    beats, t = 0.5, 0.0
    selection = list(positions)
    plan = ["verse"] * 3 + ["buildup"] * 3 + ["drop"] * 3 + ["breakdown"] * 3
    landed_frame_levels = []
    for bar_section in plan:
        for _ in range(int(FPS * 2)):  # 2 s = one bar at 120 BPM
            beat = BeatInput(audio_beats=beats, bpm=120.0, flash_hz=2.0, rig_size=200)
            before = len(auto.director.history)
            t0 = time.perf_counter()
            levels = auto.render(bar_section, 0.75, beat, t, selection, positions)
            worst = max(worst, time.perf_counter() - t0)
            if len(auto.director.history) > before:
                landed_frame_levels.append((auto.director.current.effect, levels))
            beats += DT * 2.0
            t += DT
    assert worst < 0.050, f"worst frame {worst * 1000:.1f} ms"
    # The new look is in the output on the frame it lands, not a frame later.
    # (A chase lights its heads at once; a sine starts from its bottom, so it is 0 there by design.)
    chases = [lv for effect, lv in landed_frame_levels if effect == "chase"]
    assert len(landed_frame_levels) >= 3 and chases
    assert all(any(v > 0.0 for v in lv.values()) for lv in chases)


# --- through the engine and the output stage ---------------------------------------------------


def _rig(n=8):
    manager = FixtureGroupManager()
    manager.add_fixtures([
        Fixture(id=f"rf{i}", name=f"Par {i}", dmx_address=1 + 8 * i, x=float((i * 3) % n), z=float(i % 2),
                fixture_type="wash", pan_range=0.0, tilt_range=0.0,
                channels={"dimmer": 0, "red": 1, "green": 2, "blue": 3})
        for i in range(n)
    ])
    return manager


def _play(engine, seconds, section="buildup", energy=0.6, bpm=120.0, stage=None, sent=None, t0=0.0):
    engine._force_section(section, 1e9)
    out = []
    for i in range(int(seconds * FPS)):
        engine._clock_locked = True
        engine._clock_period = 60.0 / bpm
        if i % 3 == 0:
            engine.update_audio(energy=energy, bass=energy, mid=energy, high=energy * 0.6, bpm=bpm,
                                programme_level=0.5)
        engine.update(DT)
        if stage is not None:
            out.append((dict((fid, f.dimmer) for fid, f in engine.fixtures.fixtures.items()),
                        stage.process({0: sent[0]}, now=t0 + i * DT)[0]))
    return out


def _engine(**config):
    engine = EffectsEngine(EffectsConfig(fps=60.0, auto_mode=True, strobe_enabled=False, **config))
    engine.set_fixture_manager(_rig())
    return engine


def test_the_engine_runs_the_automatic_layer_through_the_output_stage():
    from app.services.dmx.output_stage import OutputStage

    engine = _engine()
    stage = OutputStage()
    engine.attach_output_stage(stage)
    sent = {}
    engine.set_dmx_callback(lambda u, frame: sent.__setitem__(u, list(frame)))
    frames = _play(engine, 12.0, stage=stage, sent=sent, bpm=128.0)
    assert stage.limited_frames == 0, "the stage never had to slow the build's chase"
    status = engine.auto_dimmer.status(True)
    assert status["engaged"] and status["effect"] == "chase" and status["family"] == "build"
    assert status["group"] == "all" and len(status["order"]) == 8
    assert status["rate_beats"] in (0.5, 0.25) and status["layers"][0]["rate_beats_in_use"]
    zeros = 0
    for dimmers, wire in frames[-300:]:
        for fid, level in dimmers.items():
            if level == 0.0:
                zeros += 1
                assert wire[8 * int(fid[2:])] == 0  # black is byte 0 on the wire
    assert zeros > 0


def test_a_manual_group_keeps_its_fixtures_and_the_manual_api_still_works():
    from app.services.effects.group_dimmer import BumpSettings

    engine = _engine()
    engine.group_dimmers.start("mine", ["rf0", "rf1"], BumpSettings(effect="beat_bump"))
    _play(engine, 8.0)
    status = engine.auto_dimmer.status(True)
    assert status["engaged"]
    assert "rf0" not in status["order"] and "rf1" not in status["order"] and len(status["order"]) == 6
    assert engine.group_dimmers.status()["effects"][0]["group"] == "mine"


def test_on_a_rig_with_beams_the_layer_runs_the_beams_and_the_other_roles_stay_with_the_look():
    from app.services.effects import live_roles
    from app.services.demo.venue_presets import create_venue_rig

    engine = EffectsEngine(EffectsConfig(fps=60.0, auto_mode=True, strobe_enabled=False))
    manager, _ = create_venue_rig("club_night")
    engine.set_fixture_manager(manager)
    _play(engine, 8.0)
    status = engine.auto_dimmer.status(True)
    beams = {fid for fid, role in engine._rebuild_roles.items() if role == live_roles.BEAM}
    assert status["engaged"] and status["group"] == "beams"
    assert beams and set(status["order"]) == beams
    # Washes, pars, bars and strobes are not in it: they keep their own roles.
    assert not any(fid.startswith(("wash_f", "par_", "bar_", "strobe")) for fid in status["order"])


def test_switched_off_the_look_keeps_the_intensity():
    engine = _engine(auto_dimmer_effects=False)
    _play(engine, 6.0)
    assert not engine.auto_dimmer.engaged and engine.auto_dimmer.director.current is None


def test_losing_the_audio_hands_the_rig_back_to_the_look():
    engine = _engine()
    _play(engine, 6.0)
    assert engine.auto_dimmer.engaged
    for _ in range(int(FPS * 5)):
        engine.update(DT)  # no audio arriving
    assert not engine.auto_dimmer.engaged
    assert not engine.auto_dimmer.status(True)["engaged"]


def test_the_drop_opening_belongs_to_the_look_then_the_drop_groove_takes_over():
    from app.services.dmx.output_stage import OutputStage

    engine = _engine()
    stage = OutputStage()
    engine.attach_output_stage(stage)
    sent = {}
    engine.set_dmx_callback(lambda u, frame: sent.__setitem__(u, list(frame)))
    _play(engine, 6.0, section="chorus", bpm=128.0, stage=stage, sent=sent)
    _play(engine, 1.0, section="drop", energy=0.9, bpm=128.0, stage=stage, sent=sent, t0=6.0)
    assert engine.auto_dimmer.yielding, "the look's lift has the drop's first seconds"
    _play(engine, engine.AUTO_DIMMER_DROP_YIELD_S + 4.0, section="drop", energy=0.9, bpm=128.0,
          stage=stage, sent=sent, t0=7.0)
    # Chorus chase, the handover to the look, the handback and the layered drop groove:
    # the stage never had to slow a rise.
    assert stage.limited_frames == 0
    status = engine.auto_dimmer.status(True)
    assert not status["yielding_to_drop"] and status["family"] == "drop"
    assert {layer["effect"] for layer in status["layers"]} == {"chase", "beat_bump"}
    assert engine._auto_mix == 1.0
