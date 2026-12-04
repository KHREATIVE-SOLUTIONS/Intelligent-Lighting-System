"""
Group dimmer layer mix (D7) over HTTP
=====================================

The layer order, HTP/LTP per layer, playback and group levels, and the grand
master reported after them. docs/DIMMER_EFFECTS.md.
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
        Fixture(id=f"rf{i}", name=f"Led {i}", dmx_address=1 + 3 * i, x=float(i), z=1.0,
                fixture_type="led_par", pan_range=0.0, tilt_range=0.0,
                channels={"red": 0, "green": 1, "blue": 2})
        for i in range(3)
    ])
    engine.set_fixture_manager(manager)
    saved = (getattr(app.state, "effects_engine", None), effects_api._effects_engine)
    app.state.effects_engine = engine
    effects_api.set_effects_engine(engine)
    yield engine
    app.state.effects_engine, effects_api._effects_engine = saved


class TestGroupDimmerMixApi:

    @pytest.mark.asyncio
    async def test_status_reports_the_layer_order_and_the_masters(self, client: AsyncClient, live_engine):
        live_engine.set_grand_master(0.5)
        response = await client.get(BASE + "/mix")
        assert response.status_code == 200
        body = response.json()
        # D11 adds the smart hits layer (always HTP) between auto and operator.
        assert [row["layer"] for row in body["layers"]] == ["base", "auto", "hits", "operator", "safety"]
        assert [row["mode"] for row in body["layers"]] == ["base", "ltp", "htp", "ltp", "stop"]
        assert body["grand_master"] == 0.5 and body["blackout"] is False
        # The group dimmer status carries it as well, for the Dashboard card.
        status = (await client.get(BASE)).json()
        assert status["mix"]["layers"] == body["layers"]

    @pytest.mark.asyncio
    async def test_modes_and_levels_are_set_and_validated(self, client: AsyncClient, live_engine):
        start = await client.post(BASE + "/start", json={
            "group": "Leds", "fixture_ids": ["rf2", "rf0"], "effect": "chase", "save_order": False})
        assert start.status_code == 200

        response = await client.post(BASE + "/mix", json={
            "layers": {"operator": {"mode": "htp", "level": 0.8}, "auto": {"mode": "ltp"}},
            "groups": {"Leds": 0.5, "Idle": 0.3},
        })
        assert response.status_code == 200
        body = response.json()
        operator = next(row for row in body["layers"] if row["layer"] == "operator")
        assert operator["mode"] == "htp" and operator["target"] == 0.8
        assert operator["level"] == 1.0  # glides, never jumps
        # A running group glides to its level; one that is not running takes it at once.
        assert body["groups"]["Leds"] == {"level": 1.0, "target": 0.5, "running": True}
        assert body["groups"]["Idle"] == {"level": 0.3, "target": 0.3, "running": False}

        for bad in ({"layers": {"safety": {"mode": "htp"}}},
                    {"layers": {"base": {"level": 0.5}}},
                    {"layers": {"operator": {"mode": "loudest"}}},
                    {"layers": {"operator": {"level": 1.5}}},
                    {"groups": {"Leds": -0.1}}):
            assert (await client.post(BASE + "/mix", json=bad)).status_code in (400, 422), bad

        # Let the running group reach its 50 %, then reset: it glides back, never jumps.
        mixer = live_engine.dimmer_mix
        for i in range(200):
            mixer.advance(i / 60.0)
        assert mixer.group_level("Leds") == 0.5
        reset = (await client.post(BASE + "/mix", json={"reset": True})).json()
        assert [row["mode"] for row in reset["layers"]] == ["base", "ltp", "htp", "ltp", "stop"]
        assert reset["groups"]["Leds"] == {"level": 0.5, "target": 1.0, "running": True}
        assert "Idle" not in reset["groups"]  # not running: simply back to full
        operator = next(row for row in reset["layers"] if row["layer"] == "operator")
        assert operator["target"] == 1.0
