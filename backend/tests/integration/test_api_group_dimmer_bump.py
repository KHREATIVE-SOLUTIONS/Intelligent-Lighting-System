"""
Group dimmer (D1 beat bump) over HTTP
=====================================

Start, reconfigure, stop and tap; the selection order survives the API, is
kept on the live rig (rigs.group_orders), and the rig loader builds the group
in that order next time. docs/DIMMER_EFFECTS.md.
"""

import uuid

import pytest
from httpx import AsyncClient

from app.api.endpoints import effects as effects_api
from app.main import app
from app.models.fixture import ChannelType, Fixture as FixtureProfile, FixtureChannel, FixtureMode, FixtureType
from app.services.effects.effects_engine import EffectsEngine
from app.services.rig.rig_loader import build_manager_for_rig_id
from tests.integration.test_api_readiness import make_rig

BASE = "/api/effects/group-dimmer"


@pytest.fixture
def live_engine():
    engine = EffectsEngine()
    saved = (getattr(app.state, "effects_engine", None), getattr(app.state, "live_rig", None),
             effects_api._effects_engine)
    app.state.effects_engine = engine
    effects_api.set_effects_engine(engine)
    yield engine
    app.state.effects_engine, app.state.live_rig, effects_api._effects_engine = saved


async def dimmer_par(db):
    # The start endpoint commits, so each test's profile needs its own source id.
    fixture = FixtureProfile(manufacturer="Test", model="Bump Par", fixture_type=FixtureType.SPOT,
                             source_id=f"test-bump-par-{uuid.uuid4().hex[:8]}", pan_range=0.0, tilt_range=0.0)
    db.add(fixture)
    await db.flush()
    mode = FixtureMode(fixture_id=fixture.id, name="1-Channel", channel_count=1)
    db.add(mode)
    await db.flush()
    db.add(FixtureChannel(mode_id=mode.id, channel_number=1, channel_type=ChannelType.DIMMER, name="Dimmer"))
    await db.flush()
    return fixture, mode


async def three_spots(db):
    # Patched left to right, selected right, left, centre.
    par = await dimmer_par(db)
    rig, rows = await make_rig(db, [{"x": x, "profile": par} for x in (-2.0, 0.0, 2.0)], name="Bump rig")
    manager = await build_manager_for_rig_id(db, rig.id)
    from app.services.rig.rig_loader import get_rig_diagnostics
    assert len(manager.fixtures) == 3, get_rig_diagnostics(manager).summary()
    return rig, [f"rf{row.id}" for row in rows]


class TestGroupDimmerApi:

    @pytest.mark.asyncio
    async def test_phase_reset_is_in_the_start_body_and_the_status(self, client: AsyncClient, db_session,
                                                                   live_engine):
        rig, ids = await three_spots(db_session)
        live_engine.set_fixture_manager(await build_manager_for_rig_id(db_session, rig.id))
        app.state.live_rig = {"id": rig.id, "demo": True}

        # D6: a chase defaults to the phrase line; a bump has no lap to reset.
        response = await client.post(BASE + "/start", json={"group": "Spots", "fixture_ids": ids, "effect": "chase"})
        assert response.status_code == 200, response.text
        effect = response.json()["effects"][0]
        assert effect["reset"] == "phrase"
        assert {"resets", "resets_skipped_for_flash_limit", "reset_every_beats", "first_step_beat"} <= set(effect)
        assert response.json()["reset_modes"] == ["none", "bar", "phrase"]

        response = await client.post(BASE + "/start", json={"group": "Spots", "effect": "wave", "reset": "bar"})
        assert response.json()["effects"][0]["reset"] == "bar"
        status = (await client.get(BASE)).json()
        assert status["effects"][0]["reset"] == "bar"
        assert "reset" in status["auto"]

        response = await client.post(BASE + "/start", json={"group": "Spots", "effect": "beat_bump"})
        assert response.json()["effects"][0]["reset"] == "none"
        response = await client.post(BASE + "/start", json={"group": "Spots", "effect": "chase", "reset": "often"})
        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_selection_order_is_kept_saved_and_reloaded(self, client: AsyncClient, db_session, live_engine):
        rig, ids = await three_spots(db_session)
        live_engine.set_fixture_manager(await build_manager_for_rig_id(db_session, rig.id))
        app.state.live_rig = {"id": rig.id, "demo": False}
        picked = [ids[2], ids[0], ids[1]]

        response = await client.post(BASE + "/start", json={
            "group": "Spots", "fixture_ids": picked, "decay_ms": 150, "downbeat_only": True,
        })
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["order"] == picked
        assert body["order_saved_to_rig"] == rig.id
        effect = body["effects"][0]
        assert effect["effect"] == "beat_bump" and effect["downbeat_only"] is True and effect["decay_ms"] == 150

        await db_session.refresh(rig)
        assert rig.group_orders == {"Spots": picked}
        reloaded = await build_manager_for_rig_id(db_session, rig.id)
        assert reloaded.get_group("Spots").fixture_ids == picked

        # Reconfigure from the stored order, reversed; and by position.
        response = await client.post(BASE + "/start", json={"group": "Spots", "order_mode": "reverse"})
        assert response.json()["order"] == picked[::-1]
        response = await client.post(BASE + "/start", json={"group": "Spots", "order_mode": "left_to_right"})
        assert response.json()["order"] == ids

        status = (await client.get(BASE)).json()
        assert status["effects"][0]["order"] == ids
        assert "centre_out" in status["order_modes"]

        response = await client.post(BASE + "/stop", json={"group": "Spots"})
        assert response.json()["stopped"] == ["Spots"] and response.json()["effects"] == []
        assert not live_engine.group_dimmers.active

    @pytest.mark.asyncio
    async def test_start_odd_even_with_a_split(self, client: AsyncClient, db_session, live_engine):
        rig, ids = await three_spots(db_session)
        live_engine.set_fixture_manager(await build_manager_for_rig_id(db_session, rig.id))
        picked = [ids[2], ids[0], ids[1]]

        response = await client.post(BASE + "/start", json={
            "group": "Spots", "fixture_ids": picked, "effect": "odd_even", "save_order": False,
        })
        assert response.status_code == 200, response.text
        effect = response.json()["effects"][0]
        assert effect["effect"] == "odd_even" and effect["split"] == "odd_even"
        # Odd by selection order: the 1st and 3rd picked.
        assert effect["sides"] == {"a": [ids[2], ids[1]], "b": [ids[0]]}

        response = await client.post(BASE + "/start", json={"group": "Spots", "fixture_ids": picked,
                                                            "effect": "odd_even", "split": "inside_outside",
                                                            "save_order": False})
        assert response.json()["effects"][0]["sides"] == {"a": [ids[0]], "b": [ids[2], ids[1]]}
        status = (await client.get(BASE)).json()
        assert "odd_even" in status["available_effects"] and "left_right" in status["splits"]
        assert (await client.post(BASE + "/start", json={"group": "Spots", "fixture_ids": picked,
                                                         "effect": "odd_even", "split": "zigzag"})).status_code == 400
        await client.post(BASE + "/stop", json={})
        assert not live_engine.group_dimmers.active

    @pytest.mark.asyncio
    async def test_start_a_chase_with_its_settings(self, client: AsyncClient, db_session, live_engine):
        rig, ids = await three_spots(db_session)
        live_engine.set_fixture_manager(await build_manager_for_rig_id(db_session, rig.id))
        picked = [ids[2], ids[0], ids[1]]

        response = await client.post(BASE + "/start", json={
            "group": "Spots", "fixture_ids": picked, "effect": "chase", "direction": "bounce",
            "speed_beats": 0.5, "width": 2, "fade": 0.25, "blocks": 1, "wings": 1, "high": 0.8,
            "save_order": False,
        })
        assert response.status_code == 200, response.text
        effect = response.json()["effects"][0]
        assert effect["effect"] == "chase" and effect["direction"] == "bounce"
        assert effect["speed_beats"] == 0.5 and effect["width"] == 2 and effect["fade"] == 0.25
        assert effect["high"] == 0.8 and effect["low"] == 0.0
        assert effect["slots"] == [[fid] for fid in picked]  # selection order, one fixture a step
        assert effect["stride_beats"] is None

        status = (await client.get(BASE)).json()
        assert "chase" in status["available_effects"] and "centre_out" in status["directions"]
        assert status["speeds"] == [0.25, 0.5, 1.0, 2.0, 4.0]
        bad = {"group": "Spots", "fixture_ids": picked, "effect": "chase", "save_order": False}
        assert (await client.post(BASE + "/start", json={**bad, "speed_beats": 3})).status_code == 400
        assert (await client.post(BASE + "/start", json={**bad, "direction": "zigzag"})).status_code == 400
        assert (await client.post(BASE + "/start", json={**bad, "width": 0})).status_code == 422
        await client.post(BASE + "/stop", json={})
        assert not live_engine.group_dimmers.active

    @pytest.mark.asyncio
    async def test_start_a_wave_with_its_settings(self, client: AsyncClient, db_session, live_engine):
        rig, ids = await three_spots(db_session)
        live_engine.set_fixture_manager(await build_manager_for_rig_id(db_session, rig.id))
        picked = [ids[2], ids[0], ids[1]]

        response = await client.post(BASE + "/start", json={
            "group": "Spots", "fixture_ids": picked, "effect": "wave", "shape": "pulse", "duty": 0.4,
            "cycle_beats": 8, "spread_deg": 360, "direction": "reverse", "save_order": False,
        })
        assert response.status_code == 200, response.text
        effect = response.json()["effects"][0]
        assert effect["effect"] == "wave" and effect["shape"] == "pulse" and effect["duty"] == 0.4
        assert effect["cycle_beats"] == 8.0 and effect["spread_deg"] == 360.0
        assert effect["high"] == 1.0 and effect["low"] == 0.0 and effect["stride_beats"] is None
        # Selection order, reversed by the direction: the last picked leads.
        assert effect["slots"] == [[fid] for fid in picked]
        assert effect["slot_phase_deg"] == [240.0, 120.0, 0.0]

        status = (await client.get(BASE)).json()
        assert "wave" in status["available_effects"]
        assert status["shapes"] == ["sine", "saw", "ramp", "square", "pulse"]
        assert status["wave_speeds"] == [0.25, 0.5, 1.0, 2.0, 4.0, 8.0]
        assert status["wave_directions"] == ["forward", "reverse", "bounce"]
        bad = {"group": "Spots", "fixture_ids": picked, "effect": "wave", "save_order": False}
        assert (await client.post(BASE + "/start", json={**bad, "shape": "zigzag"})).status_code == 400
        assert (await client.post(BASE + "/start", json={**bad, "cycle_beats": 3})).status_code == 400
        assert (await client.post(BASE + "/start", json={**bad, "direction": "centre_out"})).status_code == 400
        assert (await client.post(BASE + "/start", json={**bad, "duty": 1.0})).status_code == 422
        await client.post(BASE + "/stop", json={})
        assert not live_engine.group_dimmers.active

    @pytest.mark.asyncio
    async def test_tap_tempo(self, client: AsyncClient, live_engine):
        first = (await client.post(BASE + "/tap")).json()
        assert first["tap_bpm"] is None
        live_engine.time += 0.5
        second = (await client.post(BASE + "/tap")).json()
        assert second["tap_bpm"] == pytest.approx(120.0)

    @pytest.mark.asyncio
    async def test_bad_requests_are_refused(self, client: AsyncClient, db_session, live_engine):
        rig, ids = await three_spots(db_session)
        live_engine.set_fixture_manager(await build_manager_for_rig_id(db_session, rig.id))

        assert (await client.post(BASE + "/start", json={"group": "Nope"})).status_code == 404
        assert (await client.post(BASE + "/start", json={"group": "Spots", "fixture_ids": ["rf999999"]})).status_code == 400
        assert (await client.post(BASE + "/start", json={"group": "Spots", "effect": "lightning"})).status_code == 400
        assert (await client.post(BASE + "/start", json={"group": "Spots", "order_mode": "by_id"})).status_code == 400
        assert (await client.post(BASE + "/start", json={"group": "Spots", "decay_ms": 5})).status_code == 422
        assert not live_engine.group_dimmers.active

    @pytest.mark.asyncio
    async def test_the_automatic_layer_is_reported_and_switched(self, client: AsyncClient, live_engine):
        """D5: on by default, read-only status in the group dimmer status, and an on/off switch."""
        status = (await client.get(BASE)).json()
        auto = status["auto"]
        assert auto["enabled"] is True and auto["engaged"] is False  # no playback yet
        for key in ("effect", "rate_beats", "group", "order_mode", "order", "layers", "history"):
            assert key in auto
        off = (await client.post(BASE + "/auto", json={"enabled": False})).json()
        assert off["enabled"] is False and live_engine.config.auto_dimmer_effects is False
        assert (await client.get(BASE + "/auto")).json()["enabled"] is False
        assert (await client.post(BASE + "/auto", json={"enabled": True})).json()["enabled"] is True
        assert (await client.post(BASE + "/auto", json={})).status_code == 422
