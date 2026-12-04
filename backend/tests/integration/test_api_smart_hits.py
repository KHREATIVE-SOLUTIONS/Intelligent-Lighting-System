"""
Smart automatic hits (D11) over HTTP
====================================

GET/POST /api/effects/group-dimmer/hits: on, sensitivity and the accent
fixtures in selection order; the read-only status in the group dimmer status
the Dashboard card polls. docs/DIMMER_EFFECTS.md.
"""

import pytest
from httpx import AsyncClient

from app.api.endpoints import effects as effects_api
from app.main import app
from app.services.effects.effects_engine import EffectsEngine
from app.services.effects.fixture_groups import Fixture, FixtureGroupManager

BASE = "/api/effects/group-dimmer"


@pytest.fixture
def live_engine():
    engine = EffectsEngine()
    manager = FixtureGroupManager()
    manager.add_fixtures([
        Fixture(id=f"f{i}", name=f"Par {i}", dmx_address=1 + 4 * i, x=float(i), z=1.0,
                fixture_type="wash", pan_range=0.0, tilt_range=0.0,
                channels={"dimmer": 0, "red": 1, "green": 2, "blue": 3})
        for i in range(10)
    ])
    engine.set_fixture_manager(manager)
    saved = (getattr(app.state, "effects_engine", None), effects_api._effects_engine)
    app.state.effects_engine = engine
    effects_api.set_effects_engine(engine)
    yield engine
    app.state.effects_engine, effects_api._effects_engine = saved


class TestSmartHitsApi:

    @pytest.mark.asyncio
    async def test_status_is_on_by_default_and_rides_on_the_group_dimmer_status(self, client: AsyncClient,
                                                                                live_engine):
        body = (await client.get(BASE + "/hits")).json()
        assert body["enabled"] is True and body["sensitivity"] == 0.5
        assert body["last_hit"] is None and body["next_drop"] is None
        assert set(body["counts"]) == {"drop", "impact", "accent", "pop"}
        status = (await client.get(BASE)).json()
        assert status["hits"]["enabled"] is True
        assert [row["layer"] for row in status["mix"]["layers"]][2] == "hits"

    @pytest.mark.asyncio
    async def test_settings_round_trip_and_validation(self, client: AsyncClient, live_engine):
        response = await client.post(BASE + "/hits", json={
            "enabled": False, "sensitivity": 0.8, "accent_fixture_ids": ["f7", "f2", "f9", "f4"]})
        assert response.status_code == 200
        body = response.json()
        assert body["enabled"] is False and body["sensitivity"] == 0.8
        assert body["accent_fixtures_set"] is True
        assert live_engine.smart_hits.settings.accent_fixtures == ["f7", "f2", "f9", "f4"]

        for bad in ({"sensitivity": 1.5}, {"sensitivity": -0.1}, {"enabled": "maybe"},
                    {"accent_fixture_ids": ["nope"]}, {"surprise": 1}, {}):
            assert (await client.post(BASE + "/hits", json=bad)).status_code == 422, bad
        # Nothing changed on a refused request.
        assert live_engine.smart_hits.settings.sensitivity == 0.8
        assert live_engine.smart_hits.settings.accent_fixtures == ["f7", "f2", "f9", "f4"]

        back = (await client.post(BASE + "/hits", json={"enabled": True, "accent_fixture_ids": []})).json()
        assert back["enabled"] is True and back["accent_fixtures_set"] is False

    @pytest.mark.asyncio
    async def test_the_hits_layer_mode_is_fixed_but_its_level_is_settable(self, client: AsyncClient, live_engine):
        refused = await client.post(BASE + "/mix", json={"layers": {"hits": {"mode": "ltp"}}})
        assert refused.status_code == 400
        ok = await client.post(BASE + "/mix", json={"layers": {"hits": {"level": 0.6}}})
        assert ok.status_code == 200
        row = next(r for r in ok.json()["layers"] if r["layer"] == "hits")
        assert row["mode"] == "htp" and row["target"] == 0.6 and row["mode_fixed"] is True

    @pytest.mark.asyncio
    async def test_stop_all_fx_switches_the_hits_off(self, client: AsyncClient, live_engine):
        response = await client.post("/api/effects/stop-all")
        assert response.status_code == 200
        assert response.json()["smart_hits_enabled"] is False
        assert (await client.get(BASE + "/hits")).json()["enabled"] is False
