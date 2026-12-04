"""
D11: smart automatic hits
=========================

Drops, impacts, snare/clap accents and pops placed by the show itself, with no
hit buttons: the drop is anticipated from the build and hit on the downbeat
after a true blackout, transients are debounced, accents walk the selection
order, and every hit fits the G2 flash limit. docs/DIMMER_EFFECTS.md, D11.
"""

import math
import statistics
import time

import pytest

from app.services.dmx.output_stage import OutputStage
from app.services.effects import dimmer_hits as H
from app.services.effects.dimmer_hits import AudioBlock, HitInput, SmartHits
from app.services.effects.dimmer_mix import DimmerMixer
from app.services.effects.effects_engine import EffectsConfig, EffectsEngine
from app.services.effects.fixture_groups import Fixture, FixtureGroupManager
from app.services.effects.group_dimmer import BumpSettings

FPS = 60.0
DT = 1.0 / FPS
BPM = 128.0
BEAT_S = 60.0 / BPM

VERSE = dict(energy=0.5, bass=0.45, mid=0.4, high=0.3, flux=0.05, programme=0.6)
SNARE = dict(energy=0.6, bass=0.45, mid=0.5, high=0.95, flux=0.4, programme=0.65)


# --- the director on its own ----------------------------------------------------


class Sim:
    """The director at 60 fps on a steady beat, mixed over a look through the
    real mixer, with the final levels fed back to the ledger as the engine does."""

    def __init__(self, rig, accents=None, pops=(), below=0.5, flash_hz=2.0, sensitivity=0.5,
                 enabled=True, accent_fixtures=None):
        self.hits = SmartHits()
        self.hits.configure(enabled=enabled, sensitivity=sensitivity, accent_fixtures=accent_fixtures)
        self.mixer = DimmerMixer()
        self.rig = list(rig)
        self.accents = list(accents if accents is not None else rig)
        self.pops = list(pops)
        self.below = below
        self.flash_hz = flash_hz
        self.i = 0
        self.frames = []   # (t, beats, final levels, frame)

    def step(self, audio=None, section="verse", predicted=None, block=True):
        t = self.i * DT
        beats = t / BEAT_S
        if block and audio is not None and self.i % 3 == 0:
            self.hits.feed(AudioBlock(t=t, **audio))
        pred = dict(predicted=False)
        if predicted is not None:
            pred = dict(predicted=True, predicted_confidence=predicted[1], predicted_seconds=predicted[0] - t)
        frame = self.hits.render(HitInput(
            now=t, beats=beats, bpm=BPM, flash_hz=self.flash_hz, section=section,
            rig=self.rig, accents=self.accents, pops=self.pops, **pred))
        below = self.below(t) if callable(self.below) else self.below
        base = {fid: below for fid in self.rig}
        mixed = self.mixer.mix(base, hits=frame.levels, hit_ceilings=frame.ceilings)
        final = {fid: mixed.get(fid, base[fid]) for fid in self.rig}
        self.hits.ledger.observe(t, final)
        self.frames.append((t, beats, final, frame))
        self.i += 1
        return final, frame

    def run(self, seconds, **kw):
        for _ in range(int(round(seconds * FPS))):
            self.step(**{k: (v(self.i * DT) if callable(v) and k == "audio" else v) for k, v in kw.items()})


def snare_on_backbeat(t):
    """A snare on beats 2 and 4, one block long, over a steady verse, from the
    second bar: the rig coming up from black at the start is a flash to the
    stage (and so to the ledger), and the first bar lets its window pass."""
    beat = t / BEAT_S
    if beat < 4.0:
        return dict(VERSE)
    phase = beat % 4.0
    on = any(abs(phase - b) < 0.07 for b in (1.0, 3.0))
    return dict(SNARE) if on else dict(VERSE)


def test_snare_accents_bump_the_next_slot_in_selection_order_not_by_id():
    rig = ["f2", "f4", "f7", "f9", "f1"]
    sim = Sim(rig, accents=["f7", "f2", "f9", "f4"], below=0.3)
    sim.run(4 * 4 * BEAT_S + 0.1, audio=snare_on_backbeat)
    accents = [r for r in sim.hits.history if r.kind == H.ACCENT]
    assert len(accents) >= 4
    # Each accent lights one slot, walking the selection 7, 2, 9, 4 (ids would be 2, 4, 7, 9).
    assert [r.fixtures for r in accents[:5]] == [("f7",), ("f2",), ("f9",), ("f4",), ("f7",)][:len(accents[:5])]
    # On the frame an accent fires only its slot is raised; the others keep the look.
    for t, _beats, final, frame in sim.frames:
        if frame.levels:
            lit = {fid for fid, level in frame.levels.items() if level > 0.3}
            assert len(lit) <= 1
            for fid in rig:
                if fid not in frame.levels:
                    assert final[fid] == 0.3
    # Every accent lands on a backbeat (2 or 4), within one block and a frame.
    for r in accents:
        phase = r.beat % 4.0
        assert min(abs(phase - 1.0), abs(phase - 3.0)) < 0.07 + (DT * 4) / BEAT_S


def test_a_dense_transient_stream_is_debounced_to_a_bounded_number_of_hits_per_bar():
    rig = [f"f{i}" for i in range(8)]
    sim = Sim(rig, below=0.3)

    lead = 2 * 4 * BEAT_S

    def stream(t):
        # Two bars of verse, then a transient on every other block: about ten
        # a second, 4-5 a beat.
        if t < lead:
            return dict(VERSE)
        return dict(SNARE) if int(round(t / DT)) % 6 == 0 else dict(VERSE)

    bars = 8
    sim.run(lead + bars * 4 * BEAT_S, audio=stream)
    total = sim.hits.counts[H.ACCENT]
    per_bar = {}
    for r in sim.hits.history:
        if r.kind == H.ACCENT:
            per_bar.setdefault(int(r.beat // 4), 0)
            per_bar[int(r.beat // 4)] += 1
    cap = H.accents_per_bar(0.5)
    assert total >= 1, "the stream was never hit at all"
    assert all(n <= cap for n in per_bar.values()), per_bar
    assert total <= cap * bars
    # Transients well beyond the hits: most were debounced, not fired.
    assert sim.hits.debounced + total < bars * 4 * 5
    # Spacing: never two accents less than ACCENT_MIN_BEATS apart.
    beats = [r.beat for r in sim.hits.history if r.kind == H.ACCENT]
    assert all(b - a >= H.ACCENT_MIN_BEATS - 1e-6 for a, b in zip(beats, beats[1:]))


def test_no_hit_of_any_kind_when_switched_off():
    rig = [f"f{i}" for i in range(6)]
    sim = Sim(rig, below=0.4, enabled=False)
    sim.run(4 * 4 * BEAT_S, audio=snare_on_backbeat, predicted=(4 * 4 * BEAT_S - 1.0, 0.95), section="buildup")
    assert all(not frame for _t, _b, _f, frame in sim.frames)
    assert all(final[fid] == 0.4 for _t, _b, final, _fr in sim.frames for fid in rig)
    assert sum(sim.hits.counts.values()) == 0 and sim.hits.last_hit is None


def drop_programme(t_drop):
    """A build (rising level, a snare roll on every other block) then the drop."""
    def audio(t):
        if t >= t_drop - 0.01:
            return dict(energy=0.9, bass=0.95, mid=0.7, high=0.75, flux=0.4, programme=0.85)
        k = int(round(t / DT))
        roll = (k // 3) % 2 == 0
        return dict(energy=0.4 + 0.15 * t / t_drop, bass=0.2, mid=0.35,
                    high=0.6 if roll else 0.35, flux=0.25, programme=0.7)
    return audio


def test_an_unconfirmed_drop_only_ever_takes_light_away():
    """A projection that never comes: drained and black, never hit, then the light glides back."""
    rig = [f"f{i}" for i in range(6)]
    t_drop = 16 * BEAT_S
    build = drop_programme(10_000.0)  # the drop never arrives
    sim = Sim(rig, below=0.6)
    for _ in range(int((t_drop + 3.0) * FPS)):
        t = sim.i * DT
        sim.step(audio=build(t), section="buildup", predicted=(t_drop, 0.9))
    assert sim.hits.counts[H.DROP] == 0 and sim.hits.cancelled_drops == 1
    finals = [f for _t, _b, f, _fr in sim.frames]
    assert all(level <= 0.6 + 1e-12 for f in finals for level in f.values())
    black = [f for t, _b, f, _fr in sim.frames if t_drop - BEAT_S + DT < t < t_drop]
    assert black and all(level == 0.0 for f in black for level in f.values())
    # Back to the look, gliding under the flash line, within a second.
    assert all(level == 0.6 for level in finals[-1].values())
    rises = [b[fid] - a[fid] for a, b in zip(finals, finals[1:]) for fid in rig]
    assert max(rises) <= H.RELEASE_PER_S * DT + 1e-9


def test_with_no_flash_budget_there_is_no_drain_no_blackout_and_no_hit():
    rig = [f"f{i}" for i in range(4)]
    t_drop = 16 * BEAT_S
    audio = drop_programme(t_drop)
    sim = Sim(rig, below=0.5, flash_hz=0.0)
    for _ in range(int((t_drop + 1.0) * FPS)):
        t = sim.i * DT
        sim.step(audio=audio(t), section="buildup", predicted=(t_drop, 0.9))
    assert sim.hits.counts[H.DROP] == 0
    assert all(final[fid] == 0.5 for _t, _b, final, _fr in sim.frames for fid in rig)


def test_the_drain_never_raises_a_fixture_under_a_chase():
    """Under a chase the drain holds every fixture at or under its level of the frame before."""
    rig = [f"f{i}" for i in range(4)]
    t_drop = 16 * BEAT_S

    def chase(t):
        return 1.0 if int(t / (BEAT_S / 2)) % 2 == 0 else 0.0

    audio = drop_programme(t_drop)
    sim = Sim(rig, below=chase)
    for _ in range(int((t_drop - DT) * FPS)):
        t = sim.i * DT
        sim.step(audio=audio(t), section="buildup", predicted=(t_drop, 0.9))
    drained = [(t, f) for t, _b, f, fr in sim.frames if fr.ceilings]
    assert drained, "the drain never started"
    start = drained[0][0]
    assert t_drop - start >= 1.1, "the drain must cover a whole flash window"
    for (_ta, a), (_tb, b) in zip(drained, drained[1:]):
        assert all(b[fid] <= a[fid] + 1e-12 for fid in rig)


# --- through the engine and the real output stage ------------------------------------


def _rig():
    manager = FixtureGroupManager()
    fixtures = [
        Fixture(id=f"rf{i}", name=f"Par {i}", dmx_address=1 + 8 * i, x=float((i * 3) % 8), z=float(i % 2),
                fixture_type="wash", pan_range=0.0, tilt_range=0.0,
                channels={"dimmer": 0, "red": 1, "green": 2, "blue": 3})
        for i in range(8)
    ]
    # Two pars with no dimmer: their colour is their level (the virtual dimmer).
    fixtures += [
        Fixture(id=f"rgb{j}", name=f"Rgb {j}", dmx_address=101 + 3 * j, x=float(j), z=2.0,
                fixture_type="led_par", pan_range=0.0, tilt_range=0.0,
                channels={"red": 0, "green": 1, "blue": 2})
        for j in range(2)
    ]
    manager.add_fixtures(fixtures)
    return manager


LIGHT_SLOTS = {**{f"rf{i}": [8 * i] for i in range(8)},
               **{f"rgb{j}": [100 + 3 * j, 101 + 3 * j, 102 + 3 * j] for j in range(2)}}


class Show:
    """An engine on a steady, locked 128 BPM clock, its frames through a real OutputStage."""

    def __init__(self, hits=True, **config):
        self.engine = EffectsEngine(EffectsConfig(fps=FPS, auto_mode=True, strobe_enabled=False, **config))
        self.engine.set_fixture_manager(_rig())
        self.engine.smart_hits.configure(enabled=hits)
        # A hand-stepped clock: the tempo is the test's, not the comb's.
        self.engine._beat_clock_observe = lambda *a, **k: None
        self.stage = OutputStage()
        self.engine.attach_output_stage(self.stage)
        self.sent = {}
        self.engine.set_dmx_callback(lambda u, frame: self.sent.__setitem__(u, list(frame)))
        self.i = 0
        self.frames = []   # (t, beats, dimmers, wire)
        self.update_s = []
        self.limited_at = []  # engine times of frames the stage had to slow

    def step(self, audio, section):
        engine = self.engine
        engine._force_section(section, 1e9)
        engine._clock_locked = True
        engine._clock_period = BEAT_S
        if self.i % 3 == 0:
            a = dict(audio)
            engine.update_audio(energy=a["energy"], bass=a["bass"], mid=a["mid"], high=a["high"],
                                spectral_flux=a["flux"], bpm=BPM, programme_level=a["programme"])
        t0 = time.perf_counter()
        engine.update(DT)
        self.update_s.append(time.perf_counter() - t0)
        before = self.stage.limited_frames
        wire = self.stage.process({0: self.sent[0]}, now=self.i * DT)[0]
        if self.stage.limited_frames > before:
            self.limited_at.append(float(engine.time))
        self.frames.append((float(engine.time), float(engine._clock_beats),
                            {fid: f.dimmer for fid, f in engine.fixtures.fixtures.items()}, list(wire)))
        self.i += 1


BLOCK_S = 3 * DT  # an analysis block every third frame, about 20 a second


@pytest.mark.parametrize("audio_lead_beats, bound_s", [
    # The drop's first block a touch ahead of the clock's beat: the hit fires on
    # the frame that crosses the downbeat.
    (0.05, 0.050),
    # The drop's audio starts exactly on the beat: the hit waits for the first
    # block of it, so it is at most one block and a frame late.
    (0.0, BLOCK_S + DT + 1e-6),
])
def test_build_then_drop_hits_the_whole_rig_on_the_downbeat_after_a_true_blackout(audio_lead_beats, bound_s):
    show = Show()
    engine = show.engine
    plan_target = None
    drop_on = False
    seconds = 30.0
    for _ in range(int(seconds * FPS)):
        beats = float(engine._clock_beats)
        plan = engine.smart_hits.plan
        if plan is not None and plan.source != "reactive":
            plan_target = plan.target_beat
        # `beats` is the clock before this frame's update; the update moves it on by one frame.
        if plan_target is not None and not drop_on and beats + DT / BEAT_S + audio_lead_beats >= plan_target:
            drop_on = True
        audio = (dict(energy=0.9, bass=0.95, mid=0.7, high=0.75, flux=0.4, programme=0.85) if drop_on else
                 dict(energy=0.4 + 0.006 * show.i / FPS * 4, bass=0.2, mid=0.35,
                      high=0.6 if (show.i // 3) % 2 == 0 else 0.35, flux=0.25, programme=0.7))
        show.step(audio, "drop" if drop_on and engine.smart_hits.counts[H.DROP] else "buildup")
        if engine.smart_hits.counts[H.DROP] and show.i > 0 and len(show.frames) > int((seconds - 4) * FPS):
            break

    hits = engine.smart_hits
    assert hits.counts[H.DROP] == 1, hits.status()
    record = hits.last_drop
    target = record.beat
    assert record.source in ("build", "predicted")
    assert set(record.fixtures) == set(LIGHT_SLOTS)  # the whole rig

    # The hit waits for the audio to confirm the drop: the analysis blocks come
    # about 20 times a second (every third frame here), so it lands on the
    # crossing frame, or on the first block of the drop after it.
    crossing = next(k for k, (_t, b, _d, _w) in enumerate(show.frames) if b >= target - 1e-9)
    t_beat = show.frames[crossing - 1][0] + (target - show.frames[crossing - 1][1]) * BEAT_S
    full = min(1.0, engine.config.audience_intensity_cap)
    lit = next(k for k in range(crossing, len(show.frames))
               if all(show.frames[k][2][fid] == pytest.approx(full) for fid in LIGHT_SLOTS))
    t_hit, _b, dimmers, wire = show.frames[lit]
    assert t_hit - t_beat < bound_s, (t_hit - t_beat, bound_s)
    assert 0.0 <= record.late_ms < bound_s * 1000.0
    for fid, slots in LIGHT_SLOTS.items():
        if fid.startswith("rf"):
            assert wire[slots[0]] >= 250, (fid, wire[slots[0]])
        else:
            # No dimmer: full level is the full hue, whose brightest byte is its own.
            assert max(wire[s] for s in slots) >= 120, (fid, [wire[s] for s in slots])

    # The beat before it (and any frame waiting for the confirmation): every
    # fixture exactly 0.0, and DMX 0 on every light byte (the dimmer, and every
    # colour byte of a par with no dimmer).
    black = [show.frames[k] for k in range(lit) if target - 1.0 + 1e-6 < show.frames[k][1]]
    assert len(black) >= int(BEAT_S * FPS) - 2
    for _t, _b, dimmers, wire in black:
        assert all(dimmers[fid] == 0.0 for fid in LIGHT_SLOTS)
        assert all(wire[s] == 0 for slots in LIGHT_SLOTS.values() for s in slots)
    # Before the blackout the build was lit, so this was a real blackout-then-hit.
    assert max(show.frames[crossing - int(4 * BEAT_S * FPS)][2].values()) > 0.0
    assert show.frames[lit - 1][2]["rf0"] == 0.0
    # The stage never had to slow the hit, nor anything in the flash window
    # around it. (Earlier in the build, D5 stepping its chase up mid-bar is
    # limited a few times on this synthetic signal with or without D11.)
    assert not [t for t in show.limited_at if abs(t - t_hit) <= 1.2], show.limited_at


def _night(hits: bool) -> Show:
    """Accents over D5's verse, then a build with a rising chase, the drop and its groove."""
    show = Show(hits=hits)
    engine = show.engine
    for _ in range(int(10 * FPS)):
        show.step(snare_on_backbeat(show.i * DT), "verse")
    drop_on = False
    target = None
    for _ in range(int(22 * FPS)):
        plan = engine.smart_hits.plan
        if plan is not None and plan.source != "reactive":
            target = plan.target_beat
        if not hits and target is None and float(engine._clock_beats) >= 52.0 - 0.05:
            drop_on = True  # the same drop instant the hits found
        if target is not None and float(engine._clock_beats) + 0.05 >= target:
            drop_on = True
        audio = (dict(energy=0.9, bass=0.95, mid=0.7, high=0.75, flux=0.4, programme=0.85) if drop_on else
                 dict(energy=0.4 + 0.03 * (show.i / FPS - 10.0), bass=0.2, mid=0.35,
                      high=0.6 if (show.i // 3) % 2 == 0 else 0.35, flux=0.25, programme=0.7))
        show.step(audio, "drop" if drop_on else "buildup")
    return show


def test_output_stays_inside_the_flash_limit_through_a_night_of_hits():
    """No hit ever needs the stage to slow a rise: no limited frame within a flash
    window of any hit, and no more limited frames with the hits than without them.

    This synthetic build steps D5's chase up mid-bar, which the stage limits a few
    times with or without D11 (that is D5's own fit at a tempo change, not a hit).
    """
    show = _night(True)
    engine = show.engine
    hits = engine.smart_hits
    assert hits.counts[H.DROP] == 1, hits.status()
    # Here D5 runs on every fixture and spends the flash budget, so an accent
    # that would leave none for it is skipped and counted, never fired over it.
    assert hits.counts[H.ACCENT] + hits.skipped_for_flash_limit >= 4, hits.status()
    for record in hits.history:
        near = [t for t in show.limited_at if abs(t - record.t) <= 1.2]
        assert not near, (record.kind, record.t, near)
    without = _night(False)
    assert len(show.limited_at) <= len(without.limited_at), (show.limited_at, without.limited_at)
    assert not engine.strobe_safety.enabled  # D8: still no strobe


def test_switched_off_the_engine_places_no_hit_while_on_the_same_night_does():
    def night(hits):
        # D5 off, so its chase does not spend the accents' flash budget.
        show = Show(hits=hits, auto_dimmer_effects=False)
        for _ in range(int(8 * FPS)):
            show.step(snare_on_backbeat(show.i * DT), "verse")
        return show

    off = night(False)
    assert sum(off.engine.smart_hits.counts.values()) == 0
    assert off.engine.smart_hits.last_hit is None
    assert off.engine.smart_hits_status()["engaged"] is False
    on = night(True)
    assert on.engine.smart_hits.counts[H.ACCENT] >= 1
    assert on.engine.smart_hits_status()["engaged"] is True


def test_accents_walk_the_selection_order_on_the_wire():
    """D5 off (so it spends no flash budget), accent fixtures chosen as rf6, rf1, rf4, rf3:
    each backbeat lifts the next of them to full on the wire, and only it."""
    show = Show(auto_dimmer_effects=False)
    show.engine.set_smart_hits(accent_fixture_ids=["rf6", "rf1", "rf4", "rf3"])
    for _ in range(int(4 * 4 * BEAT_S * FPS)):
        show.step(snare_on_backbeat(show.i * DT), "verse")
    accents = [r for r in show.engine.smart_hits.history if r.kind == H.ACCENT]
    assert [r.fixtures for r in accents[:4]] == [("rf6",), ("rf1",), ("rf4",), ("rf3",)]
    for r in accents[:4]:
        k = next(k for k, f in enumerate(show.frames) if f[0] >= r.t - 1e-9)
        wire = show.frames[k][3]
        (fid,) = r.fixtures
        assert wire[LIGHT_SLOTS[fid][0]] >= 250, (fid, wire[LIGHT_SLOTS[fid][0]])
        assert show.frames[k][2][fid] == 1.0
    assert show.stage.limited_frames == 0


def test_a_steady_build_and_its_drop_never_need_the_stage_to_slow_a_rise():
    """A build whose level holds (the snare roll carries the confidence), so D5's
    chase never steps up mid-bar: the night has no limited frame at all."""
    show = Show()
    engine = show.engine
    target = None
    drop_on = False
    for _ in range(int(26 * FPS)):
        plan = engine.smart_hits.plan
        if plan is not None and plan.source != "reactive":
            target = plan.target_beat
        if target is not None and float(engine._clock_beats) + DT / BEAT_S + 0.05 >= target:
            drop_on = True
        audio = (dict(energy=0.9, bass=0.95, mid=0.7, high=0.75, flux=0.4, programme=0.85) if drop_on else
                 dict(energy=0.5, bass=0.2, mid=0.35, high=0.6 if (show.i // 3) % 2 == 0 else 0.35,
                      flux=0.25, programme=0.7))
        show.step(audio, "drop" if drop_on else "buildup")
    assert engine.smart_hits.counts[H.DROP] == 1, engine.smart_hits.status()
    assert show.stage.limited_frames == 0, show.limited_at


def test_a_projection_pointing_past_the_real_drop_lets_go_and_hits_reactively():
    """The build projects the drop two bars late. The detector names the real drop
    first: the drain is let go (no blackout over the real drop), and the drop is hit
    on the next downbeat instead of at the wrong target."""
    rig = [f"f{i}" for i in range(4)]
    wrong = 6 * 4 * BEAT_S          # projected: the 1 of bar 6, beat 24
    # The drain for it starts 3 beats ahead (beat 21); the detector names the
    # real, earlier drop at beat 21.5, mid-drain and 2.5 beats before the target.
    real_named = 21.5 * BEAT_S
    sim = Sim(rig, below=0.5)
    build = drop_programme(10_000.0)
    while sim.i * DT < real_named:
        sim.step(audio=build(sim.i * DT), section="buildup", predicted=(wrong, 0.9))
    named = sim.i
    assert sim.hits.plan is not None and sim.hits.plan.phase == "drain"
    while sim.i * DT < wrong + 2.0:
        sim.step(audio=dict(energy=0.9, bass=0.95, mid=0.7, high=0.75, flux=0.4, programme=0.85),
                 section="drop", predicted=None)
    drop = sim.hits.last_drop
    assert drop is not None and drop.source == "reactive"
    assert sim.hits.cancelled_drops == 1
    # The drain is let go on the naming frame: from there the rig only glides
    # back up and is never held at black through the real drop.
    after = [f for _t, _b, f, _fr in sim.frames[named:]]
    assert all(min(f.values()) > 0.0 for f in after)
    assert all(b[fid] >= a[fid] - 1e-12 for a, b in zip(after, after[1:]) for fid in rig
               if b[fid] < 0.5)  # rising back, never pulled down again


def test_a_drop_named_without_warning_is_hit_on_the_next_downbeat_without_a_blackout():
    rig = [f"f{i}" for i in range(4)]
    sim = Sim(rig, below=0.5)
    sim.run(4 * BEAT_S + 1.3 * BEAT_S, audio=lambda t: dict(VERSE), section="verse")
    named_at = sim.i
    sim.run(4 * BEAT_S, audio=lambda t: dict(energy=0.9, bass=0.95, mid=0.7, high=0.75, flux=0.4,
                                              programme=0.85), section="drop")
    drop = sim.hits.last_drop
    assert drop is not None and drop.source == "reactive"
    assert drop.beat == 8.0  # the next bar line after the detector named it (beat 5.3)
    assert all(not fr.ceilings for _t, _b, _f, fr in sim.frames[named_at:])  # no blackout
    k = next(k for k, f in enumerate(sim.frames) if f[1] >= 8.0)
    assert all(level == 1.0 for level in sim.frames[k][2].values())


def test_added_latency_is_one_frame_and_a_200_fixture_frame_costs_well_under_50_ms():
    # Latency: the snare block arrives with one update_audio; the next emitted frame has the bump.
    sim = Sim([f"f{i}" for i in range(4)], below=0.2)
    sim.run(4 * BEAT_S, audio=lambda t: dict(VERSE))
    t_onset = sim.i * DT
    sim.hits.feed(AudioBlock(t=t_onset, **SNARE))
    final, frame = sim.step(audio=None)
    assert sim.hits.last_hit is not None and sim.hits.last_hit.kind == H.ACCENT
    assert sim.hits.last_hit.t - t_onset <= DT + 1e-9
    assert max(final.values()) == 1.0

    # Cost: the director, the mix and the ledger on 200 fixtures, frame by frame.
    rig = [f"f{i}" for i in range(200)]
    big = Sim(rig, accents=rig[::2], pops=rig[:20], below=0.5)
    t_drop = 16 * BEAT_S
    audio = drop_programme(t_drop)
    costs = []
    for _ in range(int((t_drop + 2.0) * FPS)):
        t = big.i * DT
        t0 = time.perf_counter()
        big.step(audio=audio(t), section="buildup", predicted=(t_drop, 0.9))
        costs.append(time.perf_counter() - t0)
    assert big.hits.counts[H.DROP] == 1
    assert max(costs) < 0.050
    assert statistics.median(costs) < 0.010


def test_the_engine_frame_with_hits_stays_fast():
    show = Show()
    for _ in range(int(6 * FPS)):
        show.step(snare_on_backbeat(show.i * DT), "verse")
    assert max(show.update_s[60:]) < 0.050
    assert math.isfinite(statistics.median(show.update_s))


def test_an_operator_group_on_ltp_keeps_its_fixtures_and_strobes_are_never_hit():
    show = Show()
    show.engine.group_dimmers.start("mine", ["rf0", "rf1"], BumpSettings(effect="beat_bump"))
    for _ in range(int(4 * FPS)):
        show.step(snare_on_backbeat(show.i * DT), "verse")
    rig, accents, _pops = show.engine._hit_fixture_sets(show.engine.group_dimmers.owned_fixtures())
    assert "rf0" not in rig and "rf1" not in rig
    assert all(r.fixtures and "rf0" not in r.fixtures for r in show.engine.smart_hits.history)
    status = show.engine.smart_hits_status()
    assert status["accent_order"] == [f for f in accents]


def test_stop_all_fx_switches_the_hits_off_and_a_drain_glides_back():
    show = Show()
    show.engine.smart_hits.plan = H.DropPlan(target_beat=1e6, source="build", confidence=1.0, phase="black",
                                             fixtures=tuple(LIGHT_SLOTS))
    result = show.engine.stop_all_fx()
    assert result["smart_hits_enabled"] is False and result["smart_hits_were_on"] is True
    assert show.engine.smart_hits.plan is None and show.engine.smart_hits._release


def test_settings_validation():
    hits = SmartHits()
    with pytest.raises(ValueError):
        hits.configure(sensitivity=1.2)
    with pytest.raises(ValueError):
        hits.configure(sensitivity=float("nan"))
    hits.configure(sensitivity=1.0, accent_fixtures=["b", "a", "b"])
    assert hits.settings.sensitivity == 1.0 and hits.settings.accent_fixtures == ["b", "a"]
    assert H.onset_threshold(1.0) < H.onset_threshold(0.5) < H.onset_threshold(0.0)
    assert H.drop_gate(1.0) < H.drop_gate(0.0)
