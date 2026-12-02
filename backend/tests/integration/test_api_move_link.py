"""
Move in black and the movement link (D10) over HTTP
===================================================

GET and POST /api/effects/group-dimmer/move-link, validation, and a linked
chase started through the group dimmer API. docs/DIMMER_EFFECTS.md.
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
        Fixture(id=f"mh{i}", name=f"Head {i}", dmx_address=1 + 6 * i, x=-4.0 + 2.0 * i, y=6.0, z=0.0,
                fixture_type="moving_head", channels={"pan": 0, "tilt": 1, "dimmer": 2, "red": 3, "green": 4,
                                                      "blue": 5})
        for i in range(5)
    ])
    engine.set_fixture_manager(manager)
    saved = (getattr(app.state, "effects_engine", None), effects_api._effects_engine)
    app.state.effects_engine = engine
    effects_api.set_effects_engine(engine)
    yield engine
    app.state.effects_engine, effects_api._effects_engine = saved


class TestMoveLinkApi:

    @pytest.mark.asyncio
    async def test_defaults(self, client: AsyncClient, live_engine):
        response = await client.get(BASE + "/move-link")
        assert response.status_code == 200
        body = response.json()
        assert body["mib"]["enabled"] is True
        assert body["mib"]["max_wait_beats"] == 2.0
        assert body["mib"]["waiting"] == 0
        assert body["link_enabled"] is True
        assert body["linked"] == []
        # The same block rides on the card's status.
        status = (await client.get(BASE)).json()
        assert status["move_link"]["mib"]["enabled"] is True

    @pytest.mark.asyncio
    async def test_set_and_round_trip(self, client: AsyncClient, live_engine):
        response = await client.post(BASE + "/move-link",
                                     json={"mib_enabled": False, "max_wait_beats": 4, "link_enabled": False})
        assert response.status_code == 200
        body = response.json()
        assert body["mib"]["enabled"] is False and body["mib"]["max_wait_beats"] == 4.0
        assert body["link_enabled"] is False
        assert live_engine.move_in_black.settings.max_wait_beats == 4.0
        # Only the fields sent change.
        body = (await client.post(BASE + "/move-link", json={"mib_enabled": True})).json()
        assert body["mib"]["enabled"] is True and body["mib"]["max_wait_beats"] == 4.0

    @pytest.mark.asyncio
    @pytest.mark.parametrize("payload", [
        {"max_wait_beats": 0.1},
        {"max_wait_beats": 17},
        {"max_wait_beats": "soon"},
        {"mib_enabled": "maybe"},
        {"flash": True},
    ])
    async def test_validation_refuses_and_changes_nothing(self, client: AsyncClient, live_engine, payload):
        response = await client.post(BASE + "/move-link", json=payload)
        assert response.status_code == 422
        settings = live_engine.move_in_black.settings
        assert settings.mib_enabled is True and settings.max_wait_beats == 2.0 and settings.link_enabled is True

    @pytest.mark.asyncio
    async def test_a_linked_chase_starts_and_reports_its_link(self, client: AsyncClient, live_engine):
        response = await client.post(BASE + "/start", json={
            "group": "heads", "fixture_ids": ["mh2", "mh0", "mh4", "mh1", "mh3"], "effect": "chase",
            "link": True, "save_order": False,
        })
        assert response.status_code == 200, response.text
        effect = response.json()["effects"][0]
        assert effect["link"] is True and effect["linked"] is True
        assert effect["link_state"] == "waiting"   # no movement seen yet
        response = await client.post(BASE + "/start", json={
            "group": "heads", "fixture_ids": ["mh0"], "effect": "beat_bump", "link": True, "save_order": False,
        })
        assert response.status_code == 400
