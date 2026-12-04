"""
#73: the colour and energy source modes over HTTP
=================================================

colour_source, energy_source and manual_colours round-trip through POST/GET
/api/effects/palettes and are saved in palettes.json; #72's role still works
and maps to them; a bad value is a 422 that changes nothing.
docs/COLOUR_SOURCE_MODES.md.
"""

import json

import pytest
from httpx import AsyncClient

from app.services.effects import colour_source as CS
from app.services.effects import palettes as P

from .test_api_showstate import showstate_engine  # noqa: F401  (a fixture)


@pytest.fixture
def source_engine(showstate_engine):  # noqa: F811
    # No real capture adapters: nothing may listen on a port from an API test.
    showstate_engine.external_source = CS.ExternalSource(clock=lambda: float(showstate_engine.time), adapters=[])
    return showstate_engine


class TestColourSourceApi:

    @pytest.mark.asyncio
    async def test_the_modes_round_trip_and_are_saved(self, client: AsyncClient, source_engine, tmp_path):
        source_engine.palette_settings.load(tmp_path)
        got = (await client.get("/api/effects/palettes")).json()
        assert got["source"]["colour_source"] == "lead" and got["source"]["energy_source"] == "local"
        assert got["source"]["choices"]["colour_source"] == list(CS.COLOUR_SOURCES)
        assert "colour_source" not in got["settings"]             # the #71 settings keep their shape
        for body in ({"colour_source": "follow_external"},
                     {"colour_source": "manual", "manual_colours": ["#ff0000", [0, 255, 0], "#0000ff"]},
                     {"energy_source": "follow_source"},
                     {"colour_source": "FOLLOW_VJ", "energy_source": "local"}):
            r = await client.post("/api/effects/palettes", json=body)
            assert r.status_code == 200, (body, r.text)
            src = r.json()["source"]
            again = (await client.get("/api/effects/palettes")).json()["source"]
            assert again["colour_source"] == src["colour_source"]
            assert again["energy_source"] == src["energy_source"]
            reloaded = P.PaletteSettings()
            reloaded.load(tmp_path)
            assert reloaded.source_dict() == source_engine.palette_settings.source_dict()
            if "colour_source" in body:
                assert src["colour_source"] == body["colour_source"].lower()
        s = source_engine.palette_settings
        assert (s.colour_source, s.energy_source) == ("follow_vj", "local")
        assert s.manual_colours == ("#ff0000", "#00ff00", "#0000ff")
        saved = json.loads((tmp_path / P.FILENAME).read_text())
        assert saved["colour_source"] == "follow_vj" and saved["role"] == "follow"
        # The adapters the engine has (none here, so nothing listens) are listed in the external block;
        # their disabled reasons are tested in tests/unit/test_colour_source_modes.py.
        external = (await client.get("/api/effects/palettes")).json()["source"]["external"]
        assert external["adapters"] == [] and external["active"] is False

    @pytest.mark.asyncio
    async def test_the_old_role_still_works_and_maps_to_the_sources(self, client: AsyncClient, source_engine,
                                                                    tmp_path):
        source_engine.palette_settings.load(tmp_path)
        r = await client.post("/api/effects/palettes", json={"role": "follow"})
        assert r.status_code == 200
        body = r.json()
        assert body["showstate"]["role"] == "follow"
        assert (body["source"]["colour_source"], body["source"]["energy_source"]) == ("follow_vj", "follow_source")
        r = await client.post("/api/effects/palettes", json={"role": "lead"})
        body = r.json()
        assert body["showstate"]["role"] == "lead"
        assert (body["source"]["colour_source"], body["source"]["energy_source"]) == ("lead", "local")
        # A colour source sets the role it implies.
        r = await client.post("/api/effects/palettes", json={"colour_source": "follow_vj"})
        assert r.json()["showstate"]["role"] == "follow"
        r = await client.post("/api/effects/palettes", json={"colour_source": "manual"})
        assert r.json()["showstate"]["role"] == "lead"

    @pytest.mark.asyncio
    async def test_a_bad_value_is_a_422_and_changes_nothing(self, client: AsyncClient, source_engine, tmp_path):
        source_engine.palette_settings.load(tmp_path)
        await client.post("/api/effects/palettes", json={"colour_source": "manual", "energy_source": "follow_source"})
        before = source_engine.palette_settings.file_dict()
        for bad in ({"colour_source": "projector"}, {"energy_source": "vj"}, {"colour_source": 3},
                    {"role": "follow", "colour_source": "manual"}, {"manual_colours": ["#ff0000"]},
                    {"manual_colours": ["#zzzzzz", "#00ff00"]}, {"colour_source": "lead", "cap": 7},
                    {"manual_colours": "#ff0000"}, {"source": "lead"}):
            r = await client.post("/api/effects/palettes", json=bad)
            assert r.status_code == 422, bad
        assert source_engine.palette_settings.file_dict() == before
