"""D10: a dimmer chase or wave linked to the heads' pan/tilt wave. Order from the
wave (not ids), the lit head is the one at the top, phase continuous through a
BPM change and when the movement stops, off is exactly 0. docs/DIMMER_EFFECTS.md."""

import math

import pytest

from app.services.dmx.output_stage import OutputStage
from app.services.effects import live_library
from app.services.effects import live_looks as LL
from app.services.effects import movement_link as ML
from app.services.effects.effects_engine import EffectsConfig, EffectsEngine
from app.services.effects.fixture_groups import Fixture, FixtureGroupManager
from app.services.effects.group_dimmer import BeatInput, BumpSettings, GroupDimmerEffects
from tests.musical import metrics as M

FPS = 60.0
DT = 1.0 / FPS
LOOK = "columns_tilt_ripple"
MOTION = LL.SECTION_MOTION["verse"]


class _F:
    def __init__(self, fid, x):
        self.id, self.x, self.y, self.z = fid, x, 6.0, 0.0


# Ids chosen so sorting by id is not the wave's order.
IDS = ["k", "b", "x", "a", "q"]


def _rig():
    return LL.build_rig([_F(fid, -4.0 + 2.0 * i) for i, fid in enumerate(IDS)])


def _wave(rig, speed=1.0, look=LOOK):
    return ML.wave_of(look, rig.heads, MOTION, speed)


def _lean(rig, fid, beats, look=LOOK):
    return abs(LL.head_pan_tilt(look, rig.by_id[fid], rig, beats, MOTION)[1])


def _play(effects, wave, frames, bpm_of=lambda i: 128.0, live_of=lambda i: True, effect_group="g"):
    """Feed an integrating beat clock; returns per frame (beats, levels, link run snapshot)."""
    beats = 0.0
    out = []
    for i in range(frames):
        bpm = bpm_of(i)
        beats += bpm / 60.0 * DT
        beat = BeatInput(audio_beats=beats, bpm=bpm, flash_hz=3.0, rig_size=len(IDS),
                         movement=wave, movement_live=live_of(i))
        levels = effects.render(beat, i * DT)
        run = effects._groups[effect_group].link
        out.append((beats, levels, run.c, run.x))
    return out


def test_the_wave_s_tops_follow_the_look_s_own_phase():
    rig = _rig()
    wave = _wave(rig)
    tops = wave.top_of()
    assert wave.cycle_beats == pytest.approx(MOTION.cycle_beats)
    # A ripple: the centre head tops first, then each pair outward, mirrored pairs together.
    assert tops["b"] == pytest.approx(tops["a"]) and tops["k"] == pytest.approx(tops["q"])
    assert tops["x"] < tops["b"] < tops["k"]
    # At each top the head's lean really is at its largest.
    for fid in IDS:
        at_top = _lean(rig, fid, tops[fid] * wave.cycle_beats)
        for k in range(1, 20):
            assert _lean(rig, fid, (tops[fid] + k / 20.0) * wave.cycle_beats) <= at_top + 1e-9
    assert ML.wave_of("columns_hold", rig.heads, MOTION, 1.0) is None


def test_the_plan_orders_by_the_wave_and_breaks_ties_by_selection_not_ids():
    wave = _wave(_rig())
    selection = ["q", "a", "x", "k", "b"]
    plan = ML.plan_for(wave, selection)
    assert plan.slots == (("x",), ("a", "b"), ("q", "k"))   # wave order; pairs in selection order
    assert plan.order != sorted(IDS)
    assert plan.lags[0] == 0.0 and list(plan.lags) == sorted(plan.lags)
    # A fixture the wave does not move goes with the one before it in the selection.
    plan = ML.plan_for(wave, ["x", "par1", "q", "k", "b", "a"])
    assert ("x", "par1") in plan.slots and plan.in_wave == 5
    assert ML.plan_for(wave, ["par1", "par2"]) is None


def test_a_linked_chase_lights_the_head_at_the_top_of_its_wave():
    rig = _rig()
    wave = _wave(rig)
    fx = GroupDimmerEffects()
    fx.start("g", ["q", "a", "x", "k", "b"], BumpSettings(effect="chase", link=True), start_beat=0.0)
    frames = _play(fx, wave, int(30 * FPS))
    status = fx.status()["effects"][0]
    assert status["linked"] and status["link_state"] == "linked"
    assert status["link_order"] == ["x", "a", "b", "q", "k"]
    checked = 0
    for beats, levels, _, _ in frames[60:]:
        lit = [fid for fid, v in levels.items() if v > 0.0]
        off = [fid for fid, v in levels.items() if v == 0.0]
        assert len(lit) + len(off) == len(IDS), levels        # on is high, off is exactly 0
        assert lit
        leans = {fid: _lean(rig, fid, beats) for fid in IDS}
        # Just after a step starts, the lit heads are the ones leaning furthest out.
        for slot, lag in zip(ML.plan_for(wave, IDS).slots, ML.plan_for(wave, IDS).lags):
            c = beats / wave.cycle_beats - wave.top_of()["x"]
            if 0.0 < (c - lag) % 1.0 < 0.03 and set(slot) <= set(lit):
                assert max(leans[f] for f in slot) == pytest.approx(max(leans.values()), abs=1e-6)
                checked += 1
    assert checked >= 5


def test_a_linked_wave_peaks_on_each_head_s_top():
    rig = _rig()
    wave = _wave(rig)
    tops = wave.top_of()
    fx = GroupDimmerEffects()
    fx.start("g", IDS, BumpSettings(effect="wave", shape="sine", link=True), start_beat=0.0)
    frames = _play(fx, wave, int(30 * FPS))
    multiplier = fx._groups["g"].link.multiplier
    span = multiplier * wave.cycle_beats
    seen = 0
    for beats, levels, _, _ in frames[60:]:
        for fid in IDS:
            # Within a frame of a top that this lap lights (every `multiplier`-th cycle).
            since = (beats - tops[fid] * wave.cycle_beats) % span
            if since < 128.0 / 60.0 * DT:
                assert levels[fid] > 0.99, (fid, beats, levels[fid])
                seen += 1
    assert seen >= 4
    # And every head reaches exactly 0 each cycle.
    for fid in IDS:
        assert any(levels[fid] == 0.0 for _, levels, _, _ in frames[60:])


@pytest.mark.parametrize("effect", ["chase", "wave"])
def test_phase_is_continuous_across_bpm_changes_while_linked(effect):
    wave = _wave(_rig())
    fx = GroupDimmerEffects()
    fx.start("g", IDS, BumpSettings(effect=effect, link=True), start_beat=0.0)
    tempo = lambda i: (128.0, 140.0, 128.0)[min(2, i // int(8 * FPS))]
    frames = _play(fx, wave, int(24 * FPS), bpm_of=tempo)
    cs = [c for _, _, c, _ in frames if c is not None]
    steps = [b - a for a, b in zip(cs, cs[1:])]
    assert min(steps) >= 0.0
    # Never more than a frame's share of the fastest tempo (with the follower's 4 %).
    assert max(steps) <= 140.0 / 60.0 * DT * 1.04 / wave.cycle_beats + 1e-9
    # And it stays the movement's phase: no lag builds up.
    beats = frames[-1][0]
    assert cs[-1] == pytest.approx(beats / wave.cycle_beats - wave.top_of()["x"], abs=1e-6)
    # What goes out is continuous too: the step or cycle position never jumps.
    xs = [x for _, _, _, x in frames if x is not None]
    jumps = [b - a for a, b in zip(xs, xs[1:])]
    assert min(jumps) >= 0.0
    assert max(jumps) < (0.25 if effect == "chase" else 0.02), max(jumps)


def test_a_linked_chase_does_not_take_a_unison_movement_it_runs_on_instead():
    rig = _rig()
    ripple, unison = _wave(rig), _wave(rig, look="columns_tilt_unison")
    fx = GroupDimmerEffects()
    fx.start("g", IDS, BumpSettings(effect="chase", link=True), start_beat=0.0)
    switch = int(8 * FPS)
    beats = 0.0
    lit_counts = []
    for i in range(int(20 * FPS)):
        beats += 128.0 / 60.0 * DT
        wave = ripple if i < switch else unison
        levels = fx.render(BeatInput(audio_beats=beats, bpm=128.0, flash_hz=3.0, rig_size=len(IDS),
                                     movement=wave, movement_live=True), i * DT)
        if i > switch:
            lit_counts.append(sum(1 for v in levels.values() if v > 0.0))
    status = fx.status()["effects"][0]
    assert status["link_state"] == "holding" and status["link_relinks"] == 0
    assert max(lit_counts) < len(IDS)   # never the whole group solid


def test_when_the_movement_stops_the_effect_keeps_its_order_and_runs_on_without_a_jump():
    wave = _wave(_rig())
    fx = GroupDimmerEffects()
    fx.start("g", IDS, BumpSettings(effect="chase", link=True), start_beat=0.0)
    stop_at = int(10 * FPS)
    beats = 0.0
    xs, cs = [], []
    for i in range(int(20 * FPS)):
        beats += 128.0 / 60.0 * DT
        moving = i < stop_at
        beat = BeatInput(audio_beats=beats, bpm=128.0, flash_hz=3.0, rig_size=len(IDS),
                         movement=wave if moving else None, movement_live=moving)
        fx.render(beat, i * DT)
        run = fx._groups["g"].link
        xs.append(run.x)
        cs.append(run.c)
    status = fx.status()["effects"][0]
    assert status["link_state"] == "holding"
    assert status["link_order"] == ["x", "b", "a", "k", "q"]
    per_frame = 128.0 / 60.0 * DT / wave.cycle_beats
    for a, b in zip(cs[stop_at - 5:stop_at + 5], cs[stop_at - 4:stop_at + 6]):
        assert b - a == pytest.approx(per_frame, rel=1e-6)
    assert all(b >= a for a, b in zip(xs, xs[1:]))


def test_only_a_chase_or_a_wave_can_be_linked():
    with pytest.raises(ValueError):
        BumpSettings(effect="beat_bump", link=True).cleaned()
    with pytest.raises(ValueError):
        BumpSettings(effect="chase", link=True, link_laps=3).cleaned()
    clean = BumpSettings(effect="chase", link=True, reset="bar").cleaned()
    assert clean.reset == "none"   # the movement owns the phase


def test_the_automatic_layer_links_its_build_and_drop_chases_only_when_a_wave_can_be_chased():
    from app.services.effects.dimmer_auto import AutoDimmer, LINK_GRACE_BEATS, choice_for
    assert choice_for("build", 0, 0, "left_to_right", 9, linked=True).linked
    assert choice_for("build", 0, 1, "left_to_right", 9, linked=True).linked
    assert choice_for("drop", 2, 0, "left_to_right", 9, linked=True).linked
    assert not choice_for("verse", 2, 0, "left_to_right", 9, linked=True).linked
    assert not choice_for("build", 0, 0, "left_to_right", 9).linked
    # Linking changes the look, so a flip lands only by the D5 rules (same_look sees it).
    assert not choice_for("build", 0, 0, "left_to_right", 9, linked=True).same_look(
        choice_for("build", 0, 0, "left_to_right", 9))

    rig = _rig()
    auto = AutoDimmer()
    auto.selection = list(IDS)
    unison = _wave(rig, look="columns_tilt_unison")
    ripple = _wave(rig)

    def beat(b, wave, live=True):
        return BeatInput(audio_beats=b, bpm=128.0, movement=wave, movement_live=live)

    assert not auto._linkable(beat(1.0, unison))          # one phase is a rig pulse, not a chase
    assert auto._linkable(beat(2.0, ripple))               # three phases across the beams
    # Heads waiting in black (not live) for a moment: still linkable within the grace...
    assert auto._linkable(beat(2.0 + LINK_GRACE_BEATS - 0.5, ripple, live=False))
    # ...and not once the wave has been gone longer than that.
    assert not auto._linkable(beat(2.0 + LINK_GRACE_BEATS + 0.5, ripple, live=False))
    # A build's faster stage runs more laps of the same movement.
    assert auto.link_laps(0.25) >= auto.link_laps(0.5) >= 1


def _auto_build_then_drop(monkeypatch, link):
    """D5 on, movers, the look a ripple through a build, then a unison into a drop, through the real stage."""
    manager = _mover_rig(6)
    engine = EffectsEngine(EffectsConfig(fps=FPS, auto_mode=True, movement_enabled=True, dimmer_enabled=True,
                                         look_seed=1))
    engine.set_fixture_manager(manager)
    engine.set_move_link(link_enabled=link)
    stage = OutputStage()
    engine.attach_output_stage(stage)
    sent = {}
    engine.set_dmx_callback(lambda u, frame: sent.__setitem__(u, list(frame)))
    look = {"name": LOOK}
    monkeypatch.setattr(live_library, "movement_of", lambda chosen: (look["name"], 1.0, 1.0))
    clock = M._Clock()
    linked_frames = 0
    solid_run = longest_solid = 0
    switch = int(14 * FPS)
    with M.virtual_clock(clock):
        for i in range(int(26 * FPS)):
            clock.t = (i + 1) / FPS
            if i == 0:
                engine._force_section("buildup", 1e9)
            if i == switch:
                look["name"] = "columns_tilt_unison"
                engine._force_section("drop", 1e9)
            # Backlog #65: a flat hand-driven level never locks the beat clock
            # since #59 (no comb peak), and D5 engages only on a locked clock.
            # Hold the lock, as a playing show has it (test_dimmer_auto._play).
            engine._clock_locked = True
            engine.update_audio(energy=0.7, bass=0.6, mid=0.3, high=0.2, is_beat=(i % 28 == 0),
                                beat_number=i // 28, bpm=128.0)
            engine.update(delta_time=DT)
            stage.process({0: sent[0]}, now=i * DT)
            auto = engine.auto_dimmer.status(True)
            if auto["linked_to_movement"]:
                linked_frames += 1
            if i > switch + 6 * FPS and auto["linked_to_movement"]:
                lit = [f for f in manager.fixtures.values() if f.dimmer > 0.0]
                solid_run = solid_run + 1 if len(lit) == len(manager.fixtures) else 0
                longest_solid = max(longest_solid, solid_run)
    return linked_frames, longest_solid, stage.limited_frames


def test_the_automatic_build_links_through_the_engine_and_a_unison_look_never_makes_it_solid(monkeypatch):
    linked_frames, longest_solid, limited = _auto_build_then_drop(monkeypatch, link=True)
    assert linked_frames > 0, "the build's chase linked to the ripple"
    # A unison wave is never adopted as a one-step chase lit solid for bars.
    assert longest_solid < FPS
    # The stage limits no more than the same show unlinked. On this 6-head rig
    # D5's own handover to the drop's lift is limited a few frames either way
    # (measured: 5 linked, 15 unlinked); linking adds nothing to that.
    unlinked_frames, _, unlinked_limited = _auto_build_then_drop(monkeypatch, link=False)
    assert unlinked_frames == 0
    assert limited <= unlinked_limited


def _mover_rig(n=5):
    manager = FixtureGroupManager()
    channels = {"pan": 0, "tilt": 1, "dimmer": 2, "red": 3, "green": 4, "blue": 5}
    manager.add_fixtures([
        Fixture(id=f"mh{i}", name=f"Head {i}", dmx_address=1 + 6 * i, x=-4.0 + 2.0 * i, y=6.0, z=0.0,
                fixture_type="moving_head", channels=dict(channels))
        for i in range(n)
    ])
    return manager


def test_through_the_engine_and_the_stage_off_heads_are_dmx_zero_and_the_link_is_live(monkeypatch):
    manager = _mover_rig()
    engine = EffectsEngine(EffectsConfig(fps=FPS, auto_mode=True, movement_enabled=True, dimmer_enabled=True,
                                         look_seed=1))
    engine.config.auto_dimmer_effects = False
    engine.set_fixture_manager(manager)
    stage = OutputStage()
    engine.attach_output_stage(stage)
    sent = {}
    engine.set_dmx_callback(lambda u, frame: sent.__setitem__(u, list(frame)))
    monkeypatch.setattr(live_library, "movement_of", lambda chosen: (LOOK, 1.0, 1.0))
    ids = ["mh3", "mh0", "mh2", "mh4", "mh1"]
    engine.group_dimmers.start("heads", ids, BumpSettings(effect="chase", link=True))
    clock = M._Clock()
    live_frames = lit_frames = 0
    zeros = []
    with M.virtual_clock(clock):
        for i in range(int(20 * FPS)):
            clock.t = (i + 1) / FPS
            if i == 0:
                engine._force_section("verse", 1e9)
            engine.update_audio(energy=0.6, bass=0.5, is_beat=(i % 28 == 0), beat_number=i // 28, bpm=128.0)
            engine.update(delta_time=DT)
            out = stage.process({0: sent[0]}, now=i * DT)[0]
            status = engine.move_link_status()
            if any(row["state"] == "linked" for row in status["linked"]):
                live_frames += 1
            for fid, f in manager.fixtures.items():
                byte = out[f.dmx_address - 1 + 2]
                if f.dimmer == 0.0:
                    zeros.append(byte)
                elif byte > 0:
                    lit_frames += 1
    assert live_frames > 0 and lit_frames > 0
    assert zeros and all(byte == 0 for byte in zeros)
    assert status["movement"]["look"] == LOOK and status["movement"]["phases"] == 3
