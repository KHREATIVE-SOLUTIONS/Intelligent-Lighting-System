"""D9: GET/POST /api/fixtures/{id}/realism, the realism block in the rig's
fixture data (what the previs reads), and a live profile edit reaching the
running show's fixtures. docs/DIMMER_EFFECTS.md."""

from types import SimpleNamespace

import pytest
from httpx import AsyncClient

from app.services.dmx.fixture_realism import LAMP_DEFAULTS
from app.services.effects.fixture_groups import Fixture, FixtureGroupManager


async def _profile(client: AsyncClient, data) -> int:
    response = await client.post("/api/fixtures/", json=data)
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.mark.asyncio
async def test_get_realism_defaults_for_an_led_profile(client: AsyncClient, sample_fixture_data):
    fixture_id = await _profile(client, sample_fixture_data)
    response = await client.get(f"/api/fixtures/{fixture_id}/realism")
    assert response.status_code == 200
    body = response.json()
    assert body["set"] == {"dimmer_curve": None, "lamp_type": None, "rise_ms": None, "fall_ms": None}
    realism = body["realism"]
    assert realism["lamp_type"] == "led" and realism["dimmer_curve"] == "linear"
    assert realism["rise_ms"] == 0.0 and realism["fall_ms"] == 0.0 and realism["instant"] is True
    assert {c["value"] for c in body["options"]["curves"]} == {
        "none", "linear", "square", "inverse_square", "s_curve"}


@pytest.mark.asyncio
async def test_a_dimmer_type_profile_is_tungsten_with_square_law(client: AsyncClient, sample_fixture_data):
    data = dict(sample_fixture_data, fixture_type="dimmer", model="Dimmer pack", has_rgb=False,
                modes=[{"name": "1ch", "channel_count": 1, "channels": [
                    {"channel_number": 1, "channel_type": "dimmer", "name": "Dimmer"}]}])
    fixture_id = await _profile(client, data)
    realism = (await client.get(f"/api/fixtures/{fixture_id}/realism")).json()["realism"]
    assert realism["lamp_type"] == "tungsten" and realism["dimmer_curve"] == "square"
    assert realism["rise_ms"] == LAMP_DEFAULTS["tungsten"]["rise_ms"]

    # RGB emitters are stronger evidence than the type: that profile is an LED.
    rgb_id = await _profile(client, dict(sample_fixture_data, fixture_type="dimmer", has_rgb=True))
    assert (await client.get(f"/api/fixtures/{rgb_id}/realism")).json()["realism"]["lamp_type"] == "led"


@pytest.mark.asyncio
async def test_post_realism_sets_resets_and_validates(client: AsyncClient, sample_fixture_data):
    fixture_id = await _profile(client, sample_fixture_data)
    url = f"/api/fixtures/{fixture_id}/realism"

    response = await client.post(url, json={"lamp_type": "discharge", "dimmer_curve": "S-curve",
                                             "rise_ms": 60})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["set"]["dimmer_curve"] == "s_curve" and body["set"]["lamp_type"] == "discharge"
    assert body["realism"]["rise_ms"] == 60.0
    assert body["realism"]["fall_ms"] == LAMP_DEFAULTS["discharge"]["fall_ms"]

    # Only what is sent changes; null puts one back to the default.
    body = (await client.post(url, json={"dimmer_curve": None})).json()
    assert body["set"]["dimmer_curve"] is None and body["set"]["lamp_type"] == "discharge"
    assert body["realism"]["dimmer_curve"] == "linear"  # discharge's default

    for bad in ({"dimmer_curve": "cubic"}, {"lamp_type": "candle"}, {"rise_ms": -1},
                {"fall_ms": 6000}, {"rise_ms": "fast"}, {"colour": "red"}):
        refused = await client.post(url, json=bad)
        assert refused.status_code == 422, (bad, refused.text)
    after = (await client.get(url)).json()["set"]
    assert after == {"dimmer_curve": None, "lamp_type": "discharge", "rise_ms": 60.0, "fall_ms": None}

    assert (await client.get("/api/fixtures/999999/realism")).status_code == 404
    assert (await client.post("/api/fixtures/999999/realism", json={})).status_code == 404


@pytest.mark.asyncio
async def test_rig_fixture_data_carries_the_realism_the_previs_reads(
        client: AsyncClient, sample_rig_data, sample_fixture_data):
    fixture_id = await _profile(client, sample_fixture_data)
    await client.post(f"/api/fixtures/{fixture_id}/realism",
                      json={"lamp_type": "tungsten", "rise_ms": 250, "fall_ms": 400})
    rig_id = (await client.post("/api/rigs/", json=sample_rig_data)).json()["id"]
    added = await client.post(f"/api/rigs/{rig_id}/fixtures",
                              json={"fixture_id": fixture_id, "dmx_address": 1})
    assert added.status_code == 201, added.text
    rig = (await client.get(f"/api/rigs/{rig_id}")).json()
    nested = rig["fixtures"][0]["fixture"]
    assert nested["realism"]["lamp_type"] == "tungsten"
    assert nested["realism"]["rise_ms"] == 250.0 and nested["realism"]["fall_ms"] == 400.0
    assert nested["realism"]["dimmer_curve"] == "square" and nested["realism"]["instant"] is False


@pytest.mark.asyncio
async def test_a_profile_edit_reaches_the_running_show(client: AsyncClient, sample_fixture_data, monkeypatch):
    from app.main import app

    fixture_id = await _profile(client, sample_fixture_data)
    manager = FixtureGroupManager()
    built = Fixture(id="rf1", name="a", dmx_address=1, channels={"dimmer": 0})
    built.profile_id = fixture_id
    other = Fixture(id="rf2", name="b", dmx_address=11, channels={"dimmer": 0})
    other.profile_id = fixture_id + 1000
    manager.add_fixtures([built, other])
    monkeypatch.setattr(app.state, "effects_engine", SimpleNamespace(fixtures=manager), raising=False)

    body = (await client.post(f"/api/fixtures/{fixture_id}/realism",
                              json={"dimmer_curve": "square", "lamp_type": "tungsten"})).json()
    assert body["live_fixtures_updated"] == 1
    assert built.dimmer_curve == "square" and built.lamp_type == "tungsten"
    assert built.rise_ms == LAMP_DEFAULTS["tungsten"]["rise_ms"]
    assert other.dimmer_curve == "linear"  # another profile's fixture is left alone
