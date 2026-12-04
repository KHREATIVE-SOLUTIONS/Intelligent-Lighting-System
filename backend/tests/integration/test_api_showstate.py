"""
#72: the show-state link over HTTP and the WebSocket
====================================================

The role (lead or follow) round-trips through POST/GET /api/effects/palettes
and is saved with the palette settings; GET /api/effects/showstate shows the
live message; /ws/showstate streams it and takes the VJ app's show-state,
refusing bad messages without closing. docs/SHOWSTATE_LINK.md.
"""

import json

import pytest
from httpx import AsyncClient
from starlette.testclient import TestClient

from app.api.endpoints import effects as effects_api
from app.core.config import settings
from app.main import app
from app.services.effects import palettes as P
from app.services.effects import showstate as S
from app.services.effects.effects_engine import EffectsEngine
from app.services.effects.fixture_groups import Fixture, FixtureGroupManager


def _engine():
    engine = EffectsEngine()
    manager = FixtureGroupManager()
    manager.add_fixtures([
        Fixture(id=f"f{i}", name=f"Par {i}", dmx_address=1 + 4 * i, x=float(i), z=1.0,
                fixture_type="wash", pan_range=0.0, tilt_range=0.0,
                channels={"dimmer": 0, "red": 1, "green": 2, "blue": 3})
        for i in range(4)
    ])
    engine.set_fixture_manager(manager)
    return engine


@pytest.fixture
def showstate_engine():
    engine = _engine()
    saved = (getattr(app.state, "effects_engine", None), effects_api._effects_engine)
    app.state.effects_engine = engine
    effects_api.set_effects_engine(engine)
    yield engine
    app.state.effects_engine, effects_api._effects_engine = saved


def _feed(engine, level):
    engine.update_audio(energy=level, bass=0.4, mid=0.4, high=0.3, spectral_flux=0.05, bpm=128,
                        programme_level=0.6)
    engine.update(1 / 60)


VJ = {"type": "showstate", "version": 1, "source": "vj",
      "palette": {"keys": [[0, 255, 0], [255, 128, 0]]}, "energy": {"level": 0.8, "tier": "high"}}


class TestShowStateApi:

    @pytest.mark.asyncio
    async def test_the_role_round_trips_and_is_saved_with_the_palette_settings(self, client: AsyncClient,
                                                                             showstate_engine, tmp_path):
        showstate_engine.palette_settings.load(tmp_path)
        got = (await client.get("/api/effects/palettes")).json()
        assert got["showstate"]["role"] == "lead" and got["showstate"]["version"] == S.SCHEMA_VERSION
        for sent, want in (("follow", "follow"), ("lead", "lead"), ("FOLLOW", "follow")):
            r = await client.post("/api/effects/palettes", json={"role": sent})
            assert r.status_code == 200, (sent, r.text)
            assert r.json()["showstate"]["role"] == want
            assert showstate_engine.palette_settings.role == want
            assert (await client.get("/api/effects/palettes")).json()["showstate"]["role"] == want
            reloaded = P.PaletteSettings()
            reloaded.load(tmp_path)
            assert reloaded.role == want                         # saved in palettes.json
            assert json.loads((tmp_path / P.FILENAME).read_text())["role"] == want
        for bad in ({"role": "leader"}, {"role": 1}, {"role": ""}, {"role": "lead", "cap": 4},
                    {"role": "lead", "colour": "rainbow"}):
            r = await client.post("/api/effects/palettes", json=bad)
            assert r.status_code == 422, bad
        assert showstate_engine.palette_settings.role == "follow"   # nothing changed, not even the valid half
        # The role sits beside the settings, which keep their #71 shape.
        assert "role" not in got["settings"]
        # A bad role in the file is lead.
        (tmp_path / P.FILENAME).write_text(json.dumps({"role": "boss", "cap": "2"}))
        reloaded = P.PaletteSettings()
        reloaded.load(tmp_path)
        assert reloaded.role == "lead" and reloaded.cap == "2"

    @pytest.mark.asyncio
    async def test_get_showstate_returns_the_live_message_and_the_link(self, client: AsyncClient, showstate_engine):
        showstate_engine.update(1 / 60)
        body = (await client.get("/api/effects/showstate")).json()
        assert body["message"]["type"] == "showstate" and body["message"]["version"] == 1
        assert body["link"]["role"] == "lead" and body["link"]["following"] is False

    @pytest.mark.asyncio
    async def test_get_showstate_carries_the_approved_tier(self, client: AsyncClient, showstate_engine):
        """#75: calm / mid / high / peak on the approved lines, of the message's own level."""
        for level, want in ((0.10, "calm"), (0.29, "calm"), (0.30, "mid"), (0.60, "high"), (0.90, "peak")):
            _feed(showstate_engine, level)
            message = (await client.get("/api/effects/showstate")).json()["message"]
            assert message["version"] == 1 and message["version_minor"] == S.SCHEMA_VERSION_MINOR == 2
            assert message["energy"]["level"] == pytest.approx(level, abs=1e-4)
            assert message["energy"]["tier"] == want, (level, message["energy"])
            assert message["energy"]["tier_index"] == S.TIERS.index(want)
        # Going down, the tier is held 0.03 under its line (0.78 alone would be high).
        _feed(showstate_engine, 0.78)
        assert (await client.get("/api/effects/showstate")).json()["message"]["energy"]["tier"] == "peak"
        _feed(showstate_engine, 0.70)
        assert (await client.get("/api/effects/showstate")).json()["message"]["energy"]["tier"] == "high"


@pytest.fixture
def open_client(monkeypatch, showstate_engine):
    monkeypatch.setattr(settings, "AUTH_ENABLED", False)
    return TestClient(app)


def test_the_socket_streams_the_message_and_follows_the_vj(open_client, showstate_engine):
    showstate_engine.palette_settings.set(role="follow")
    with open_client.websocket_connect("/ws/showstate") as ws:
        first = [ws.receive_json() for _ in range(3)]
        assert [m["type"] for m in first] == ["showstate"] * 3
        assert all(m["version"] == S.SCHEMA_VERSION and m["role"] == "follow" for m in first)
        assert [m["seq"] for m in first] == sorted(m["seq"] for m in first)
        ws.send_text("not json")
        ws.send_json({"type": "showstate", "version": 99, "source": "vj"})
        ws.send_text("x" * (S.MAX_MESSAGE_BYTES + 1))
        ws.send_json(VJ)
        # Still open, and the good message was taken.
        for _ in range(40):
            msg = ws.receive_json()
            if showstate_engine.showstate_link.accepted:
                break
        assert msg["type"] == "showstate"
        link = showstate_engine.showstate_link
        assert link.accepted == 1 and link.refused == 3
        assert link.last.keys[0] == (0.0, 1.0, 0.0) and link.last.level == 0.8
    showstate_engine.palette_settings.set(role="lead")


def test_the_socket_carries_the_approved_tier_and_takes_peak_from_the_vj(open_client, showstate_engine):
    """#75: the stream's tier is the approved one, and a followed VJ may send `peak`."""
    showstate_engine.palette_settings.set(role="follow")
    _feed(showstate_engine, 0.90)
    with open_client.websocket_connect("/ws/showstate") as ws:
        msg = ws.receive_json()
        assert msg["version"] == 1 and msg["version_minor"] == 2
        assert msg["energy"]["tier"] == "peak" and msg["energy"]["tier_index"] == 3
        assert msg["energy"]["level"] == pytest.approx(0.90, abs=1e-4)
        ws.send_json({"type": "showstate", "version": 1, "source": "vj", "energy": {"tier": "peak"}})
        ws.send_json({"type": "showstate", "version": 1, "source": "vj", "energy": {"tier": "loud"}})
        for _ in range(40):
            msg = ws.receive_json()
            link = showstate_engine.showstate_link
            if link.accepted and link.refused:
                break
        assert link.accepted == 1 and link.refused == 1
        assert link.last.tier == "peak" and link.last.level == pytest.approx(S.TIER_LEVELS["peak"])
        assert link.last_error == "energy.tier must be calm, mid, high or peak"
        # What the VJ sent never moves the published tier or level.
        assert msg["energy"]["tier"] == "peak" and msg["energy"]["level"] == pytest.approx(0.90, abs=1e-4)
        _feed(showstate_engine, 0.10)
        for _ in range(40):
            msg = ws.receive_json()
            if msg["energy"]["tier"] != "peak":
                break
        assert msg["energy"]["tier"] == "calm" and msg["energy"]["tier_index"] == 0
    showstate_engine.palette_settings.set(role="lead")


# --- #76: the tier's memory moves on the engine's frames; GET and the socket only read it ---------


def _audio(engine, level):
    """New audio with no frame after it."""
    engine.update_audio(energy=level, bass=0.4, mid=0.4, high=0.3, spectral_flux=0.05, bpm=128,
                        programme_level=0.6)


class TestShowStateTierTick:

    @pytest.mark.asyncio
    async def test_get_after_a_stretch_with_no_reader_reports_the_tier_the_level_is_in(
            self, client: AsyncClient, showstate_engine):
        _feed(showstate_engine, 0.56)
        assert (await client.get("/api/effects/showstate")).json()["message"]["energy"]["tier"] == "high"
        for _ in range(60):                             # nobody reading: the level leaves high
            _feed(showstate_engine, 0.40)
        for _ in range(60):                             # and comes back inside high's band
            _feed(showstate_engine, 0.53)
        energy = (await client.get("/api/effects/showstate")).json()["message"]["energy"]
        assert energy["level"] == pytest.approx(0.53, abs=1e-4)
        assert energy["tier"] == "mid" and energy["tier_index"] == 1      # not the high from the last GET
        # The same through peak's band.
        for level in (0.85, 0.60, 0.78):
            _feed(showstate_engine, level)
        assert (await client.get("/api/effects/showstate")).json()["message"]["energy"]["tier"] == "high"

    @pytest.mark.asyncio
    async def test_get_never_moves_the_tiers_memory(self, client: AsyncClient, showstate_engine):
        _feed(showstate_engine, 0.56)
        tracker = showstate_engine.showstate_tier
        before = dict(vars(tracker))
        assert before["level_tier"] == 2
        # New audio and no frame: the GET reads the level against the memory and leaves it.
        _audio(showstate_engine, 0.40)
        for _ in range(5):
            assert (await client.get("/api/effects/showstate")).json()["message"]["energy"]["tier"] == "mid"
        assert vars(tracker) == before
        _audio(showstate_engine, 0.53)
        assert (await client.get("/api/effects/showstate")).json()["message"]["energy"]["tier"] == "high"
        assert vars(tracker) == before


def test_the_socket_and_get_see_the_same_tier_after_a_quiet_stretch(open_client, showstate_engine):
    """#76: a socket that connects late and a GET read the same memory."""
    _feed(showstate_engine, 0.56)
    with open_client.websocket_connect("/ws/showstate") as ws:
        assert ws.receive_json()["energy"]["tier"] == "high"
    for level in [0.40] * 30 + [0.53] * 30:              # no reader at all
        _feed(showstate_engine, level)
    before = dict(vars(showstate_engine.showstate_tier))
    with open_client.websocket_connect("/ws/showstate") as ws:
        streamed = [ws.receive_json()["energy"] for _ in range(5)]
        got = open_client.get("/api/effects/showstate").json()["message"]["energy"]
    assert all(e == got for e in streamed), (streamed, got)
    assert got["tier"] == "mid" and got["tier_index"] == 1
    assert vars(showstate_engine.showstate_tier) == before
