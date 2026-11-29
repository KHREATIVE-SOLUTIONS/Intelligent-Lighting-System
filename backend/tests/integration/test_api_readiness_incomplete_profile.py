"""
The DMX modes check's second fix: import a fuller profile.

A matched fixture with no mode, a mode id that points at no mode, a profile
with no modes, or a footprint no mode of its profile has, may be on an
incomplete profile. The check lists those by type (`incomplete_types`) beside
Set modes, for the OFL or GDTF import with Replace on. See docs/READINESS.md.
"""

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models.rig import RigFixture
from tests.integration.test_api_readiness import get, make_rig, profile


def _types(check):
    return [(t["type"], t["fixture_ids"], t["fixture_count"]) for t in check["incomplete_types"]]


class TestIncompleteProfile:

    @pytest.mark.asyncio
    async def test_a_fixture_with_its_profiles_mode_gives_no_import(self, client: AsyncClient, db_session):
        rig, _ = await make_rig(db_session, [{}, {"dmx_address": 20}])

        _, checks = await get(client, rig.id)

        check = checks["modes"]
        assert check["status"] == "ok"
        assert check["import_fix"] is None
        assert check["incomplete_types"] == []
        assert check["import_message"] is None

    @pytest.mark.asyncio
    async def test_a_profile_with_no_modes_offers_the_import(self, client: AsyncClient, db_session):
        no_mode = await profile(db_session, channels=0, model="Modeless")
        rig, rows = await make_rig(db_session, [{}, {"profile": no_mode, "name": "Old Par", "dmx_address": 20}])

        _, checks = await get(client, rig.id)

        check = checks["modes"]
        assert check["fix"] == "set-modes", "Set modes stays the check's fix"
        assert check["import_fix"] == "import-profile"
        assert _types(check) == [("Readiness Test Modeless", [rows[1].id], 1)]
        assert "1 fixture (Old Par) may be on an incomplete profile" in check["import_message"]
        assert "Replace existing ticked" in check["import_message"]

    @pytest.mark.asyncio
    async def test_no_mode_set_offers_the_import_even_when_the_profile_has_modes(self, client: AsyncClient, db_session):
        spot, _ = await profile(db_session, channels=10, model="Spot N")
        rig, rows = await make_rig(db_session, [{"profile": (spot, None), "name": "Unset"}])

        _, checks = await get(client, rig.id)

        check = checks["modes"]
        assert check["status"] == "warn"
        assert _types(check) == [("Readiness Test Spot N", [rows[0].id], 1)]

    @pytest.mark.asyncio
    async def test_a_missing_mode_offers_the_import(self, client: AsyncClient, db_session):
        rig, rows = await make_rig(db_session, [{"name": "Lost mode"}, {"dmx_address": 20}])
        rf = (await db_session.execute(select(RigFixture).where(RigFixture.id == rows[0].id))).scalar_one()
        rig_id, lost_id = rig.id, rf.id
        rf.mode_id = 987654
        await db_session.flush()
        db_session.expire_all()

        _, checks = await get(client, rig_id)

        check = checks["modes"]
        assert check["import_fix"] == "import-profile"
        assert _types(check) == [("Readiness Test Test spot", [lost_id], 1)]

    @pytest.mark.asyncio
    async def test_a_footprint_no_mode_of_the_profile_has_offers_the_import(self, client: AsyncClient, db_session):
        spot, _ = await profile(db_session, channels=10, model="Spot A")
        _, wide = await profile(db_session, channels=24, model="Wash B")
        _, same = await profile(db_session, channels=10, model="Wash C")
        rig, rows = await make_rig(db_session, [
            {"profile": (spot, wide), "name": "Wide spot"},
            {"profile": (spot, same), "name": "Mixed but fits", "dmx_address": 100},
        ])

        _, checks = await get(client, rig.id)

        check = checks["modes"]
        assert check["status"] == "fail"
        assert set(check["fixture_ids"]) == {rows[0].id, rows[1].id}
        # 24 channels is no mode of Spot A: maybe incomplete. 10 is: Set modes alone fixes it.
        assert _types(check) == [("Readiness Test Spot A", [rows[0].id], 1)]

    @pytest.mark.asyncio
    async def test_types_group_ignoring_case(self, client: AsyncClient, db_session):
        a = await profile(db_session, channels=0, model="Strip X")
        b = await profile(db_session, channels=0, model="STRIP x")
        rig, rows = await make_rig(db_session, [
            {"profile": a, "name": "Strip 1"},
            {"profile": b, "name": "Strip 2", "dmx_address": 50},
        ])

        _, checks = await get(client, rig.id)

        assert _types(checks["modes"]) == [("Readiness Test Strip X", [rows[0].id, rows[1].id], 2)]
        assert checks["modes"]["import_message"].startswith("2 fixtures (Strip 1 and Strip 2)")
