"""
Live busking overrides
======================

Grand master, faded blackout, freeze, colour, flash and strobe, as the engine
renders them for the wire and for the 3D view. Time is a fake clock; frames
are read from the engine's DMX callback, ahead of the output stage, so the
stage's flash limiter does not reshape what is being measured. Nothing is
sent anywhere.
"""

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.endpoints import busking as busking_endpoints
from app.api.endpoints import websocket as ws
from app.services.dmx.output_stage import OutputStage, STROBE_OFF_MAX_HZ
from app.services.effects import busking_settings
from app.services.effects.busking import (
    BLACKOUT_FADE_S, COLOUR_FADE_S, DEADMAN_S, FREEZE_RELEASE_S, strobe_cap_hz,
)
from app.services.effects.effects_engine import EffectsConfig, EffectsEngine
from app.services.effects.fixture_groups import Fixture, FixtureGroupManager

MOVER = {'pan': 0, 'pan_fine': 1, 'tilt': 2, 'tilt_fine': 3, 'dimmer': 4,
         'red': 5, 'green': 6, 'blue': 7}
PAR_NO_DIMMER = {'red': 0, 'green': 1, 'blue': 2}
DIM, RED, GREEN, BLUE, PAN = 4, 5, 6, 7, 0
PAR_R, PAR_G, PAR_B = 100, 101, 102


class Clock:
    def __init__(self, now=100.0):
        self.now = now

    def __call__(self):
        return self.now


def _rig():
    manager = FixtureGroupManager()
    # Left and right of centre, so the auto groups split them.
    mover = Fixture(id="mh1", name="MH 1", dmx_address=1, channels=dict(MOVER),
                    fixture_type="mover", x=-2.0)
    par = Fixture(id="par1", name="Par 1", dmx_address=101,
                  channels=dict(PAR_NO_DIMMER), fixture_type="par", x=2.0)
    manager.add_fixtures([mover, par])
    return manager, mover, par


def _look(mover, par):
    """A steady blue look at half, the mover panned off centre."""
    mover.dimmer = 0.5
    mover.pan = 40.0
    mover.red, mover.green, mover.blue = 0.0, 0.0, 1.0
    par.dimmer = 0.5
    par.red, par.green, par.blue = 0.0, 0.0, 1.0


@pytest.fixture
def engine():
    # The profile main.py boots with: strobing on, held to three a second.
    eng = EffectsEngine(EffectsConfig(
        strobe_enabled=True, accessibility_mode="conservative", strobe_hz_cap=3.0))
    manager, mover, par = _rig()
    eng.set_fixture_manager(manager)
    frames = {}
    eng.set_dmx_callback(lambda universe, frame: frames.__setitem__(universe, list(frame)))
    eng.clock = Clock()
    eng.busking._clock = eng.clock
    eng.test_frames = frames
    eng.mover, eng.par = mover, par
    _look(mover, par)
    return eng


def _frame(engine, at=None):
    if at is not None:
        engine.clock.now = at
    engine._emit_dmx()
    return engine.test_frames[0]


def _client(engine):
    app = FastAPI()
    app.include_router(busking_endpoints.router, prefix="/api/busking")
    app.state.effects_engine = engine
    return TestClient(app)


# ---------------------------------------------------------------------------
# Nothing pressed
# ---------------------------------------------------------------------------

def test_no_override_renders_the_live_show_untouched(engine):
    before = list(_frame(engine))
    assert engine.busking.apply(engine.fixtures) is None
    assert before[DIM] == 127 and before[BLUE] == 255
    assert not engine.busking_status()['any_active']


# ---------------------------------------------------------------------------
# Grand master
# ---------------------------------------------------------------------------

def test_grandmaster_endpoint_scales_intensity_only_and_is_saved(engine, tmp_path):
    client = _client(engine)
    full = list(_frame(engine))
    body = client.post("/api/busking/grandmaster", json={"level": 40}).json()
    assert body['grand_master_percent'] == 40
    frame = _frame(engine)
    assert frame[DIM] == int(0.5 * 0.4 * 255)
    assert frame[PAN] == full[PAN], "the grand master must never move a head"

    saved = json.loads((tmp_path / "busking.json").read_text())
    assert saved['grand_master'] == pytest.approx(0.4)


def test_grand_master_survives_a_restart_but_overrides_do_not(engine):
    client = _client(engine)
    client.post("/api/busking/grandmaster", json={"level": 65})
    client.post("/api/busking/freeze", json={"active": True})
    client.post("/api/busking/colour", json={"name": "red"})

    # A restart: a fresh engine, the saved level loaded as main.py does at boot.
    reborn = EffectsEngine(EffectsConfig())
    reborn.set_grand_master(busking_settings.load_grand_master())
    status = reborn.busking_status()
    assert status['grand_master_percent'] == 65
    assert not status['freeze']['active'] and not status['colour']['active']
    assert not status['blackout']['active'] and not status['any_active']


def test_grand_master_level_out_of_range_is_refused(engine):
    assert _client(engine).post("/api/busking/grandmaster", json={"level": 140}).status_code == 422


def test_unreadable_saved_grand_master_means_full(tmp_path):
    (tmp_path / "busking.json").write_text("{not json")
    assert busking_settings.load_grand_master() == 1.0


# ---------------------------------------------------------------------------
# Blackout
# ---------------------------------------------------------------------------

def test_blackout_fades_out_over_a_fifth_of_a_second_then_latches(engine):
    t0 = engine.clock.now
    engine.busking_blackout(True)
    assert _frame(engine, t0 + BLACKOUT_FADE_S / 2)[DIM] == pytest.approx(63, abs=2)
    assert not engine.blackout_active, "latched before the fade was down"
    frame = _frame(engine, t0 + BLACKOUT_FADE_S + 0.01)
    assert frame[DIM] == 0 and frame[PAR_B] == 0
    assert engine.blackout_active, "the existing latch should hold it once dark"
    assert frame[PAN] != 0, "heads stay where they are in a blackout"


def test_blackout_release_fades_back_in(engine):
    t0 = engine.clock.now
    engine.busking_blackout(True)
    _frame(engine, t0 + 0.5)
    engine.busking_blackout(False)
    assert not engine.blackout_active
    assert _frame(engine, t0 + 0.5 + BLACKOUT_FADE_S / 2)[DIM] == pytest.approx(63, abs=2)
    assert _frame(engine, t0 + 0.5 + BLACKOUT_FADE_S + 0.01)[DIM] == 127


def test_master_panel_instant_blackout_is_the_same_latch(engine):
    engine.blackout()  # the MasterControl button
    # It zeroes the live dimmers; a running engine renders the look again next frame.
    _look(engine.mover, engine.par)
    status = engine.busking_status()
    assert status['blackout']['active'] and status['blackout']['latched']
    t = engine.clock.now
    engine.busking_blackout(False)
    assert not engine.blackout_active
    assert _frame(engine, t + 0.01)[DIM] < 30, "released from dark it should fade in, not snap"
    assert _frame(engine, t + 0.3)[DIM] == 127


def test_releasing_an_instant_blackout_never_sends_a_lit_frame_first(engine):
    engine.blackout()
    _look(engine.mover, engine.par)  # the show renders on under the latch
    engine.test_frames.clear()
    engine.busking_blackout(False)
    # What reached the buffers before the latch let go was dark.
    assert engine.test_frames[0][DIM] == 0 and engine.test_frames[0][PAR_B] == 0
    assert not engine.blackout_active


def test_master_panel_restore_releases_a_busking_blackout(engine):
    t0 = engine.clock.now
    engine.busking_blackout(True)
    _frame(engine, t0 + 0.5)
    engine.restore()  # the MasterControl button
    _frame(engine, t0 + 0.6)
    assert not engine.blackout_active, "the next frame must not latch it again"


def test_blackout_wins_over_flash_and_strobe(engine):
    t0 = engine.clock.now
    engine.busking.press('flash')
    engine.busking.press('strobe')
    engine.busking_blackout(True)
    for k in range(1, 40):
        engine.busking.keepalive('flash')
        engine.busking.keepalive('strobe')
        frame = _frame(engine, t0 + BLACKOUT_FADE_S + 0.01 + k * 0.02)
        assert frame[DIM] == 0 and max(frame[PAR_R:PAR_B + 1]) == 0, "lit through a blackout"


def test_blackout_wins_with_the_output_stage_attached(engine):
    stage = OutputStage()
    engine.attach_output_stage(stage)
    t0 = engine.clock.now
    engine.busking.press('flash')
    engine.busking_blackout(True)
    frame = _frame(engine, t0 + BLACKOUT_FADE_S + 0.01)
    assert frame[DIM] == 0
    assert stage.blackout_active
    sent = stage.process({0: frame}, now=1.0)[0]
    assert sent[DIM] == 0


# ---------------------------------------------------------------------------
# Freeze
# ---------------------------------------------------------------------------

def test_freeze_holds_the_frame_while_the_engine_carries_on(engine):
    held = list(_frame(engine))
    engine.busking_freeze(True)
    engine.mover.dimmer = 1.0
    engine.mover.pan = -100.0
    engine.mover.red, engine.mover.blue = 1.0, 0.0
    frozen = _frame(engine, engine.clock.now + 3.0)
    assert frozen == held
    assert engine.mover.dimmer == 1.0, "the live state underneath must keep moving"


def test_freeze_release_crossfades_back_over_half_a_second(engine):
    held = list(_frame(engine))
    t0 = engine.clock.now
    engine.busking_freeze(True)
    engine.mover.dimmer = 1.0
    engine.busking_freeze(False)
    middle = _frame(engine, t0 + FREEZE_RELEASE_S / 2)
    assert middle[DIM] == pytest.approx((held[DIM] + 255) / 2, abs=2)
    assert engine.busking_status()['freeze']['releasing']
    assert _frame(engine, t0 + FREEZE_RELEASE_S + 0.01)[DIM] == 255


def test_freeze_never_holds_a_fixture_strobe_on(engine):
    engine.mover.strobe = 0.8
    engine.busking_freeze(True)
    states = engine.busked_states()
    assert states['mh1'].strobe == 0.0


# ---------------------------------------------------------------------------
# Colour
# ---------------------------------------------------------------------------

def test_colour_override_crossfades_in_on_its_group_only(engine):
    t0 = engine.clock.now
    engine.busking.set_colour({'red': 1.0}, group='left', name='red')
    middle = _frame(engine, t0 + COLOUR_FADE_S / 2)
    assert middle[RED] == pytest.approx(127, abs=2) and middle[BLUE] == pytest.approx(127, abs=2)
    done = _frame(engine, t0 + COLOUR_FADE_S + 0.01)
    assert done[RED] == 255 and done[BLUE] == 0
    assert done[PAR_B] == 127 and done[PAR_R] == 0, "the right-hand par is not in the group"


def test_colour_override_reaches_a_par_with_no_dimmer_and_clears_back(engine):
    t0 = engine.clock.now
    engine.busking.set_colour({'red': 1.0, 'green': 0.0, 'blue': 0.0})
    assert _frame(engine, t0 + 1.0)[PAR_R] == 127
    engine.busking.set_colour(None)
    assert _frame(engine, t0 + 1.0 + COLOUR_FADE_S / 2)[PAR_R] == pytest.approx(63, abs=2)
    back = _frame(engine, t0 + 1.0 + COLOUR_FADE_S + 0.01)
    assert back[PAR_R] == 0 and back[PAR_B] == 127
    assert engine.busking.apply(engine.fixtures) is None


def test_colour_endpoint_takes_palette_names_and_rgb(engine):
    client = _client(engine)
    body = client.post("/api/busking/colour", json={"name": "magenta", "group": "right"}).json()
    assert body['colour'] == {**body['colour'], 'active': True, 'name': 'magenta',
                              'rgb': [255, 0, 255], 'group': 'right'}
    body = client.post("/api/busking/colour", json={"rgb": [0, 128, 255]}).json()
    assert body['colour']['rgb'] == [0, 128, 255] and body['colour']['group'] is None
    assert client.post("/api/busking/colour", json={"name": "plaid"}).status_code == 404
    assert client.post("/api/busking/colour", json={"name": "red", "group": "nope"}).status_code == 404
    assert client.post("/api/busking/colour/clear").json()['colour']['active'] is False
    assert {entry['name'] for entry in body['palette']} >= {'red', 'blue', 'white'}


# ---------------------------------------------------------------------------
# Flash
# ---------------------------------------------------------------------------

def test_flash_puts_its_group_at_full_while_held(engine):
    client = _client(engine)
    client.post("/api/busking/flash/press", json={"group": "left"})
    frame = _frame(engine)
    assert frame[DIM] == 255
    assert frame[PAR_B] == 127, "the par is not in the left group"
    client.post("/api/busking/flash/release")
    assert _frame(engine)[DIM] == 127


def test_flash_on_a_black_fixture_shows_white(engine):
    engine.par.red = engine.par.green = engine.par.blue = 0.0
    engine.busking.press('flash', 'right')
    frame = _frame(engine)
    assert frame[PAR_R:PAR_B + 1] == [255, 255, 255]


# ---------------------------------------------------------------------------
# Strobe
# ---------------------------------------------------------------------------

def _rising_edges(engine, seconds, step=0.005):
    t0 = engine.clock.now
    edges, lit = [], False
    for k in range(int(seconds / step)):
        now = t0 + k * step
        engine.busking.keepalive('strobe', now=now)
        on = _frame(engine, now)[DIM] > 200
        if on and not lit:
            edges.append(now)
        lit = on
    return edges


def _most_in_any_second(edges):
    return max(sum(1 for e in edges if start <= e < start + 1.0) for start in edges)


def test_strobe_never_flashes_more_than_three_times_a_second(engine):
    engine.busking.press('strobe')
    edges = _rising_edges(engine, 4.0)
    assert len(edges) >= 8, "the strobe should actually flash"
    assert _most_in_any_second(edges) <= STROBE_OFF_MAX_HZ


def test_strobe_follows_a_tighter_venue_limit(engine):
    stage = OutputStage()
    stage.set_flash_policy(True, 2.0)
    engine.attach_output_stage(stage)
    stage.set_flash_policy(True, 2.0)
    engine.flash_policy = lambda: (True, 2.0)
    assert engine.busking_status()['strobe']['cap_hz'] == 2.0
    engine.busking.press('strobe')
    edges = _rising_edges(engine, 4.0)
    assert edges and _most_in_any_second(edges) <= 2


def test_strobe_does_nothing_while_the_venue_has_strobing_off(engine):
    engine.config.accessibility_mode = "no_strobe"
    engine.busking.press('strobe')
    status = engine.busking_status()
    assert status['strobe']['active'] and status['strobe']['blocked']
    assert status['strobe']['rate_hz'] == 0.0
    t0 = engine.clock.now
    for k in range(200):
        assert _frame(engine, t0 + k * 0.01)[DIM] == 127, "strobed, or held dark, with strobing off"


def test_strobe_cap_reuses_the_stage_constant():
    assert strobe_cap_hz(None) == STROBE_OFF_MAX_HZ
    assert strobe_cap_hz(10.0) == STROBE_OFF_MAX_HZ
    assert strobe_cap_hz(0.0) == 0.0


def test_strobe_only_touches_its_group_and_never_the_fixture_strobe_channel(engine):
    engine.busking.press('strobe', 'right')
    states = engine.busked_states()
    assert states['par1'].strobe == 0.0
    assert _frame(engine)[DIM] == 127, "the mover is not in the right group"


# ---------------------------------------------------------------------------
# Dead-man
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["flash", "strobe"])
def test_a_press_with_no_keepalive_lets_go_after_two_seconds(engine, kind):
    t0 = engine.clock.now
    engine.busking.press(kind)
    engine.clock.now = t0 + DEADMAN_S - 0.1
    assert engine.busking_status()[kind]['active']
    engine.clock.now = t0 + DEADMAN_S + 0.05
    status = engine.busking_status()
    assert not status[kind]['active']
    assert status['auto_releases'] == 1
    assert _frame(engine)[DIM] == 127


def test_keepalives_keep_a_flash_held(engine):
    client = _client(engine)
    t0 = engine.clock.now
    client.post("/api/busking/flash/press")
    for k in range(1, 10):
        engine.clock.now = t0 + k * 0.5
        assert client.post("/api/busking/flash/keepalive").json()['flash']['active']
    assert _frame(engine)[DIM] == 255
    engine.clock.now += DEADMAN_S + 0.1
    assert not client.post("/api/busking/flash/keepalive").json()['flash']['active']


def test_the_render_path_enforces_the_dead_man_without_any_request(engine):
    t0 = engine.clock.now
    engine.busking.press('flash')
    assert _frame(engine, t0 + 1.0)[DIM] == 255
    assert _frame(engine, t0 + DEADMAN_S + 0.1)[DIM] == 127


# ---------------------------------------------------------------------------
# Reset, websocket and the 3D view
# ---------------------------------------------------------------------------

def test_reset_all_clears_overrides_but_never_turns_light_on(engine):
    client = _client(engine)
    client.post("/api/busking/blackout", json={"active": True})
    client.post("/api/busking/freeze", json={"active": True})
    client.post("/api/busking/colour", json={"name": "red"})
    client.post("/api/busking/flash/press")
    client.post("/api/busking/strobe/press")
    body = client.post("/api/busking/reset").json()
    assert body['blackout']['active']
    for key in ('freeze', 'colour', 'flash', 'strobe'):
        assert not body[key]['active'], key
    client.post("/api/busking/freeze", json={"active": True})
    assert not client.post("/api/busking/reset-all").json()['freeze']['active']


def test_every_change_is_broadcast_on_the_audio_socket(engine, monkeypatch):
    sent = []

    async def broadcast(channel, message):
        sent.append((channel, message))

    monkeypatch.setattr(ws.manager, "broadcast", broadcast)
    client = _client(engine)
    client.post("/api/busking/flash/press", json={"group": "left"})
    client.post("/api/busking/freeze", json={"active": True})
    assert [c for c, _ in sent] == ["audio", "audio"]
    assert all(m['type'] == 'busking' for _, m in sent)
    assert sent[0][1]['busking']['flash'] == {'active': True, 'group': 'left'}
    assert sent[1][1]['busking']['freeze']['active']


def test_lighting_payload_carries_the_busking_state(engine):
    engine.busking.press('strobe')
    status = ws.busking_status(engine)
    assert status['strobe']['active'] and status['strobe']['rate_hz'] > 0
    assert ws.busking_status(object()) is None


def test_the_3d_view_frames_show_the_overrides(engine):
    engine.busking.press('flash', 'left')
    frames = ws.collect_output_frames(engine)
    assert frames[0][DIM] == 255
    engine.busking.release('flash')
    assert ws.collect_output_frames(engine)[0][DIM] == 127


def test_get_busking_lists_groups_with_fixtures(engine):
    body = _client(engine).get("/api/busking").json()
    ids = {g['id'] for g in body['groups']}
    assert {'all', 'left', 'right'} <= ids
    assert body['deadman_s'] == DEADMAN_S
