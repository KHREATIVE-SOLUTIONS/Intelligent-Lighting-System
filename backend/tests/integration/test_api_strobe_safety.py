"""
Strobe and flash safety (D8) over HTTP
======================================

The strobe switch (off by default), the rate cap and its hard range, and
Stop All FX. docs/DIMMER_EFFECTS.md.
"""

import asyncio
import time

import pytest
from httpx import AsyncClient

from app.api.endpoints import effects as effects_api
from app.main import app
from app.services.dmx.dmx_controller import DMXController
from app.services.effects.effects_engine import EffectsConfig, EffectsEngine
from app.services.effects.fixture_groups import Fixture, FixtureGroupManager

SAFETY = "/api/effects/strobe-safety"
STOP_ALL = "/api/effects/stop-all"


@pytest.fixture
def live_engine():
    engine = EffectsEngine(EffectsConfig(strobe_enabled=True, accessibility_mode="performance",
                                         strobe_hz_cap=18.0))
    # The section templates stop the manual strobe on every frame (they did
    # before D8). Off here, so a strobe asked for over the API actually runs.
    engine._section_templates_enabled = False
    manager = FixtureGroupManager()
    manager.add_fixtures([
        Fixture(id=f"rf{i}", name=f"Led {i}", dmx_address=1 + 5 * i, x=float(i), z=1.0,
                fixture_type="bar", pan_range=0.0, tilt_range=0.0,
                channels={"dimmer": 0, "strobe": 1, "red": 2, "green": 3, "blue": 4})
        for i in range(3)
    ])
    engine.set_fixture_manager(manager)
    saved = (getattr(app.state, "effects_engine", None), effects_api._effects_engine)
    app.state.effects_engine = engine
    effects_api.set_effects_engine(engine)
    yield engine
    app.state.effects_engine, effects_api._effects_engine = saved


class TestStrobeSafetyApi:

    @pytest.mark.asyncio
    async def test_strobe_is_off_by_default(self, client: AsyncClient, live_engine):
        response = await client.get(SAFETY)
        assert response.status_code == 200
        body = response.json()
        assert body["enabled"] is False and body["armed"] is False and body["state"] == "off"
        assert body["cap_hz"] == 10.0 and body["hard_max_hz"] == 20.0
        assert body["effective_max_hz"] == 10.0
        assert body["limits"] == {"cap_hz": 10.0, "hard_max_hz": 20.0, "tick_half_hz": 15.0,
                                  "venue_cap_hz": 18.0}
        assert body["strobing"] is False and body["active_hz"] == 0.0
        assert body["defaults"] == {"enabled": False, "cap_hz": 10.0}

    @pytest.mark.asyncio
    async def test_settings_round_trip(self, client: AsyncClient, live_engine):
        response = await client.post(SAFETY, json={"enabled": True, "cap_hz": 6.5})
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ok" and body["enabled"] is True and body["armed"] is True
        assert body["state"] == "armed" and body["cap_hz"] == 6.5 and body["effective_max_hz"] == 6.5
        assert live_engine.strobe_armed() and live_engine.strobe_max_hz() == 6.5

        again = (await client.get(SAFETY)).json()
        assert again["enabled"] is True and again["cap_hz"] == 6.5

        # One at a time: the other is left as it was.
        only_cap = (await client.post(SAFETY, json={"cap_hz": 12.0})).json()
        assert only_cap["enabled"] is True and only_cap["cap_hz"] == 12.0
        off = (await client.post(SAFETY, json={"enabled": False})).json()
        assert off["enabled"] is False and off["state"] == "off" and off["cap_hz"] == 12.0
        assert not live_engine.strobe_armed()

    @pytest.mark.asyncio
    async def test_a_cap_outside_the_hard_range_and_an_empty_body_are_refused(
            self, client: AsyncClient, live_engine):
        for bad in ({"cap_hz": 0.0}, {"cap_hz": 0.2}, {"cap_hz": 20.5}, {"cap_hz": 60}, {"cap_hz": -4},
                    {"cap_hz": "fast"}, {"enabled": "maybe"}, {}):
            response = await client.post(SAFETY, json=bad)
            assert response.status_code in (400, 422), bad
        body = (await client.get(SAFETY)).json()
        assert body["enabled"] is False and body["cap_hz"] == 10.0, "a refused request changed nothing"
        # The edges of the range are allowed.
        assert (await client.post(SAFETY, json={"cap_hz": 20.0})).status_code == 200
        assert (await client.post(SAFETY, json={"cap_hz": 0.5})).status_code == 200

    @pytest.mark.asyncio
    async def test_switched_on_under_a_no_strobe_venue_it_says_what_blocks_it(
            self, client: AsyncClient, live_engine):
        live_engine.config.accessibility_mode = "no_strobe"
        body = (await client.post(SAFETY, json={"enabled": True})).json()
        assert body["enabled"] is True and body["armed"] is False and body["state"] == "off"
        assert "no_strobe" in body["blocked_by"]
        # The profile's own preset also switches the strobe layer off, and says so.
        live_engine.set_safety_profile("no_strobe")
        assert "strobe layer" in (await client.get(SAFETY)).json()["blocked_by"]

    @pytest.mark.asyncio
    async def test_the_status_says_strobing_and_at_what_rate(self, client: AsyncClient, live_engine):
        await client.post(SAFETY, json={"enabled": True})
        live_engine.set_auto_mode(False)
        assert (await client.post("/api/effects/strobe",
                                  json={"mode": "continuous", "frequency": 4.0})).status_code == 200
        for _ in range(10):
            live_engine.update_audio(energy=0.8, bass=0.6, bpm=120.0)
            live_engine.update(1.0 / 60.0)
        body = (await client.get(SAFETY)).json()
        assert body["state"] == "strobing" and body["strobing"] is True
        assert body["active_hz"] == 4.0 and body["shutter_fixtures"] == 3

    @pytest.mark.asyncio
    async def test_stop_all_stops_effects_and_strobes_without_a_blackout(
            self, client: AsyncClient, live_engine):
        await client.post(SAFETY, json={"enabled": True})
        start = await client.post("/api/effects/group-dimmer/start", json={
            "group": "Leds", "fixture_ids": ["rf2", "rf0"], "effect": "chase", "save_order": False})
        assert start.status_code == 200
        live_engine.set_auto_mode(False)
        await client.post("/api/effects/strobe", json={"mode": "continuous", "frequency": 4.0})
        for _ in range(10):
            live_engine.update_audio(energy=0.8, bass=0.6, bpm=120.0)
            live_engine.update(1.0 / 60.0)
        assert live_engine.fixtures.fixtures["rf1"].strobe_hz == 4.0

        response = await client.post(STOP_ALL)
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ok" and body["stopped_groups"] == ["Leds"]
        assert body["auto_dimmer_enabled"] is False and body["blackout"] is False
        assert body["strobe_safety"]["enabled"] is False and body["strobe_safety"]["state"] == "off"

        status = (await client.get("/api/effects/group-dimmer")).json()
        assert status["effects"] == [] if "effects" in status else not live_engine.group_dimmers.active
        assert status["auto"]["enabled"] is False
        assert all(f.strobe_hz == 0.0 for f in live_engine.fixtures.fixtures.values())
        assert (await client.get("/api/effects/master")).json()["blackout"] is False
        # Calling it again with nothing running is fine.
        assert (await client.post(STOP_ALL)).json()["stopped_groups"] == []

    @pytest.mark.asyncio
    async def test_the_strobe_test_pattern_is_refused_while_strobes_are_off(
            self, client: AsyncClient, live_engine):
        refused = await client.post("/api/dmx/test/pattern", params={"universe": 0, "pattern": "strobe"})
        assert refused.status_code == 409
        assert "switched off" in refused.json()["detail"]

    @pytest.mark.asyncio
    async def test_switched_on_the_strobe_test_pattern_runs_under_the_flash_limit(
            self, client: AsyncClient, live_engine):
        controller = DMXController()
        controller.config.ip_address = "127.0.0.1"
        controller.config.port = 9  # discard; nothing listens and nothing is sent
        controller.config.broadcast = False
        saved = getattr(app.state, "dmx_controller", None)
        app.state.dmx_controller = controller
        try:
            assert (await client.post(SAFETY, json={"enabled": True})).json()["state"] == "armed"
            started = await client.post("/api/dmx/test/pattern", params={"universe": 0, "pattern": "strobe"})
            assert started.status_code == 200 and started.json()["pattern"] == "strobe"
            # The G2 limit: no more than three flashes in any one second.
            on_edges, last = 0, 0
            end = time.perf_counter() + 1.0
            while time.perf_counter() < end:
                value = controller.get_universe(0).data[0]
                on_edges += bool(value and not last)
                last = value
                await asyncio.sleep(0.005)
            assert 1 <= on_edges <= 3
        finally:
            await controller.stop_test_pattern()
            if saved is None:
                del app.state.dmx_controller
            else:
                app.state.dmx_controller = saved
