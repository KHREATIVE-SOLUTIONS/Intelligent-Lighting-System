"""
Holding one look from the look library
======================================

The owner demo's showcase steps through the library's looks by name. A held
look must be taken by the live renderer the way the library's own choice is,
stay while the music moves on, come back off the way it went on (the look
from before put back), lapse by itself, and change nothing but the look: not
the auto mode, not the output.
"""

import dataclasses

import pytest

from app.services.demo.venue_presets import create_venue_rig
from app.services.effects import live_library as LB
from app.services.effects.effects_engine import EffectsConfig, EffectsEngine
from app.services.effects.look_library import LOOK_LIBRARY
from tests.musical import metrics as M

FPS = 60.0


def _engine(seed=4):
    engine = EffectsEngine(EffectsConfig(fps=FPS, auto_mode=True, movement_enabled=True, dimmer_enabled=True,
                                         strobe_enabled=False, look_seed=seed))
    manager, _ = create_venue_rig("club_night")
    engine.set_fixture_manager(manager)
    return engine


class _Stepper:
    """Steps the live renderer on the virtual clock, holding the section like an operator's button."""

    def __init__(self, engine, bpm=128.0):
        self.engine = engine
        self.bpm = bpm
        self.clock = M._Clock()
        self.i = 0

    def run(self, section, frames):
        looks = []
        beat_frames = max(1, int(round(3600.0 / self.bpm)))
        with M.virtual_clock(self.clock):
            self.engine._force_section(section, 1e9)
            for _ in range(frames):
                self.clock.t = (self.i + 1) / FPS
                self.engine.update_audio(energy=0.6, bass=0.5, mid=0.3, high=0.2,
                                         is_beat=(self.i % beat_frames == 0),
                                         beat_number=self.i // beat_frames, bpm=self.bpm)
                self.engine.update(delta_time=1.0 / FPS)
                looks.append(self.engine._rebuild_active_pattern)
                self.i += 1
        return looks


def _a_look_not_running(engine, section):
    """A library look not made for `section` and not the one running: plainly not the library's choice."""
    for look in LOOK_LIBRARY:
        if section not in look.sections and look.name != engine._rebuild_active_pattern:
            return look
    raise AssertionError("every look suits the section")


def test_a_held_look_is_taken_on_the_next_frame_as_the_library_would_take_it():
    engine = _engine()
    step = _Stepper(engine)
    step.run("verse", 120)
    look = _a_look_not_running(engine, "verse")

    assert engine.hold_look(look.name, 60.0) is True
    step.run("verse", 1)

    movement, speed, amp = LB.movement_of(look)
    assert engine._rebuild_active_pattern == look.name
    assert engine._rebuild_look_movement == movement
    assert engine._rebuild_look_speed == pytest.approx(speed)
    assert engine._rebuild_look_amp == pytest.approx(amp)
    # Fitted to the tempo when taken, like any look: the fit is for this movement.
    assert engine._rebuild_fit_key[0] == movement
    assert engine._look_library.current is look
    assert engine.look_hold_status()["look_held"] == look.name


def test_a_held_look_stays_through_new_sections_and_phrases():
    engine = _engine()
    step = _Stepper(engine)
    step.run("verse", 60)
    look = _a_look_not_running(engine, "drop")
    engine.hold_look(look.name, 120.0)

    # About five bars each at 128 BPM: new phrases and new sections, where the
    # library would otherwise choose again.
    looks = step.run("verse", 600) + step.run("drop", 600) + step.run("chorus", 600)
    assert set(looks) == {look.name}


def test_releasing_the_hold_puts_back_the_look_from_before():
    engine = _engine()
    step = _Stepper(engine)
    step.run("verse", 120)
    before = engine._rebuild_active_pattern
    assert LB.look_named(before) is not None

    first = _a_look_not_running(engine, "verse")
    engine.hold_look(first.name, 60.0)
    step.run("verse", 30)
    # Stepping on to another look keeps the original to come back to.
    second = next(l for l in LOOK_LIBRARY if l.name not in (first.name, before))
    engine.hold_look(second.name, 60.0)
    step.run("verse", 30)
    assert engine._rebuild_active_pattern == second.name

    assert engine.release_look() is True
    step.run("verse", 1)
    assert engine._rebuild_active_pattern == before
    assert engine._look_library.current is LB.look_named(before)
    assert engine.look_hold_status() == {"look_held": None, "look_hold_seconds_left": 0.0}
    assert engine.release_look() is False


def test_released_and_held_again_before_a_frame_still_restores_the_original():
    engine = _engine()
    step = _Stepper(engine)
    step.run("verse", 120)
    before = engine._rebuild_active_pattern
    look = _a_look_not_running(engine, "verse")
    engine.hold_look(look.name, 60.0)
    step.run("verse", 10)
    engine.release_look()
    engine.hold_look(look.name, 60.0)
    step.run("verse", 10)
    engine.release_look()
    step.run("verse", 1)
    assert engine._rebuild_active_pattern == before


def test_a_hold_nobody_renews_lapses_and_puts_back_the_look_from_before():
    engine = _engine()
    step = _Stepper(engine)
    step.run("verse", 120)
    before = engine._rebuild_active_pattern
    engine.hold_look(_a_look_not_running(engine, "verse").name, 2.0)
    step.run("verse", 60)
    assert engine.look_hold_status()["look_held"] is not None
    step.run("verse", 90)
    assert engine.look_hold_status()["look_held"] is None
    assert engine._rebuild_active_pattern == before


def test_a_hold_is_capped_and_an_unknown_look_is_refused():
    engine = _engine()
    assert engine.hold_look("no_such_look", 10.0) is False
    assert engine.look_hold_status()["look_held"] is None
    engine.hold_look(LOOK_LIBRARY[0].name, 1e9)
    assert engine.look_hold_status()["look_hold_seconds_left"] == pytest.approx(EffectsEngine.LOOK_HOLD_MAX_S)


def test_holding_a_look_changes_no_mode_and_no_output_switch():
    engine = _engine()
    step = _Stepper(engine)
    step.run("verse", 30)
    config_before = dataclasses.asdict(engine.config)
    def switches():
        # Running, the pro modules, and where the frames go (the DMX hand-off).
        return (engine.running, engine._pro_lighting_enabled, engine._dmx_callback, engine._release_callback)

    switches_before = switches()

    engine.hold_look(LOOK_LIBRARY[3].name, 30.0)
    step.run("verse", 30)
    engine.release_look()
    step.run("verse", 30)

    assert dataclasses.asdict(engine.config) == config_before
    assert switches() == switches_before


# ---------------------------------------------------------------------------
# The endpoints
# ---------------------------------------------------------------------------

@pytest.fixture
def look_engine(monkeypatch):
    from app.main import app

    engine = _engine()
    monkeypatch.setattr(app.state, "effects_engine", engine, raising=False)
    return engine


@pytest.mark.asyncio
async def test_the_look_endpoints_list_the_library_and_hold_and_release(client, look_engine):
    listed = (await client.get("/api/effects/looks")).json()
    assert [l["name"] for l in listed["looks"]] == [l.name for l in LOOK_LIBRARY]
    assert listed["look_held"] is None
    assert all(l["sections"] and l["movement"] for l in listed["looks"])

    config_before = dataclasses.asdict(look_engine.config)
    name = LOOK_LIBRARY[5].name
    held = await client.post("/api/effects/look", json={"name": name, "seconds": 30})
    assert held.status_code == 200, held.text
    assert held.json()["status"] == "held" and held.json()["look_held"] == name
    assert look_engine._look_take is LB.look_named(name)

    released = (await client.post("/api/effects/look", json={"name": None})).json()
    assert released["status"] == "released" and released["look_held"] is None
    assert (await client.post("/api/effects/look", json={})).json()["status"] == "not_held"
    # Choosing a look is only choosing a look.
    assert dataclasses.asdict(look_engine.config) == config_before


@pytest.mark.asyncio
async def test_an_unknown_look_is_a_404_and_a_silly_hold_is_refused(client, look_engine):
    assert (await client.post("/api/effects/look", json={"name": "no_such_look"})).status_code == 404
    too_long = await client.post("/api/effects/look", json={"name": LOOK_LIBRARY[0].name, "seconds": 1e6})
    assert too_long.status_code == 422
    assert look_engine.look_hold_status()["look_held"] is None


def test_the_look_controls_need_an_operator(monkeypatch):
    from app import main

    monkeypatch.setattr(main.settings, "AUTH_ENABLED", True)
    assert main.route_requires_auth("POST", "/api/effects/look") is True
    assert main.route_requires_auth("GET", "/api/effects/looks") is True
