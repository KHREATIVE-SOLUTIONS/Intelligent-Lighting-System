"""D10 move in black: a dark head moves at once, a lit head waits for a dark
moment (or glides after the wait), intensity is never delayed, and a frame
stays cheap. docs/DIMMER_EFFECTS.md."""

import statistics
import time

import pytest

from app.services.dmx.output_stage import OutputStage
from app.services.effects import live_library, live_moves
from app.services.effects.effects_engine import EffectsConfig, EffectsEngine
from app.services.effects.fixture_groups import Fixture, FixtureGroupManager
from app.services.effects.group_dimmer import BumpSettings
from app.services.effects.move_in_black import HeldLook, MoveInBlack
from tests.musical import metrics as M

FPS = 60.0
DT = 1.0 / FPS
CHANNELS = {"pan": 0, "pan_fine": 1, "tilt": 2, "tilt_fine": 3, "dimmer": 4, "red": 5, "green": 6, "blue": 7}
LOOK_A = "columns_hold"
LOOK_B = "centre_hold"


def _heads(n=6, spacing=1.6):
    manager = FixtureGroupManager()
    manager.add_fixtures([
        Fixture(id=f"mh{i}", name=f"Head {i}", dmx_address=1 + 8 * i, x=(i - (n - 1) / 2.0) * spacing,
                y=6.0, z=0.0, fixture_type="moving_head", channels=dict(CHANNELS))
        for i in range(n)
    ])
    return manager


def _engine(manager, monkeypatch, look, stage=None):
    engine = EffectsEngine(EffectsConfig(fps=FPS, auto_mode=True, movement_enabled=True, dimmer_enabled=True,
                                         look_seed=1))
    engine.config.auto_dimmer_effects = False   # the operator layer alone sets intensity here
    engine.set_fixture_manager(manager)
    if stage is not None:
        engine.attach_output_stage(stage)
    sent = {}
    engine.set_dmx_callback(lambda u, frame: sent.__setitem__(u, list(frame)))
    # The look library always names the test's look: a still position, so where
    # a head is shows which look it is on.
    monkeypatch.setattr(live_library, "movement_of", lambda chosen: (look["name"], 1.0, 1.0))
    return engine, sent


def _drive(engine, levels):
    """Intensity is the operator layer's, set per head by `levels[fid]` (LTP: exactly that)."""
    ids = list(engine.fixtures.fixtures)
    engine.group_dimmers.start("heads", ids, BumpSettings())
    engine.group_dimmers.render_groups = lambda beat, now: {"heads": {fid: levels[fid] for fid in ids}}


def _run(engine, sent, stage, frames, before_frame=None, start=0):
    """Play frames; returns per frame {fid: (dimmer, position bytes, dimmer byte, pan, tilt)}."""
    rows = []
    clock = M._Clock()
    with M.virtual_clock(clock):
        for i in range(start, start + frames):
            clock.t = (i + 1) / FPS
            if before_frame is not None:
                before_frame(i)
            engine.update_audio(energy=0.6, bass=0.5, mid=0.3, high=0.2, is_beat=(i % 28 == 0),
                                beat_number=i // 28, bpm=128.0)
            engine.update(delta_time=DT)
            out = stage.process({0: sent[0]}, now=i * DT)[0] if stage is not None else sent[0]
            row = {}
            for fid, f in engine.fixtures.fixtures.items():
                base = f.dmx_address - 1
                position = tuple(out[base + CHANNELS[c]] for c in ("pan", "pan_fine", "tilt", "tilt_fine"))
                row[fid] = (f.dimmer, position, out[base + CHANNELS["dimmer"]], f.pan, f.tilt, engine._rebuild_look_movement)
            rows.append(row)
    return rows


def _change_frame(rows):
    return next(i for i, row in enumerate(rows) if next(iter(row.values()))[5] == LOOK_B)


def _settled(rows, fid, i):
    return rows[i][fid][3], rows[i][fid][4]


def _moving_heads(rows, change, end):
    """Heads whose position under look A and look B really differs."""
    out = []
    for fid in rows[0]:
        a, b = _settled(rows, fid, change - 1), _settled(rows, fid, end)
        if abs(a[0] - b[0]) + abs(a[1] - b[1]) > 3.0:
            out.append(fid)
    return out


def _play_change(monkeypatch, dark_ids, stage=None, mib=True, dark_after=None):
    """Look A for 3 s with every head lit, then look B (a new section), with `dark_ids` at 0.

    `dark_after`: frames after the change at which the dark heads light again.
    """
    manager = _heads()
    look = {"name": LOOK_A}
    engine, sent = _engine(manager, monkeypatch, look, stage)
    engine.set_move_link(mib_enabled=mib)
    levels = {fid: 1.0 for fid in manager.fixtures}
    _drive(engine, levels)
    state = {"change_at": None}

    def before(i):
        if i == 0:
            engine._force_section("verse", 1e9)
        if i == 180:
            look["name"] = LOOK_B
            engine._force_section("chorus", 1e9)
        if state["change_at"] is None and engine._rebuild_look_movement == LOOK_B:
            state["change_at"] = i
        for fid in dark_ids:
            lit_again = dark_after is not None and state["change_at"] is not None \
                and i >= state["change_at"] + dark_after
            levels[fid] = 1.0 if (i < 179 or lit_again) else 0.0

    rows = _run(engine, sent, stage, 600, before)
    return engine, rows


def test_a_dark_head_takes_its_new_position_on_a_frame_its_dimmer_reads_exactly_zero(monkeypatch):
    stage = OutputStage()
    dark = ["mh0", "mh1", "mh4", "mh5"]
    engine, rows = _play_change(monkeypatch, dark, stage=stage, dark_after=90)
    change = _change_frame(rows)
    moving = [fid for fid in _moving_heads(rows, change, len(rows) - 1) if fid in dark]
    assert moving, "the two looks have to put these heads in different places"
    for fid in moving:
        before = rows[change - 1][fid][1]
        first_move = next(i for i in range(change, len(rows)) if rows[i][fid][1] != before)
        # The very frame the new look is asked for: the head is dark on the wire and starts to move.
        assert first_move == change, (fid, first_move, change)
        assert rows[first_move][fid][0] == 0.0 and rows[first_move][fid][2] == 0
        # Its intensity rises only later, and the position was on its way before that.
        first_lit = next(i for i in range(change, len(rows)) if rows[i][fid][2] > 0)
        assert first_lit > first_move
    assert engine.move_in_black.moved_in_black >= len(moving)


def test_a_lit_head_is_not_snapped_it_waits_for_a_dark_moment_or_glides_after_the_wait(monkeypatch):
    stage = OutputStage()
    engine, rows = _play_change(monkeypatch, dark_ids=[], stage=stage)
    change = _change_frame(rows)
    moving = _moving_heads(rows, change, len(rows) - 1)
    assert moving
    max_pan = live_moves.MAX_PAN_DEG_PER_S / FPS + 1e-6
    max_tilt = live_moves.MAX_TILT_DEG_PER_S / FPS + 1e-6
    for fid in moving:
        held_at = rows[change - 1][fid][1]
        first_move = next(i for i in range(change, len(rows)) if rows[i][fid][1] != held_at)
        # It keeps its look, lit, for the wait: 2 beats (0.94 s at 128 BPM), or
        # 2 s if the beat clock were not running, and not much longer.
        assert first_move - change >= int(0.9 * FPS), (fid, first_move - change)
        assert first_move - change <= int(2.1 * FPS) + 1, (fid, first_move - change)
        assert all(rows[i][fid][2] > 0 for i in range(change, first_move))  # lit the whole time
        # Then it glides: never faster than a head can turn.
        for i in range(change, len(rows)):
            assert abs(rows[i][fid][3] - rows[i - 1][fid][3]) <= max_pan
            assert abs(rows[i][fid][4] - rows[i - 1][fid][4]) <= max_tilt
    assert engine.move_in_black.moved_after_wait >= len(moving)


def test_switched_off_a_lit_head_glides_at_once_as_before(monkeypatch):
    engine, rows = _play_change(monkeypatch, dark_ids=[], mib=False)
    change = _change_frame(rows)
    for fid in _moving_heads(rows, change, len(rows) - 1):
        held_at = rows[change - 1][fid][1]
        first_move = next(i for i in range(change, len(rows)) if rows[i][fid][1] != held_at)
        assert first_move == change
    assert engine.move_in_black.status()["waiting"] == 0


def test_move_in_black_never_touches_intensity(monkeypatch):
    """The same show with move in black on and off: the dimmer bytes are identical, frame for frame."""
    dimmers = {}
    for mib in (True, False):
        _, rows = _play_change(monkeypatch, dark_ids=["mh0", "mh5"], stage=OutputStage(), mib=mib, dark_after=40)
        dimmers[mib] = [{fid: r[2] for fid, r in row.items()} for row in rows]
    assert dimmers[True] == dimmers[False]


def test_off_heads_read_exactly_dmx_zero_through_a_change(monkeypatch):
    _, rows = _play_change(monkeypatch, dark_ids=["mh1", "mh3"], stage=OutputStage(), dark_after=60)
    zeros = [(row[fid][0], row[fid][2]) for row in rows for fid in row if row[fid][0] == 0.0]
    assert zeros and all(byte == 0 for _, byte in zeros)


def test_the_wait_is_counted_in_beats_and_ends_by_itself_on_a_stopped_clock():
    mib = MoveInBlack()
    mib.configure(max_wait_beats=2.0)
    mib.hold("a", HeldLook(pattern="x", since_beats=10.0, since_time=100.0))
    assert mib.resolve({"a": 0.5}, 1.0, 11.9, 100.5) == ([], [])
    assert mib.resolve({"a": 0.5}, 1.0, 12.0, 100.6) == ([], ["a"])
    mib.hold("b", HeldLook(pattern="x", since_beats=10.0, since_time=100.0))
    # The beat clock stopped: the wait still ends, after max_wait seconds.
    assert mib.resolve({"b": 0.5}, 1.0, 10.0, 102.0) == ([], ["b"])
    mib.hold("c", HeldLook(pattern="x", since_beats=10.0, since_time=100.0))
    # A master at zero is dark too.
    assert mib.resolve({"c": 0.9}, 0.0, 10.1, 100.1) == (["c"], [])


def test_settings_are_validated_and_off_releases_every_head():
    mib = MoveInBlack()
    assert mib.settings.mib_enabled and mib.settings.max_wait_beats == 2.0 and mib.settings.link_enabled
    for bad in (0.0, 0.1, 17.0, float("nan"), "soon"):
        with pytest.raises(ValueError):
            mib.configure(max_wait_beats=bad)
    assert mib.settings.max_wait_beats == 2.0
    mib.hold("a", HeldLook(pattern="x"))
    mib.configure(mib_enabled=False)
    assert mib.waiting() == []
    mib.hold("a", HeldLook(pattern="x"))
    assert mib.waiting() == []  # off: nothing is held


def test_what_d10_adds_to_a_200_head_frame_stays_under_50_ms(monkeypatch):
    """A ripple movement, a linked chase and a linked wave on 100 heads each, and a look change that
    holds heads in black. Timed on every frame, including the ones that build the link's flash fit:
    the group effects with the link, the move in black stage and the wave snapshot.

    Not the whole frame: taking a new look on 200 heads already costs about 180 ms once (the
    look's head-speed fit, `live_looks.peak_rates`, cached after), with or without D10."""
    from app.services.effects import movement_link as ML
    added = {"t": 0.0}

    def timed(fn):
        def wrapper(*a, **kw):
            t0 = time.perf_counter()
            try:
                return fn(*a, **kw)
            finally:
                added["t"] += time.perf_counter() - t0
        return wrapper

    monkeypatch.setattr(ML, "wave_of", timed(ML.wave_of))
    manager = FixtureGroupManager()
    manager.add_fixtures([
        Fixture(id=f"mh{i}", name=f"Head {i}", dmx_address=1 + 8 * (i % 60), universe=i // 60,
                x=float(i % 20) - 10.0, y=6.0, z=float(i // 20), fixture_type="moving_head",
                channels=dict(CHANNELS))
        for i in range(200)
    ])
    look = {"name": "columns_tilt_ripple"}
    stage = OutputStage()
    engine, sent = _engine(manager, monkeypatch, look, stage)
    ids = list(manager.fixtures)
    engine.group_dimmers.start("chase", ids[:100], BumpSettings(effect="chase", link=True), start_beat=0.0)
    engine.group_dimmers.start("wave", ids[100:], BumpSettings(effect="wave", link=True), start_beat=0.0)
    engine._apply_group_dimmers = timed(engine._apply_group_dimmers)
    engine._apply_move_in_black = timed(engine._apply_move_in_black)
    clock = M._Clock()
    times = []
    held_frames = 0
    with M.virtual_clock(clock):
        for i in range(360):
            clock.t = (i + 1) / FPS
            if i == 0:
                engine._force_section("verse", 1e9)
            if i == 180:
                look["name"] = "fan_tilt_ripple"
                engine._force_section("chorus", 1e9)
            # Backlog #65: a flat hand-driven level never locks the beat clock
            # since #59 (no comb peak), and unlocked the change governor moves
            # every two bars, re-holding the heads in black. Hold the lock, as
            # a playing show has it (test_dimmer_auto._play does the same).
            engine._clock_locked = True
            engine.update_audio(energy=0.6, bass=0.5, is_beat=(i % 28 == 0), beat_number=i // 28, bpm=128.0)
            added["t"] = 0.0
            engine.update(delta_time=DT)
            stage.process({u: sent[u] for u in sent}, now=i * DT)
            times.append(added["t"])
            held_frames += bool(engine.move_in_black.held)
    assert held_frames > 0, "heads waited in black"
    assert any(row["state"] == "linked" for row in engine.move_link_status()["linked"])
    assert max(times) < 0.050, max(times)


def test_the_stage_adds_well_under_50_ms_on_a_200_head_frame(monkeypatch):
    manager = FixtureGroupManager()
    manager.add_fixtures([
        Fixture(id=f"mh{i}", name=f"Head {i}", dmx_address=1 + 8 * (i % 60), universe=i // 60,
                x=float(i % 20) - 10.0, y=6.0, z=float(i // 20), fixture_type="moving_head",
                channels=dict(CHANNELS))
        for i in range(200)
    ])
    look = {"name": LOOK_A}
    engine, sent = _engine(manager, monkeypatch, look, OutputStage())
    levels = {fid: (0.0 if int(fid[2:]) % 2 else 1.0) for fid in manager.fixtures}
    _drive(engine, levels)
    clock = M._Clock()
    stage_times = []
    with M.virtual_clock(clock):
        for i in range(240):
            clock.t = (i + 1) / FPS
            if i == 60:
                look["name"] = LOOK_B
                engine._force_section("chorus", 1e9)
            engine.update_audio(energy=0.6, bass=0.5, is_beat=(i % 28 == 0), beat_number=i // 28, bpm=128.0)
            engine.update(delta_time=DT)
            # Time the D10 stage on its own with a full set of heads waiting.
            for fid in manager.fixtures:
                engine.move_in_black.hold(fid, HeldLook(pattern=LOOK_A, since_beats=1e9, since_time=1e9))
            t0 = time.perf_counter()
            engine._apply_move_in_black()
            stage_times.append(time.perf_counter() - t0)
            engine.move_in_black.release_all()
    assert max(stage_times) < 0.050
    assert statistics.median(stage_times) < 0.005
