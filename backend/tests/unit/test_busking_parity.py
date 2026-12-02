"""
D12: busking parity
===================

The automatic show busks the way a club operator would: one primary change at a
time with a 2-bar hold and energy hysteresis, a returning section recalls its
look, the big tools wait in reserve, and a club or stage/camera venue style.
docs/BUSKING_PARITY.md and docs/DIMMER_EFFECTS.md (D12).
"""

import math
import statistics
import time

import pytest

from app.services.demo.venue_presets import create_venue_rig
from app.services.dmx.output_stage import OutputStage
from app.services.effects import busking as B
from app.services.effects import dimmer_hits as H
from app.services.effects.effects_engine import EffectsConfig, EffectsEngine
from app.services.effects.fixture_groups import Fixture, FixtureGroupManager

FPS = 60.0
DT = 1.0 / FPS
BPM = 160.0
BEAT_S = 60.0 / BPM
BAR_S = 4.0 * BEAT_S


# --- the governor on its own ------------------------------------------------------


def _run_governor(plan, tier=1):
    """plan: [(bars, section)] on a locked clock; the phrase counts 8 bars from each section's start."""
    gov = B.ChangeGovernor()
    changes = []
    bar = 0
    for bars, section in plan:
        start = bar
        for _ in range(bars):
            for frame in range(4):   # a few frames a bar
                change = gov.decide(section=section, phrase=(bar - start) // 8, bar=bar,
                                    now=bar * BAR_S + frame * 0.1, tier=tier)
                if change is not None:
                    changes.append(change)
                    if change.kind == B.SECTION:
                        gov.remember(section, B.LookIdentity(look=f"{section}-look", colour=(0.1, 0.2, 0.3)))
            bar += 1
    return gov, changes


def test_one_primary_change_per_change_point_and_never_two_inside_two_bars():
    gov, changes = _run_governor([(32, "verse"), (16, "chorus"), (32, "verse")])
    for c in changes:
        assert c.kind in (B.SECTION, *B.PRIMARY_CHANGES)
    bars = [c.bar for c in changes]
    assert all(b - a >= 2 for a, b in zip(bars, bars[1:])), bars
    # Each phrase line inside a section is one primary change, and they take turns.
    phrase_kinds = [c.kind for c in changes if c.kind != B.SECTION]
    assert set(phrase_kinds) == set(B.PRIMARY_CHANGES), phrase_kinds


def test_a_section_change_inside_the_hold_waits_and_a_drop_never_does():
    gov = B.ChangeGovernor()
    assert gov.decide(section="verse", phrase=0, bar=0, now=0.0).kind == B.SECTION
    assert gov.decide(section="verse", phrase=1, bar=8, now=1.0).kind in B.PRIMARY_CHANGES
    # The chorus is committed one bar after that phrase change: it waits out the hold.
    assert gov.decide(section="chorus", phrase=0, bar=9, now=2.0) is None
    assert gov.deferred == 1
    landed = gov.decide(section="chorus", phrase=0, bar=10, now=3.0)
    assert landed is not None and landed.kind == B.SECTION and landed.bar == 10
    # A drop lands on the bar it is named, hold or not.
    drop = gov.decide(section="drop", phrase=0, bar=11, now=4.0)
    assert drop is not None and drop.kind == B.SECTION and drop.section == "drop"
    # Without a locked clock (no bar grid) a section change lands at once too.
    assert gov.decide(section="verse", phrase=None, bar=11, now=5.0).kind == B.SECTION


def test_a_section_committed_in_the_same_bar_as_a_phrase_change_takes_that_change_point_over():
    gov = B.ChangeGovernor()
    gov.decide(section="verse", phrase=0, bar=0, now=0.0)
    assert gov.decide(section="verse", phrase=1, bar=8, now=1.0).kind in B.PRIMARY_CHANGES
    landed = gov.decide(section="chorus", phrase=0, bar=8, now=1.1)   # an analysis block late
    assert landed is not None and landed.kind == B.SECTION
    assert [c.kind for c in gov.history] == [B.SECTION, B.SECTION]   # one change point, not two
    # One bar later it would have waited for the hold.
    gov2 = B.ChangeGovernor()
    gov2.decide(section="verse", phrase=0, bar=0, now=0.0)
    gov2.decide(section="verse", phrase=1, bar=8, now=1.0)
    assert gov2.decide(section="chorus", phrase=0, bar=9, now=2.0) is None


def test_without_a_lock_a_change_comes_every_two_bars_one_kind_at_a_time():
    gov = B.ChangeGovernor()
    out = [gov.decide(section="verse", phrase=None, bar=b, now=float(b)) for b in range(12)]
    landed = [(b, c.kind) for b, c in enumerate(out) if c is not None]
    assert [b for b, _ in landed] == [0, 2, 4, 6, 8, 10]
    assert landed[0][1] == B.SECTION and all(k in B.PRIMARY_CHANGES for _, k in landed[1:])


def test_a_returning_section_recalls_its_identity_and_a_new_song_forgets_it():
    gov, changes = _run_governor([(8, "verse"), (8, "chorus"), (8, "verse"), (8, "chorus")])
    sections = [c for c in changes if c.kind == B.SECTION]
    assert [c.section for c in sections] == ["verse", "chorus", "verse", "chorus"]
    assert sections[0].recall is None and sections[1].recall is None
    assert sections[2].recall == B.LookIdentity(look="verse-look", colour=(0.1, 0.2, 0.3))
    assert sections[3].recall.look == "chorus-look"
    gov.forget()
    first = gov.decide(section="chorus", phrase=0, bar=40, now=100.0)
    assert first.kind == B.SECTION and first.recall is None


def test_energy_tiers_turn_on_higher_than_they_turn_off():
    tier = B.EnergyTier()

    bars = iter(range(0, 1000, 2))

    def bar_at(energy):
        """One whole bar at `energy`; a single sample of the next bar closes it."""
        bar = next(bars)
        for _ in range(10):
            tier.observe(bar, energy)
        tier.observe(bar + 1, energy)
        return tier.tier

    assert bar_at(0.40) == 0              # calm
    assert bar_at(0.44) == 0              # under 0.45: still calm
    assert bar_at(0.46) == 1              # on at 0.45
    assert bar_at(0.38) == 1              # stays mid down to 0.35 (hysteresis)
    assert bar_at(0.34) == 0              # off at 0.35
    assert bar_at(0.72) == 2              # high on at 0.70
    assert bar_at(0.60) == 2              # stays high down to 0.58
    assert bar_at(0.57) == 1


def test_a_change_of_tier_is_answered_with_density_and_double_time_waits_for_the_budget():
    gov = B.ChangeGovernor()
    gov.decide(section="verse", phrase=0, bar=0, now=0.0, tier=1)
    up = gov.decide(section="verse", phrase=1, bar=8, now=1.0, tier=2, density_ceiling=1)
    assert up.kind == B.DENSITY and up.density != B.DEFAULT_DENSITY and up.density <= 1
    assert B.next_density(1, 2, 2) == 2 and B.next_density(1, 2, 1) == 0
    assert B.next_density(1, 0, 2) == 0


# --- restraint on its own ---------------------------------------------------------


def _budget(tier, section="verse", seconds=0.0):
    r = B.RestraintBudget()
    for _ in range(int(seconds / 0.25)):
        r.update(0.25, tier=tier, section=section, playing=True)
    r.update(0.0, tier=tier, section=section, playing=True)
    return r


def test_the_reserve_stays_closed_at_low_energy_however_long_the_song_runs():
    for seconds in (0.0, 60.0, 600.0):
        assert _budget(0, seconds=seconds).status()["open"] == []
    assert _budget(1).status()["open"] == []


def test_the_budget_opens_with_energy_and_with_time_and_the_drop_spends_it():
    # Loud: blinders, the fastest chases and the strobe at once; the full rig with time.
    assert _budget(2).status()["open"] == [B.BLINDERS, B.FAST_CHASE, B.STROBE]
    assert B.FULL_RIG not in _budget(2, seconds=60.0).status()["open"]
    assert _budget(2, seconds=200.0).status()["open"] == list(B.RESERVE_TOOLS)
    # Mid: blinders and the fast chase with time, never the strobe.
    assert _budget(1, seconds=200.0).status()["open"] == [B.BLINDERS, B.FAST_CHASE]
    assert not _budget(1, seconds=6000.0).allows(B.STROBE)
    build = _budget(0, section="buildup")
    # A build opens the budget halfway: blinders, but not yet the fastest chase.
    assert build.level == pytest.approx(0.5)
    assert build.allows(B.BLINDERS) and not build.allows(B.FAST_CHASE)
    assert _budget(0, section="drop").status()["open"] == list(B.RESERVE_TOOLS)
    r = _budget(2, seconds=200.0)
    r.forget()
    r.update(0.0, tier=1, section="verse", playing=True)
    assert r.status()["open"] == []


# --- venue style on its own --------------------------------------------------------


def test_venue_style_defaults_to_club_validates_and_is_remembered(tmp_path):
    style = B.VenueStyle()
    assert style.style == "club" and style.persist_dir is None
    with pytest.raises(ValueError):
        style.set_style("disco")
    assert style.set_style("camera") == "stage"
    style.load(tmp_path)                    # nothing saved yet: the default
    assert style.style == "club"
    style.set_style("stage")
    again = B.VenueStyle()
    again.load(tmp_path)
    assert again.stage
    (tmp_path / B.FILENAME).write_text("{not json")
    again.load(tmp_path)
    assert again.style == "club"


def test_stage_frame_fades_every_level_and_holds_the_key_floor():
    prev = {"a": 0.0, "k": 0.5}
    out = B.stage_frame({"a": 1.0, "k": 0.0}, prev, key={"k"}, dt=DT)
    assert out["a"] == pytest.approx(DT / B.STAGE_FADE_S)
    assert out["k"] == pytest.approx(0.5 - DT / B.STAGE_FADE_S)
    level = 0.5
    for _ in range(200):
        level = B.stage_frame({"k": 0.0}, {"k": level}, key={"k"}, dt=DT)["k"]
    assert level == pytest.approx(B.STAGE_KEY_FLOOR)


# --- through the engine --------------------------------------------------------------


class Show:
    """An engine on a steady, locked clock (the D11 harness), frames through a real OutputStage."""

    def __init__(self, manager, bpm=BPM, **config):
        config.setdefault("strobe_enabled", False)
        self.engine = EffectsEngine(EffectsConfig(fps=FPS, auto_mode=True, look_seed=3, **config))
        self.engine.set_fixture_manager(manager)
        self.engine._beat_clock_observe = lambda *a, **k: None
        self.beat_s = 60.0 / bpm
        self.bpm = bpm
        self.stage = OutputStage()
        self.engine.attach_output_stage(self.stage)
        self.sent = {}
        self.engine.set_dmx_callback(lambda u, frame: self.sent.__setitem__(u, list(frame)))
        self.i = 0
        self.wire = None
        self.update_s = []
        self.locked = True       # D12b: False plays with no phrase grid

    def step(self, section, energy=0.5, bass=0.45, high=0.3, flux=0.05, programme=0.6,
             valence=0.5, arousal=0.5):
        engine = self.engine
        engine._force_section(section, 1e9)
        engine._clock_locked = self.locked
        engine._clock_period = self.beat_s
        if self.i % 3 == 0:
            engine.update_audio(energy=energy, bass=bass, mid=0.4, high=high, spectral_flux=flux,
                                bpm=self.bpm, programme_level=programme, valence=valence, arousal=arousal)
        t0 = time.perf_counter()
        engine.update(DT)
        self.update_s.append(time.perf_counter() - t0)
        if 0 in self.sent:
            self.wire = self.stage.process({0: self.sent[0]}, now=self.i * DT)[0]
        self.i += 1

    def bar(self):
        return int(math.floor(self.engine._beat_clock_bars()))


def _look_state(engine):
    target = engine._rebuild_colour_target
    colour = None if target is None else (round(target.r, 6), round(target.g, 6), round(target.b, 6))
    return engine._rebuild_active_pattern, colour, engine._busk_density_speed


def test_through_the_engine_one_thing_changes_at_a_time_and_the_colour_holds_between():
    manager, _ = create_venue_rig("club_night")
    show = Show(manager)
    engine = show.engine
    prev = None
    changes = []          # (bar, frame, which dimensions changed)
    shown = []            # the beams' colour actually shown, per frame
    for k in range(int(48 * BAR_S * FPS)):
        # The mood keeps moving; the colour must not follow it between change points.
        valence = 0.5 + 0.4 * math.sin(k * DT / 3.0)
        show.step("verse", valence=valence, arousal=0.6)
        c = engine._rebuild_base_color
        shown.append((c.r, c.g, c.b))
        state = _look_state(engine)
        if prev is not None and state != prev:
            dims = [name for name, a, b in zip(("position", "colour", "density"), prev, state) if a != b]
            changes.append((show.bar(), k, dims))
            # Applied on the very frame the governor decided it: no added latency.
            assert engine.busk_governor.last.t == pytest.approx(float(engine.time))
        prev = state
    assert len(changes) >= 4, changes
    for _bar, _k, dims in changes:
        assert len(dims) == 1, changes
    bars = [b for b, _k, _d in changes]
    assert all(b - a >= 2 for a, b in zip(bars, bars[1:])), changes
    assert {d[0] for _b, _k, d in changes} == {"position", "colour", "density"}, changes
    # The colour shown settles within a couple of seconds of a change and then holds,
    # while the mood swings: it no longer drifts with it (before D12 it did).
    edges = [k for _b, k, _d in changes] + [len(shown)]
    checked = 0
    for start, end in zip(edges, edges[1:]):
        settled = start + int(5.0 * FPS)
        if end - settled < int(2.0 * FPS):
            continue
        window = shown[settled:end]
        spread = max(max(ch) - min(ch) for ch in zip(*window))
        assert spread < 0.01, (start, end, spread)
        checked += 1
    assert checked >= 3


def test_through_the_engine_a_returning_chorus_opens_with_the_same_look_identity():
    manager, _ = create_venue_rig("club_night")
    show = Show(manager)
    engine = show.engine
    opened = []
    for section in ("verse", "chorus", "verse", "chorus"):
        for k in range(int(8 * BAR_S * FPS)):
            show.step(section, energy=0.6 if section == "chorus" else 0.45,
                      valence=0.2 + 0.6 * (len(opened) % 2), arousal=0.3 + 0.1 * len(opened))
            if k == int(1 * BAR_S * FPS):
                opened.append((section, _look_state(engine)))
    (_, verse1), (_, chorus1), (_, verse2), (_, chorus2) = opened
    assert chorus1 != verse1
    assert chorus2 == chorus1, (chorus1, chorus2)
    assert verse2 == verse1, (verse1, verse2)
    assert engine.busk_governor.recalls >= 2


def _wash_rig(n=8):
    manager = FixtureGroupManager()
    manager.add_fixtures([
        Fixture(id=f"rf{i}", name=f"Par {i}", dmx_address=1 + 8 * i, x=float((i * 3) % 8), z=float(i % 2),
                fixture_type="wash", pan_range=0.0, tilt_range=0.0,
                channels={"dimmer": 0, "red": 1, "green": 2, "blue": 3})
        for i in range(n)
    ])
    return manager


def test_at_low_energy_the_fastest_build_chase_stays_in_reserve():
    def build_situations(open_everything):
        manager, _ = create_venue_rig("club_night")
        show = Show(manager)
        if open_everything:
            show.engine.restraint.allows = lambda tool: True
        frames = int(10 * BAR_S * FPS)
        for k in range(frames):
            show.step("buildup", energy=0.30 + 0.14 * k / frames, bass=0.3)
        return [l.choice.situation for l in show.engine.auto_dimmer.director.history]

    assert "build1" in build_situations(open_everything=True)   # the rise asks for it
    assert "build1" not in build_situations(open_everything=False)


def test_at_low_energy_the_snare_strobe_stays_in_reserve_even_with_strobes_armed():
    def strobing_frames(open_everything):
        show = Show(_wash_rig(), strobe_enabled=True, accessibility_mode="performance")
        engine = show.engine
        engine.strobe_safety.set_enabled(True)
        if open_everything:
            engine.restraint.allows = lambda tool: True
        assert engine.strobe_armed()
        count = 0
        for _ in range(int(6 * BAR_S * FPS)):
            show.step("verse", energy=0.3, high=0.85, flux=0.3)
            count += engine.time < engine._rebuild_snare_strobe_until
        return count, engine.restraint.withheld[B.STROBE]

    opened, _ = strobing_frames(open_everything=True)
    assert opened > 0                       # the snare asks for it
    held, withheld = strobing_frames(open_everything=False)
    assert held == 0 and withheld > 0


def test_early_in_a_loud_song_the_full_rig_tools_stay_in_reserve():
    """The wide half-rig chorus chase and the white lift on peaks wait for the full budget."""
    def chorus(open_everything):
        manager, _ = create_venue_rig("club_night")
        show = Show(manager)
        engine = show.engine
        if open_everything:
            engine.restraint.allows = lambda tool: True
        whites = []
        for _ in range(int(8 * BAR_S * FPS)):
            show.step("chorus", energy=0.85, bass=0.5)
            beams = [f for fid, f in engine.fixtures.fixtures.items()
                     if engine._rebuild_roles.get(str(fid)) == "beam"]
            whites.append(statistics.mean(min(f.red, f.green, f.blue) for f in beams))
        main = engine.auto_dimmer.director.current.layers[0][1]
        return main, statistics.mean(whites[int(2 * BAR_S * FPS):])

    held, held_white = chorus(open_everything=False)
    opened, open_white = chorus(open_everything=True)
    assert opened.direction == "bounce" and held.direction != "bounce"
    assert opened.width > held.width
    assert open_white > held_white + 0.02


def test_stage_mode_holds_with_the_accent_governor_attached():
    """Production runs the accent governor, which ramps and dips the audience cap
    around builds and accents. In stage mode it stands down, so the key floor holds."""
    from app.services.lighting.pro_effects import attach_accent_governor

    show = Show(_wash_rig(), bpm=128.0, strobe_enabled=True, accessibility_mode="performance")
    engine = show.engine
    engine.strobe_safety.set_enabled(True)
    governor = attach_accent_governor(engine)
    engine.set_venue_style("stage")
    for k in range(int(30 * FPS)):
        loud = (k // int(BAR_S * FPS)) % 8 >= 6
        show.step("drop" if loud else "buildup", energy=0.95 if loud else 0.3 + 0.02 * (k % 300) / 30,
                  bass=0.95 if loud and k % 30 < 4 else 0.2, high=0.7, flux=0.3, programme=0.9 if loud else 0.5)
        assert engine.config.audience_intensity_cap >= B.STAGE_KEY_FLOOR
        assert all(f.dimmer >= B.STAGE_KEY_FLOOR - 1e-9 for f in engine.fixtures.fixtures.values()), k
    assert governor.telemetry.accents == 0
    assert not engine.strobe_armed()


def test_blinders_wait_for_the_budget_and_the_drop_opens_them():
    show = Show(_wash_rig())
    engine = show.engine
    for _ in range(int(2 * BAR_S * FPS)):
        show.step("verse", energy=0.3)
    beat = engine.group_dimmer_beat()
    _rig, _accents, pops = engine._hit_fixture_sets()
    assert pops, "the rig has room-facing pars to pop"
    assert engine._smart_hits_input(beat).pops == []
    show.step("drop", energy=0.9, bass=0.9)
    show.step("drop", energy=0.9, bass=0.9)
    assert engine._smart_hits_input(engine.group_dimmer_beat()).pops == pops


def _build_then_drop(style):
    """The D11 build-and-drop programme, played in a venue style."""
    show = Show(_wash_rig(), bpm=128.0, strobe_enabled=True, accessibility_mode="performance")
    engine = show.engine
    engine.strobe_safety.set_enabled(True)
    engine.set_venue_style(style)
    frames, phases = [], set()
    drop_on, target = False, None
    for _ in range(int(30 * FPS)):
        beats = float(engine._clock_beats)
        plan = engine.smart_hits.plan
        if plan is not None:
            phases.add(plan.phase)
            if plan.source != "reactive":
                target = plan.target_beat
        if target is not None and not drop_on and beats + DT / show.beat_s + 0.05 >= target:
            drop_on = True
        if drop_on:
            show.step("drop" if engine.smart_hits.counts[H.DROP] or style == "stage" else "buildup",
                      energy=0.9, bass=0.95, high=0.75, flux=0.4, programme=0.85)
        else:
            show.step("buildup", energy=0.4 + 0.006 * show.i / FPS * 4, bass=0.2,
                      high=0.6 if (show.i // 3) % 2 == 0 else 0.35, flux=0.25, programme=0.7)
        frames.append(({fid: f.dimmer for fid, f in engine.fixtures.fixtures.items()}, list(show.wire or [])))
        if drop_on and len(frames) > 25 * FPS:
            break
    return show, frames, phases


def test_club_mode_allows_full_black_before_the_drop():
    show, frames, phases = _build_then_drop("club")
    assert "black" in phases
    assert any(all(level == 0.0 for level in dimmers.values()) for dimmers, _w in frames)


def test_stage_mode_has_no_blackout_no_strobe_smooth_fades_and_a_key_light_floor():
    show, frames, phases = _build_then_drop("stage")
    engine = show.engine
    assert not ({"drain", "black"} & phases), phases
    assert not engine.strobe_armed()
    assert engine.strobe_safety_status()["strobing"] is False
    floor = B.STAGE_KEY_FLOOR
    step = DT / B.STAGE_FADE_S + 1e-9
    for k, (dimmers, wire) in enumerate(frames[1:], start=1):
        # Every pars here is room-facing bed: the key light.
        assert all(level >= floor - 1e-9 for level in dimmers.values()), (k, dimmers)
        assert all(abs(level - frames[k - 1][0][fid]) <= step for fid, level in dimmers.items()), k
        if wire:
            assert all(wire[8 * i] >= int(floor * 255) - 1 for i in range(8)), (k, wire[:64:8])
    assert engine.smart_hits.counts[H.DROP] <= 1   # a drop may still be hit, but faded


def test_switching_to_stage_mid_drain_lets_the_blackout_glide_back():
    show = Show(_wash_rig(), bpm=128.0)
    engine = show.engine
    engine.smart_hits.plan = H.DropPlan(target_beat=float(engine._clock_beats) + 8.0, source="build",
                                        confidence=0.9, phase="drain", fixtures=tuple(engine.fixtures.fixtures))
    engine.set_venue_style("stage")
    assert engine.smart_hits.plan is None


def test_club_frames_and_stage_frames_stay_well_under_50_ms_on_200_fixtures():
    for style in ("club", "stage"):
        show = Show(_wash_rig(200))
        show.engine.set_venue_style(style)
        for k in range(int(4 * BAR_S * FPS)):
            show.step("verse", energy=0.6, high=0.6 if k % 20 < 3 else 0.3)
        costs = sorted(show.update_s[30:])
        assert statistics.median(costs) < 0.025, style
        # The 95th percentile, not the max: one scheduler stall under load is not the frame's cost.
        assert costs[int(0.95 * len(costs))] < 0.050, style
    # The decisions themselves, per frame.
    gov, budget, tier = B.ChangeGovernor(), B.RestraintBudget(), B.EnergyTier()
    t0 = time.perf_counter()
    for k in range(6000):
        bar = k // 60
        t = tier.observe(bar, 0.5)
        budget.update(DT, tier=t, section="verse", playing=True)
        gov.decide(section="verse", phrase=bar // 8, bar=bar, now=k * DT, tier=t)
        budget.allows(B.STROBE)
    assert (time.perf_counter() - t0) / 6000 < 0.0005


def test_the_status_reports_the_governor_the_venue_and_the_budget():
    manager, _ = create_venue_rig("club_night")
    show = Show(manager)
    for _ in range(int(3 * BAR_S * FPS)):
        show.step("verse")
    status = show.engine.busking_status()
    assert status["governor"]["last_change"]["kind"] == "section"
    assert status["governor"]["state"] in ("holding", "waiting for a phrase line")
    assert status["governor"]["energy_tier"] in ("calm", "mid", "high")
    assert status["venue"]["style"] == "club"
    assert 0.0 <= status["restraint"]["level"] <= 1.0
    assert status["governor"]["identities"]["verse"] == show.engine._rebuild_active_pattern
