"""
Palette libraries (D12b) over HTTP
==================================

GET/POST /api/effects/palettes: which palette libraries the automatic show
recalls (colour schemes, gobo/beam palettes, position palettes). All off by
default; a POST is a setting only and fires nothing. docs/DIMMER_EFFECTS.md (D12b).
"""

import pytest
from httpx import AsyncClient

from app.api.endpoints import effects as effects_api
from app.main import app
from app.services.effects import palettes as P
from app.services.effects.effects_engine import EffectsEngine
from app.services.effects.fixture_groups import Fixture, FixtureGroupManager


@pytest.fixture
def palette_engine():
    engine = EffectsEngine()
    manager = FixtureGroupManager()
    manager.add_fixtures([
        Fixture(id=f"f{i}", name=f"Par {i}", dmx_address=1 + 4 * i, x=float(i), z=1.0,
                fixture_type="wash", pan_range=0.0, tilt_range=0.0,
                channels={"dimmer": 0, "red": 1, "green": 2, "blue": 3})
        for i in range(4)
    ])
    engine.set_fixture_manager(manager)
    saved = (getattr(app.state, "effects_engine", None), effects_api._effects_engine)
    app.state.effects_engine = engine
    effects_api.set_effects_engine(engine)
    yield engine
    app.state.effects_engine, effects_api._effects_engine = saved


class TestPaletteApi:

    @pytest.mark.asyncio
    async def test_palette_settings_default_round_trip_and_validation(self, client: AsyncClient, palette_engine):
        got = (await client.get("/api/effects/palettes")).json()
        # #71: the cap (3 key colours) is on by default.
        assert got["settings"] == {"colour": "designed", "gobo": "off", "position": "looks", "cap": "3"}
        assert got["defaults"] == got["settings"]
        assert got["colour"]["scheme"] is None and got["gobo"]["palette"] is None
        r = await client.post("/api/effects/palettes", json={"colour": "library"})
        assert r.status_code == 200
        assert r.json()["settings"] == {"colour": "library", "gobo": "off", "position": "looks", "cap": "3"}
        assert palette_engine.palette_settings.colour_library
        r = await client.post("/api/effects/palettes", json={"gobo": "auto", "position": "focus"})
        assert r.json()["settings"] == {"colour": "library", "gobo": "auto", "position": "focus", "cap": "3"}
        for bad in ({"colour": "rainbow"}, {"gobo": "on"}, {"colour": "designed", "extra": 1},
                    {"colour": "designed", "position": "nowhere"}):
            r = await client.post("/api/effects/palettes", json=bad)
            assert r.status_code == 422, bad
        # Nothing changed on a bad request, not even the valid half of it.
        assert palette_engine.palette_settings.as_dict() == {"colour": "library", "gobo": "auto",
                                                            "position": "focus", "cap": "3"}
        status = (await client.get("/api/effects/group-dimmer/busking")).json()
        assert status["palettes"]["settings"]["colour"] == "library"
        back = (await client.post("/api/effects/palettes",
                                  json={"colour": "designed", "gobo": "off", "position": "looks"})).json()
        assert back["settings"] == back["defaults"]

    @pytest.mark.asyncio
    async def test_palette_cap_round_trips_2_3_and_off_and_is_remembered(self, client: AsyncClient,
                                                                         palette_engine, tmp_path):
        """#71: the cap goes through the API as 2, 3 or off, is saved with the other
        palette settings in palettes.json, and a bad value changes nothing."""
        palette_engine.palette_settings.load(tmp_path)          # remembered here from now on
        got = (await client.get("/api/effects/palettes")).json()
        assert got["settings"]["cap"] == "3" and got["defaults"]["cap"] == "3"
        assert got["cap"]["setting"] == "3" and got["cap"]["colours"] == 3
        for sent, want, colours in ((2, "2", 2), ("off", "off", None), ("3", "3", 3), ("2", "2", 2),
                                    ("OFF", "off", None)):
            r = await client.post("/api/effects/palettes", json={"cap": sent})
            assert r.status_code == 200, (sent, r.text)
            body = r.json()
            assert body["settings"]["cap"] == want
            assert body["cap"]["setting"] == want and body["cap"]["colours"] == colours
            assert palette_engine.palette_settings.cap == want
            again = (await client.get("/api/effects/palettes")).json()
            assert again["settings"]["cap"] == want
            reloaded = P.PaletteSettings()
            reloaded.load(tmp_path)
            assert reloaded.cap == want                          # saved with the other settings
        # Off: the engine applies no cap and holds no palette.
        palette_engine.update(1 / 60)
        assert palette_engine.palette_cap.palette is None
        for bad in ({"cap": 4}, {"cap": 1}, {"cap": "three"}, {"cap": True}, {"cap": 2.5},
                    {"cap": "2", "colour": "rainbow"}):
            r = await client.post("/api/effects/palettes", json=bad)
            assert r.status_code == 422, bad
        assert palette_engine.palette_settings.cap == "off"     # nothing changed, not even the valid half
        r = await client.post("/api/effects/palettes", json={"cap": 3})
        assert r.json()["settings"]["cap"] == "3"
