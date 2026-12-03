"""
Busking parity (D12) over HTTP
==============================

GET /api/effects/group-dimmer/busking (read only), GET/POST /api/effects/venue-style
(club by default, or stage/camera), and the busking block in the group dimmer status
the Dashboard card polls. docs/BUSKING_PARITY.md, docs/DIMMER_EFFECTS.md (D12).
"""

import pytest
from httpx import AsyncClient

from app.api.endpoints import effects as effects_api
from app.main import app
from app.services.effects.effects_engine import EffectsEngine
from app.services.effects.fixture_groups import Fixture, FixtureGroupManager


@pytest.fixture
def parity_engine():
    engine = EffectsEngine()
    manager = FixtureGroupManager()
    manager.add_fixtures([
        Fixture(id=f"f{i}", name=f"Par {i}", dmx_address=1 + 4 * i, x=float(i), z=1.0,
                fixture_type="wash", pan_range=0.0, tilt_range=0.0,
                channels={"dimmer": 0, "red": 1, "green": 2, "blue": 3})
        for i in range(6)
    ])
    engine.set_fixture_manager(manager)
    saved = (getattr(app.state, "effects_engine", None), effects_api._effects_engine)
    app.state.effects_engine = engine
    effects_api.set_effects_engine(engine)
    yield engine
    app.state.effects_engine, effects_api._effects_engine = saved


class TestBuskingParityApi:

    @pytest.mark.asyncio
    async def test_parity_status_is_read_only_and_rides_on_the_group_dimmer_status(self, client: AsyncClient,
                                                                                  parity_engine):
        body = (await client.get("/api/effects/group-dimmer/busking")).json()
        # D12b added the palette libraries' read-only block; backlog #61 the energy
        # meter's (what the tiers read and the reference it is measured against).
        assert set(body) == {"governor", "venue", "restraint", "palettes", "energy"}
        # No analyser feeds this engine, so the tiers read the input level.
        assert body["energy"]["source"] == "input level" and body["energy"]["reference_db"] is None
        assert 0.0 <= body["energy"]["tier_energy"] <= 1.0
        assert body["venue"]["style"] == "club"
        assert body["governor"]["min_hold_bars"] == 2
        assert set(body["restraint"]["reserved"]) | set(body["restraint"]["open"]) == {
            "blinders", "fast_chase", "strobe", "full_rig"}
        status = (await client.get("/api/effects/group-dimmer")).json()
        assert status["busking"]["venue"]["style"] == "club"
        # Read only: no POST on the busking status.
        assert (await client.post("/api/effects/group-dimmer/busking", json={})).status_code == 405

    @pytest.mark.asyncio
    async def test_parity_venue_style_round_trip_and_validation(self, client: AsyncClient, parity_engine):
        got = (await client.get("/api/effects/venue-style")).json()
        assert got["style"] == "club" and got["full_black_allowed"] is True and got["key_floor"] == 0.0
        set_stage = await client.post("/api/effects/venue-style", json={"style": "stage"})
        assert set_stage.status_code == 200
        body = set_stage.json()
        assert body["style"] == "stage" and body["blackouts"] is False and body["shutter_fx"] is False
        assert body["key_floor"] > 0.0 and body["fade_s"] > 0.0
        assert parity_engine.venue_style.stage
        assert parity_engine.strobe_safety_status()["blocked_by"] in (
            "strobe is switched off", "the venue style is stage")
        # camera is stage.
        assert (await client.post("/api/effects/venue-style", json={"style": "camera"})).json()["style"] == "stage"
        for bad in ({"style": "disco"}, {}, {"style": "club", "extra": 1}):
            r = await client.post("/api/effects/venue-style", json=bad)
            assert r.status_code == 422, bad
        assert parity_engine.venue_style.style == "stage"  # nothing changed
        back = (await client.post("/api/effects/venue-style", json={"style": "club"})).json()
        assert back["style"] == "club" and back["full_black_allowed"] is True
