"""
Pillars and the venue file (slice 45, backlog #55)
==================================================

The venue file (.ilsvenue, backend/app/services/rig/venue_file.py) writes every
column of a rig but its ids, timestamps and undo histories, and a JSON column
as it is: so `room_shell`, pillars and all, goes out and comes back whole.

Two parts:

- **Always run:** what the venue file relies on. `room_shell` is a JSON column;
  a room with pillars is stored and read back unchanged; and a room stored
  before pillars were read (no `pillars` key) loads, draws nothing, and takes a
  pillar added by hand.
- **Run where the venue file is in this checkout:** save a rig with pillars as
  a venue file and load it as a new rig, and load a file written before pillars
  (its room has no `pillars` key). Skipped where the service is not here: on
  the branch slice 45 was built on, the venue file had not been merged yet.
"""

import importlib.util
import io
import json
import zipfile

import pytest
from httpx import AsyncClient
from sqlalchemy import JSON, text

from app.models.rig import Rig
from tests.integration.test_api_room_shell_adjust import column, rig_of, stored

HAS_VENUE_FILE = importlib.util.find_spec("app.services.rig.venue_file") is not None
PILLAR = {"shape": "box", "center_x": -2.0, "center_z": 1.0, "width": 0.6, "depth": 0.4, "heading_deg": 20}


async def with_pillars(client, sample_rig_data, sample_fixture_data):
    rig_id, _ = await stored(client, sample_rig_data, sample_fixture_data)
    for body in (PILLAR, {"center_x": 2.0, "center_z": -1.0, "radius": 0.3, "base_height": 1.0, "height": 2.5}):
        response = await client.post(f"/api/rigs/{rig_id}/room-shell/pillars", json=body)
        assert response.status_code == 201, response.text
    return rig_id, response.json()["room_shell"]


async def without_pillars_key(db_session, rig_id: int) -> dict:
    """The room as a shell stored before slice 45 has it: no `pillars` key at all."""
    shell = await column(db_session, rig_id)
    shell.pop("pillars", None)
    await db_session.execute(
        text("UPDATE rigs SET room_shell = :shell WHERE id = :id"), {"shell": json.dumps(shell), "id": rig_id},
    )
    await db_session.commit()
    return shell


class TestWhatTheVenueFileReliesOn:

    def test_the_room_is_one_json_column(self):
        assert isinstance(Rig.__table__.columns["room_shell"].type, JSON)

    @pytest.mark.asyncio
    async def test_a_room_with_pillars_is_stored_and_read_back_whole(
        self, client: AsyncClient, db_session, sample_rig_data, sample_fixture_data,
    ):
        rig_id, shell = await with_pillars(client, sample_rig_data, sample_fixture_data)
        assert [p["shape"] for p in shell["pillars"]] == ["box", "round"]
        assert (await column(db_session, rig_id))["pillars"] == shell["pillars"]
        assert (await rig_of(client, rig_id))["room_shell"]["pillars"] == shell["pillars"]

    @pytest.mark.asyncio
    async def test_a_room_stored_before_pillars_loads_and_takes_one(
        self, client: AsyncClient, db_session, sample_rig_data, sample_fixture_data,
    ):
        rig_id, _ = await stored(client, sample_rig_data, sample_fixture_data)
        await without_pillars_key(db_session, rig_id)
        rig = await rig_of(client, rig_id)
        assert "pillars" not in rig["room_shell"]
        outline = await client.get(f"/api/rigs/{rig_id}/room-shell/outline")
        assert outline.status_code == 200, outline.text
        added = await client.post(f"/api/rigs/{rig_id}/room-shell/pillars", json={"center_x": 0, "center_z": 0, "radius": 0.2})
        assert added.status_code == 201, added.text
        assert len(added.json()["room_shell"]["pillars"]) == 1


@pytest.mark.skipif(not HAS_VENUE_FILE, reason="the venue file (services/rig/venue_file.py) is not in this checkout")
class TestTheVenueFile:

    async def export(self, client, rig_id: int) -> bytes:
        response = await client.get(f"/api/rigs/{rig_id}/export/venue-file")
        assert response.status_code == 200, response.text
        return response.content

    async def load(self, client, content: bytes) -> dict:
        response = await client.post(
            "/api/rigs/import/venue-file", files={"file": ("club.ilsvenue", content, "application/octet-stream")},
        )
        assert response.status_code == 200, response.text
        return await rig_of(client, response.json()["rig_id"])

    @pytest.mark.asyncio
    async def test_save_and_load_carries_the_pillars(self, client, sample_rig_data, sample_fixture_data):
        rig_id, shell = await with_pillars(client, sample_rig_data, sample_fixture_data)
        loaded = await self.load(client, await self.export(client, rig_id))
        assert loaded["id"] != rig_id
        assert loaded["room_shell"]["pillars"] == shell["pillars"]

    @pytest.mark.asyncio
    async def test_a_file_written_before_pillars_still_loads(
        self, client, db_session, sample_rig_data, sample_fixture_data,
    ):
        rig_id, _ = await stored(client, sample_rig_data, sample_fixture_data)
        content = await self.export(client, rig_id)
        # The same file as an app before slice 45 would write it: its room has no pillars key.
        source = zipfile.ZipFile(io.BytesIO(content))
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as target:
            for name in source.namelist():
                data = source.read(name)
                if name == "venue.json":
                    document = json.loads(data)
                    document["rig"]["room_shell"].pop("pillars", None)
                    data = json.dumps(document).encode()
                target.writestr(name, data)
        loaded = await self.load(client, out.getvalue())
        assert loaded["room_shell"]["source"] == "scan" and "pillars" not in loaded["room_shell"]
