"""
Venue file over HTTP
====================

GET /api/rigs/{id}/export/venue-file and POST /api/rigs/import/venue-file
(docs/VENUE_FILE.md). What matters to the operator: a venue saved on one PC
loads on another as the same rig, loading never changes a rig that is already
there, and a file that cannot be loaded says why instead of half loading.
"""

import io
import json
import struct
import uuid
import zipfile
import zlib

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, func, select

from app.models.fixture import ChannelType, Fixture, FixtureChannel, FixtureMode, FixtureType
from app.models.rig import Rig, RigFixture
from app.models.stage_plot import RigStagePlot
from app.services.rig import venue_file

EXPORT = "/api/rigs/{}/export/venue-file"
IMPORT = "/api/rigs/import/venue-file"


def png(width: int, height: int) -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    rows = b"".join(b"\x00" + b"\x80\x80\x80" * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


async def library_profile(db, manufacturer: str, model: str = "Spot 7", gdtf_id=None) -> Fixture:
    profile = Fixture(manufacturer=manufacturer, model=model, fixture_type=FixtureType.MOVING_HEAD, gdtf_id=gdtf_id)
    db.add(profile)
    await db.flush()
    for name, count in (("Basic", 8), ("Extended", 16)):
        db.add(FixtureMode(fixture_id=profile.id, name=name, channel_count=count))
    await db.flush()
    return profile


async def modes_of(db, profile: Fixture):
    rows = (await db.execute(select(FixtureMode).where(FixtureMode.fixture_id == profile.id))).scalars().all()
    return {m.name: m for m in rows}


async def full_rig(db, name: str = None):
    """A rig holding every kind of data the venue file carries."""
    name = name or f"Venue file rig {uuid.uuid4().hex[:8]}"
    spot = await library_profile(db, f"Maker {uuid.uuid4().hex[:6]}")
    wash = await library_profile(db, f"Other {uuid.uuid4().hex[:6]}", model="Wash 3", gdtf_id=f"gdtf-{uuid.uuid4()}")
    spot_modes, wash_modes = await modes_of(db, spot), await modes_of(db, wash)

    rig = Rig(
        name=name,
        description="Main room, Friday",
        venue="The Basement",
        stage_width=14.5, stage_depth=9.25, stage_height=7.0,
        universes=[{"universe": 0, "protocol": "artnet", "ip_address": "10.0.0.20", "port": 6454}],
        source_format="manual", source_file=None,
        room_shell={"room": {"width": 20.0, "depth": 15.0, "height": 8.0},
                    "risers": [{"x": 0, "z": -5, "width": 4, "depth": 2, "height": 0.6}]},
        focus_targets=[{"id": 1, "name": "Mic stand", "x": 1.5, "y": 1.6, "z": -2.0}],
        created_by="operator",
        is_active=False,
        # Not carried: these hold ids from this database.
        room_scan_undo={"moves": [{"rig_fixture_id": 1}]},
        readiness_undo={"fix": "readdress", "entries": []},
    )
    db.add(rig)
    await db.flush()

    fixtures = [
        RigFixture(rig_id=rig.id, fixture_id=spot.id, mode_id=spot_modes["Extended"].id, name="Spot 1",
                   fixture_number=1, universe=0, dmx_address=1, position_x=-3.0, position_y=6.5, position_z=-1.0,
                   rotation_x=180.0, rotation_y=12.5, rotation_z=0.0, group_name="Spots", zone="dj",
                   tags=["position_source:tap", "position_confirmed"], is_inverted=True, is_address_locked=True,
                   serial_number="SN-1", qr_code_data="qr-1"),
        RigFixture(rig_id=rig.id, fixture_id=spot.id, mode_id=spot_modes["Extended"].id, name="Spot 2",
                   fixture_number=2, universe=0, dmx_address=17, position_x=3.0, position_y=6.5, position_z=-1.0,
                   group_name="Spots", tags=["position_unconfirmed"], is_inverted=False),
        RigFixture(rig_id=rig.id, fixture_id=wash.id, mode_id=wash_modes["Basic"].id, name="Wash 1",
                   fixture_number=3, universe=1, dmx_address=101, position_x=0.0, position_y=5.0, position_z=2.0,
                   group_name="Washes", is_active=False, tags=[]),
        RigFixture(rig_id=rig.id, fixture_id=wash.id, mode_id=None, name="Wash no mode",
                   fixture_number=None, universe=1, dmx_address=200, tags=[]),
    ]
    db.add_all(fixtures)
    image = png(40, 30)
    db.add(RigStagePlot(
        rig_id=rig.id, filename="plot.png", content_type="image/png", byte_size=len(image),
        width_px=40, height_px=30, data=image,
        calibration={"point_a": [1, 2], "point_b": [30, 2], "distance_m": 10.0, "origin": [20, 15],
                     "rotation_deg": 0.0, "opacity": 0.5, "transform": {"scale": 0.34}},
    ))
    await db.flush()
    return rig


async def rig_state(db, rig_id: int):
    """Everything about a rig except ids and timestamps."""
    rig = (await db.execute(select(Rig).where(Rig.id == rig_id))).scalar_one()
    rows = (await db.execute(select(RigFixture).where(RigFixture.rig_id == rig_id))).scalars().all()
    plot = (await db.execute(select(RigStagePlot).where(RigStagePlot.rig_id == rig_id))).scalar_one_or_none()
    fixture_cols = venue_file.fixture_columns() + ["fixture_id", "mode_id"]
    return {
        "rig": {c: getattr(rig, c) for c in venue_file.rig_columns() if c != "name"},
        "fixtures": sorted(
            ({c: getattr(rf, c) for c in fixture_cols} for rf in rows), key=lambda f: f["name"]
        ),
        "plot": None if plot is None else {
            c: getattr(plot, c) for c in
            ("filename", "content_type", "byte_size", "width_px", "height_px", "data", "calibration")
        },
    }


async def stored_rig(db, rig_id: int):
    """Every stored column of a rig, its fixtures and its stage plot, keyed by row id.

    Ids, timestamps and `is_active` included: a load that touched an existing
    rig in any way, even only its updated_at, shows here.
    """
    def row(obj):
        return {c.key: getattr(obj, c.key) for c in obj.__table__.columns}
    rig = (await db.execute(select(Rig).where(Rig.id == rig_id))).scalar_one()
    fixtures = (await db.execute(select(RigFixture).where(RigFixture.rig_id == rig_id))).scalars().all()
    # One plot per rig: its table is keyed by rig_id.
    plot = (await db.execute(select(RigStagePlot).where(RigStagePlot.rig_id == rig_id))).scalar_one_or_none()
    return {
        "rig": row(rig),
        "fixtures": {rf.id: row(rf) for rf in fixtures},
        "plot": None if plot is None else row(plot),
    }


def rezip(content: bytes, edit=None, extra=None) -> bytes:
    """The file with venue.json changed by `edit`, and extra members added."""
    with zipfile.ZipFile(io.BytesIO(content)) as zf:
        members = {name: zf.read(name) for name in zf.namelist()}
    if edit:
        document = json.loads(members[venue_file.VENUE_JSON])
        edit(document)
        members[venue_file.VENUE_JSON] = json.dumps(document).encode()
    members.update(extra or {})
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return out.getvalue()


async def export(client: AsyncClient, rig_id: int) -> bytes:
    response = await client.get(EXPORT.format(rig_id))
    assert response.status_code == 200, response.text
    return response.content


async def load(client: AsyncClient, content: bytes, name: str = "venue.ilsvenue"):
    return await client.post(IMPORT, files={"file": (name, content, "application/zip")})


async def rig_count(db) -> int:
    return (await db.execute(select(func.count(Rig.id)))).scalar_one()


class TestVenueFileExport:

    @pytest.mark.asyncio
    async def test_the_file_is_a_versioned_zip(self, client: AsyncClient, db_session):
        rig = await full_rig(db_session, name="Club Night / Main")

        response = await client.get(EXPORT.format(rig.id))

        assert response.status_code == 200
        assert response.headers["content-type"] == "application/zip"
        assert response.headers["content-disposition"] == 'attachment; filename="Club_Night_Main.ilsvenue"'
        with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
            assert sorted(zf.namelist()) == ["stage_plot.png", "venue.json"]
            document = json.loads(zf.read("venue.json"))
            assert zf.read("stage_plot.png") == png(40, 30)
        assert document["format"] == "ils-venue"
        assert document["format_version"] == 1
        assert document["app_version"]
        assert document["exported_at"]
        assert len(document["fixtures"]) == 4
        assert {g["name"]: g["fixture_count"] for g in document["groups"]} == {"Spots": 2, "Washes": 1}
        # The undo histories hold ids of this database and stay behind.
        for key in ("room_scan_undo", "room_shell_undo", "readiness_undo", "is_active", "id"):
            assert key not in document["rig"]
        spot = next(f for f in document["fixtures"] if f["name"] == "Spot 1")
        assert spot["mode"] == {"name": "Extended", "channel_count": 16}
        assert spot["profile"]["model"] == "Spot 7"
        assert "fixture_id" not in spot and "id" not in spot

    @pytest.mark.asyncio
    async def test_a_missing_rig_is_404(self, client: AsyncClient):
        response = await client.get(EXPORT.format(987654))
        assert response.status_code == 404


class TestVenueFileRoundTrip:

    @pytest.mark.asyncio
    async def test_loading_the_file_gives_an_equal_rig(self, client: AsyncClient, db_session):
        rig = await full_rig(db_session)
        before = await rig_state(db_session, rig.id)

        response = await load(client, await export(client, rig.id))

        assert response.status_code == 200, response.text
        summary = response.json()
        assert summary["rig_id"] != rig.id
        assert summary["fixtures_imported"] == 4
        assert summary["fixtures_skipped"] == 0
        assert summary["skipped"] == [] and summary["warnings"] == []
        assert summary["groups"] == 2
        assert summary["profiles_matched"] == 2
        assert summary["focus_targets"] == 1
        assert summary["room_shell"] is True
        assert summary["stage_plot"] is True and summary["stage_plot_calibrated"] is True
        # The name is taken by the rig it came from.
        assert summary["rig_name"] == f"{rig.name} (imported)"
        assert summary["renamed"] is True

        after = await rig_state(db_session, summary["rig_id"])
        assert after == before

        loaded = (await db_session.execute(select(Rig).where(Rig.id == summary["rig_id"]))).scalar_one()
        assert loaded.room_scan_undo is None and loaded.readiness_undo is None and loaded.room_shell_undo is None

    @pytest.mark.asyncio
    async def test_a_rig_without_a_plot_or_room_round_trips_too(self, client: AsyncClient, db_session):
        profile = await library_profile(db_session, f"Plain {uuid.uuid4().hex[:6]}")
        rig = Rig(name=f"Bare {uuid.uuid4().hex[:6]}", universes=[])
        db_session.add(rig)
        await db_session.flush()
        db_session.add(RigFixture(rig_id=rig.id, fixture_id=profile.id, dmx_address=1, name="Only"))
        await db_session.flush()
        before = await rig_state(db_session, rig.id)

        content = await export(client, rig.id)
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            assert zf.namelist() == ["venue.json"]
        response = await load(client, content)

        assert response.status_code == 200, response.text
        assert response.json()["stage_plot"] is False
        assert await rig_state(db_session, response.json()["rig_id"]) == before

    @pytest.mark.asyncio
    async def test_every_column_is_carried_or_excluded_on_purpose(self):
        # A column added later travels without anyone editing the venue file;
        # this fails only if the exclusion lists name columns that are gone.
        assert venue_file.RIG_EXCLUDED <= {c.name for c in Rig.__table__.columns}
        assert venue_file.FIXTURE_EXCLUDED <= {c.name for c in RigFixture.__table__.columns}


class TestVenueFileImportIsSafe:

    @pytest.mark.asyncio
    async def test_loading_never_touches_existing_rigs(self, client: AsyncClient, db_session):
        # Other tests leave rigs in the shared database (fixtures with no name,
        # any data at all), so the snapshot holds only what is stored, keyed by
        # row id, and never sorts or reads those rigs any other way.
        rig = await full_rig(db_session)
        other = await full_rig(db_session)
        content = await export(client, rig.id)
        rig_ids = set((await db_session.execute(select(Rig.id))).scalars().all())
        before = {rid: await stored_rig(db_session, rid) for rid in rig_ids}

        response = await load(client, content)

        assert response.status_code == 200, response.text
        db_session.expire_all()
        after_ids = set((await db_session.execute(select(Rig.id))).scalars().all())
        assert after_ids - rig_ids == {response.json()["rig_id"]}
        assert rig_ids <= after_ids
        for rid in rig_ids:
            assert await stored_rig(db_session, rid) == before[rid], rid
        # The rigs this test made, in the operator's terms too.
        assert {rig.id, other.id} <= rig_ids
        assert before[rig.id]["rig"]["is_active"] is False and before[other.id]["rig"]["is_active"] is False

    @pytest.mark.asyncio
    async def test_a_name_clash_appends_imported_then_a_number(self, client: AsyncClient, db_session):
        rig = await full_rig(db_session, name=f"Clash {uuid.uuid4().hex[:6]}")
        content = await export(client, rig.id)

        names = []
        for _ in range(3):
            response = await load(client, content)
            assert response.status_code == 200, response.text
            names.append(response.json()["rig_name"])

        assert names == [f"{rig.name} (imported)", f"{rig.name} (imported 2)", f"{rig.name} (imported 3)"]

    @pytest.mark.asyncio
    async def test_a_free_name_is_kept(self, client: AsyncClient, db_session):
        rig = await full_rig(db_session)
        fresh = f"Fresh {uuid.uuid4().hex}"
        content = rezip(await export(client, rig.id), edit=lambda d: d["rig"].update(name=fresh))

        response = await load(client, content)

        assert response.status_code == 200, response.text
        assert response.json()["rig_name"] == fresh
        assert response.json()["renamed"] is False


class TestVenueFileProfiles:

    @pytest.mark.asyncio
    async def test_an_unknown_profile_with_no_definition_in_the_file_is_skipped(self, client: AsyncClient, db_session):
        # The edit replaces the whole reference, so it points at no profile the file carries.
        rig = await full_rig(db_session)
        library = await rig_count(db_session), (await db_session.execute(select(func.count(Fixture.id)))).scalar_one()

        def unknown_spot(document):
            for f in document["fixtures"]:
                if f["name"].startswith("Spot"):
                    f["profile"] = {"manufacturer": "Nobody", "model": "Imaginary 9000", "gdtf_id": None,
                                    "source": None, "source_id": None, "fixture_type": "moving_head"}

        response = await load(client, rezip(await export(client, rig.id), edit=unknown_spot))

        assert response.status_code == 200, response.text
        summary = response.json()
        assert summary["fixtures_imported"] == 2
        assert summary["fixtures_skipped"] == 2
        assert {s["name"] for s in summary["skipped"]} == {"Spot 1", "Spot 2"}
        assert all("Nobody Imaginary 9000" in s["reason"] for s in summary["skipped"])
        # Nothing is added to the fixture library.
        assert (await db_session.execute(select(func.count(Fixture.id)))).scalar_one() == library[1]

    @pytest.mark.asyncio
    async def test_profiles_match_by_gdtf_id_and_ignore_case(self, client: AsyncClient, db_session):
        rig = await full_rig(db_session)
        before = await rig_state(db_session, rig.id)

        def renamed(document):
            for f in document["fixtures"]:
                if f["profile"]["gdtf_id"]:
                    f["profile"]["manufacturer"] = "renamed in another library"
                else:
                    f["profile"]["manufacturer"] = f["profile"]["manufacturer"].upper()
                    f["profile"]["model"] = f["profile"]["model"].lower()

        response = await load(client, rezip(await export(client, rig.id), edit=renamed))

        assert response.status_code == 200, response.text
        assert response.json()["fixtures_imported"] == 4
        assert (await rig_state(db_session, response.json()["rig_id"]))["fixtures"] == before["fixtures"]

    @pytest.mark.asyncio
    async def test_an_unknown_mode_loads_with_no_mode_and_a_warning(self, client: AsyncClient, db_session):
        rig = await full_rig(db_session)

        def other_mode(document):
            for f in document["fixtures"]:
                if f["name"] == "Spot 1":
                    f["mode"] = {"name": "Extended", "channel_count": 24}

        response = await load(client, rezip(await export(client, rig.id), edit=other_mode))

        assert response.status_code == 200, response.text
        summary = response.json()
        assert summary["fixtures_imported"] == 4
        assert [w["name"] for w in summary["warnings"]] == ["Spot 1"]
        spot = (await db_session.execute(
            select(RigFixture).where(RigFixture.rig_id == summary["rig_id"], RigFixture.name == "Spot 1")
        )).scalar_one()
        assert spot.mode_id is None

    @pytest.mark.asyncio
    async def test_a_bad_fixture_entry_is_skipped_not_fatal(self, client: AsyncClient, db_session):
        rig = await full_rig(db_session)

        def broken(document):
            document["fixtures"][0]["dmx_address"] = "one"
            document["fixtures"][1]["dmx_address"] = 900

        response = await load(client, rezip(await export(client, rig.id), edit=broken))

        assert response.status_code == 200, response.text
        summary = response.json()
        assert summary["fixtures_imported"] == 2
        reasons = [s["reason"] for s in summary["skipped"]]
        assert "dmx_address is not a whole number" in reasons
        assert "its DMX universe or address is out of range" in reasons


async def channeled_profile(db, manufacturer: str, model: str, fixture_type=FixtureType.MOVING_HEAD,
                            gdtf_id=None, source=None, source_id=None) -> Fixture:
    """A profile as a GDTF import or a hand edit leaves it: values in every
    kind of column, two modes, channels with ranges and a fine pair."""
    profile = Fixture(
        manufacturer=manufacturer, model=model, fixture_type=fixture_type, gdtf_id=gdtf_id,
        gdtf_file="spot.gdtf" if gdtf_id else None, weight=21.5, power=440.0, beam_angle=14.0,
        pan_range=540.0, tilt_range=265.0, has_rgb=False, has_cmy=True, has_color_wheel=True,
        color_temp_range=[2700, 6500], source=source, source_id=source_id,
        categories=["spot", "led"], popularity_score=3, is_bundled=False,
    )
    db.add(profile)
    await db.flush()
    layouts = {
        "Basic": [(1, ChannelType.DIMMER, "Dimmer", None), (2, ChannelType.PAN, "Pan", None),
                  (3, ChannelType.TILT, "Tilt", None)],
        "Extended": [(1, ChannelType.PAN, "Pan", None), (2, ChannelType.PAN_FINE, "Pan fine", 1),
                     (3, ChannelType.TILT, "Tilt", None), (4, ChannelType.GOBO, "Gobo", None),
                     (5, ChannelType.DIMMER, "Dimmer", None)],
    }
    for name, channels in layouts.items():
        mode = FixtureMode(fixture_id=profile.id, name=name, channel_count=len(channels) + 1,
                           description=f"{name} mode")
        db.add(mode)
        await db.flush()
        for number, kind, label, coarse in channels:
            db.add(FixtureChannel(
                mode_id=mode.id, channel_number=number, channel_type=kind, name=label,
                default_value=128 if kind in (ChannelType.PAN, ChannelType.TILT) else 0,
                min_value=0, max_value=255, is_fine=coarse is not None, coarse_channel=coarse,
                value_ranges=[{"name": "Open", "min_value": 0, "max_value": 9},
                              {"name": "Stars", "min_value": 10, "max_value": 19}] if kind == ChannelType.GOBO else None,
            ))
    await db.flush()
    return profile


async def profile_state(db, profile_id: int):
    """A library profile, its modes and channels, without ids or timestamps."""
    profile = (await db.execute(select(Fixture).where(Fixture.id == profile_id))).scalar_one()
    modes = (await db.execute(select(FixtureMode).where(FixtureMode.fixture_id == profile_id))).scalars().all()
    out = {"profile": {c: getattr(profile, c) for c in venue_file.profile_columns()}, "modes": {}}
    for mode in modes:
        channels = (await db.execute(
            select(FixtureChannel).where(FixtureChannel.mode_id == mode.id).order_by(FixtureChannel.channel_number)
        )).scalars().all()
        out["modes"][mode.name] = {
            **{c: getattr(mode, c) for c in venue_file.mode_columns()},
            "channels": [{c: getattr(ch, c) for c in venue_file.channel_columns()} for ch in channels],
        }
    return out


def without_origin(state):
    """A profile state less the three columns a profile added from a file sets itself."""
    profile = {k: v for k, v in state["profile"].items() if k not in ("source", "source_id", "is_bundled")}
    return {"profile": profile, "modes": state["modes"]}


async def venue_rig(db):
    """Three fixtures on two profiles: one with a GDTF id, one added by hand with none."""
    tag = uuid.uuid4().hex[:6]
    spot = await channeled_profile(db, f"Acme {tag}", "Spot 300", gdtf_id=f"gdtf-{uuid.uuid4()}",
                                   source="gdtf", source_id=f"acme-{tag}")
    wash = await channeled_profile(db, f"Foo {tag}", "Wash 19", fixture_type=FixtureType.WASH, source="manual")
    spot_modes, wash_modes = await modes_of(db, spot), await modes_of(db, wash)
    rig = Rig(name=f"Profiles rig {tag}", universes=[])
    db.add(rig)
    await db.flush()
    db.add_all([
        RigFixture(rig_id=rig.id, fixture_id=spot.id, mode_id=spot_modes["Extended"].id, name="Spot 1", dmx_address=1),
        RigFixture(rig_id=rig.id, fixture_id=spot.id, mode_id=spot_modes["Extended"].id, name="Spot 2", dmx_address=7),
        RigFixture(rig_id=rig.id, fixture_id=wash.id, mode_id=wash_modes["Basic"].id, name="Wash 1", dmx_address=13),
    ])
    await db.flush()
    return rig, spot, wash


async def forget(db, rig: Rig, *profiles: Fixture) -> None:
    """Take the rig and its profiles out of this database: the PC the file is loaded on never had them."""
    ids = [p.id for p in profiles]
    mode_ids = select(FixtureMode.id).where(FixtureMode.fixture_id.in_(ids))
    await db.execute(delete(RigFixture).where(RigFixture.rig_id == rig.id))
    await db.execute(delete(Rig).where(Rig.id == rig.id))
    await db.execute(delete(FixtureChannel).where(FixtureChannel.mode_id.in_(mode_ids)))
    await db.execute(delete(FixtureMode).where(FixtureMode.fixture_id.in_(ids)))
    await db.execute(delete(Fixture).where(Fixture.id.in_(ids)))
    await db.flush()
    db.expunge_all()


async def loaded_fixtures(db, rig_id: int):
    rows = (await db.execute(select(RigFixture).where(RigFixture.rig_id == rig_id))).scalars().all()
    return {rf.name: rf for rf in rows}


async def profiles_named(db, manufacturer: str):
    return (await db.execute(select(Fixture).where(Fixture.manufacturer == manufacturer))).scalars().all()


def spot_profile_doc(document):
    """The spot's definition in a file's document."""
    key = next(f["profile"]["key"] for f in document["fixtures"] if f["name"] == "Spot 1")
    return next(p for p in document["profiles"] if p["key"] == key)


class TestVenueFileCarriesProfiles:

    @pytest.mark.asyncio
    async def test_each_profile_used_is_in_the_file_once_in_full(self, client: AsyncClient, db_session):
        rig, spot, wash = await venue_rig(db_session)

        with zipfile.ZipFile(io.BytesIO(await export(client, rig.id))) as zf:
            document = json.loads(zf.read("venue.json"))

        assert document["format_version"] == 1
        assert len(document["profiles"]) == 2
        keys = {f["name"]: f["profile"]["key"] for f in document["fixtures"]}
        assert keys["Spot 1"] == keys["Spot 2"] != keys["Wash 1"]
        assert {p["key"] for p in document["profiles"]} == set(keys.values())
        definition = spot_profile_doc(document)
        assert definition["manufacturer"] == spot.manufacturer
        assert definition["fixture_type"] == "moving_head"
        assert definition["color_temp_range"] == [2700, 6500]
        assert "id" not in definition and "created_at" not in definition
        extended = next(m for m in definition["modes"] if m["name"] == "Extended")
        assert extended["channel_count"] == 6
        assert [c["channel_type"] for c in extended["channels"]] == ["pan", "pan_fine", "tilt", "gobo", "dimmer"]
        assert extended["channels"][1]["coarse_channel"] == 1
        assert extended["channels"][3]["value_ranges"][1]["name"] == "Stars"
        assert "id" not in extended and "fixture_id" not in extended
        assert all("id" not in c and "mode_id" not in c for c in extended["channels"])

    @pytest.mark.asyncio
    async def test_a_library_without_the_profiles_loads_every_fixture(self, client: AsyncClient, db_session):
        rig, spot, wash = await venue_rig(db_session)
        content = await export(client, rig.id)
        wanted = {spot.manufacturer: await profile_state(db_session, spot.id),
                  wash.manufacturer: await profile_state(db_session, wash.id)}
        await forget(db_session, rig, spot, wash)

        response = await load(client, content)

        assert response.status_code == 200, response.text
        summary = response.json()
        assert summary["fixtures_imported"] == 3 and summary["skipped"] == [] and summary["warnings"] == []
        assert summary["profiles_added"] == 2
        assert summary["profiles_added_names"] == [f"{spot.manufacturer} Spot 300", f"{wash.manufacturer} Wash 19"]
        assert summary["profiles_matched"] == 0

        fixtures = await loaded_fixtures(db_session, summary["rig_id"])
        assert fixtures["Spot 1"].fixture_id == fixtures["Spot 2"].fixture_id  # one profile, shared
        for name, mode_name in (("Spot 1", "Extended"), ("Spot 2", "Extended"), ("Wash 1", "Basic")):
            rf = fixtures[name]
            state = await profile_state(db_session, rf.fixture_id)
            assert without_origin(state) == without_origin(wanted[state["profile"]["manufacturer"]]), name
            assert state["profile"]["source"] == "venue_file"
            assert state["profile"]["is_bundled"] is False
            mode = (await db_session.execute(select(FixtureMode).where(FixtureMode.id == rf.mode_id))).scalar_one()
            assert mode.fixture_id == rf.fixture_id and mode.name == mode_name
        added = await profile_state(db_session, fixtures["Spot 1"].fixture_id)
        assert added["profile"]["source_id"] == f"gdtf:acme-{spot.manufacturer.split()[1]}"
        assert added["modes"]["Extended"]["channels"][3]["value_ranges"][0]["name"] == "Open"

    @pytest.mark.asyncio
    async def test_a_library_profile_is_matched_never_duplicated_or_changed(self, client: AsyncClient, db_session):
        rig, spot, wash = await venue_rig(db_session)
        content = await export(client, rig.id)
        before = {p.id: await profile_state(db_session, p.id) for p in (spot, wash)}
        stamps = {p.id: p.updated_at for p in (spot, wash)}
        count = (await db_session.execute(select(func.count(Fixture.id)))).scalar_one()

        response = await load(client, content)

        assert response.status_code == 200, response.text
        summary = response.json()
        assert summary["fixtures_imported"] == 3
        assert summary["profiles_matched"] == 2
        assert summary["profiles_added"] == 0 and summary["profiles_added_names"] == []
        ids = list(stamps)
        db_session.expire_all()
        assert (await db_session.execute(select(func.count(Fixture.id)))).scalar_one() == count
        for profile_id in ids:
            assert await profile_state(db_session, profile_id) == before[profile_id]
        rows = (await db_session.execute(select(Fixture).where(Fixture.id.in_(ids)))).scalars().all()
        assert {p.id: p.updated_at for p in rows} == stamps
        fixtures = await loaded_fixtures(db_session, summary["rig_id"])
        assert {rf.fixture_id for rf in fixtures.values()} == set(ids)

    @pytest.mark.asyncio
    async def test_the_files_definition_finds_the_library_profile_too(self, client: AsyncClient, db_session):
        # The fixture's reference names nothing here, but the profile it points at does.
        rig, spot, wash = await venue_rig(db_session)

        def renamed_ref(document):
            for f in document["fixtures"]:
                f["profile"].update(manufacturer="Renamed", model="Elsewhere", gdtf_id=None, source=None, source_id=None)

        response = await load(client, rezip(await export(client, rig.id), edit=renamed_ref))

        assert response.status_code == 200, response.text
        summary = response.json()
        assert summary["fixtures_imported"] == 3
        assert summary["profiles_added"] == 0 and summary["profiles_matched"] == 2

    @pytest.mark.asyncio
    async def test_a_second_load_uses_the_profiles_the_first_added(self, client: AsyncClient, db_session):
        rig, spot, wash = await venue_rig(db_session)
        content = await export(client, rig.id)
        await forget(db_session, rig, spot, wash)

        first = await load(client, content)
        second = await load(client, content)

        assert first.status_code == 200 and second.status_code == 200, second.text
        assert first.json()["profiles_added"] == 2
        assert second.json()["profiles_added"] == 0
        assert second.json()["profiles_matched"] == 2
        assert second.json()["fixtures_imported"] == 3
        # The spot matches by GDTF id, the hand-made wash (no GDTF id) by manufacturer and model.
        assert len(await profiles_named(db_session, spot.manufacturer)) == 1
        assert len(await profiles_named(db_session, wash.manufacturer)) == 1
        a = await loaded_fixtures(db_session, first.json()["rig_id"])
        b = await loaded_fixtures(db_session, second.json()["rig_id"])
        assert {n: (rf.fixture_id, rf.mode_id) for n, rf in a.items()} == {n: (rf.fixture_id, rf.mode_id) for n, rf in b.items()}

    @pytest.mark.asyncio
    @pytest.mark.parametrize("case, expected", [
        ("not_an_object", "no fixture profile"),
        ("no_model", "it has no model"),
        ("bad_fixture_type", "fixture_type 'disco_ball' is not a value"),
        ("bad_weight", "weight is not a number"),
        ("modes_not_a_list", "modes is not a list"),
        ("zero_channels", "channel_count 0 is outside 1 to 512"),
        ("huge_mode", "channel_count 513 is outside 1 to 512"),
        ("channel_past_the_mode", "channel_number 40 is outside 1 to 6"),
        ("channel_twice", "channel 1 is listed twice"),
        ("not_a_dmx_value", "max_value 300 is outside 0 to 255"),
        ("bad_channel_type", "channel_type 'laser' is not a value"),
        ("too_many_modes", "more than 64 modes"),
        ("huge_ranges", "value_ranges is too large"),
        ("shared_key", "two fixture profiles under one key"),
        ("huge_number", "popularity_score is too large a number"),
        ("lone_surrogate", "model holds text that cannot be stored"),
    ])
    async def test_a_bad_profile_in_the_file_leaves_only_its_fixtures_out(
        self, client: AsyncClient, db_session, case, expected
    ):
        rig, spot, wash = await venue_rig(db_session)
        content = await export(client, rig.id)
        await forget(db_session, rig, spot, wash)

        def corrupt(document):
            doc = spot_profile_doc(document)
            extended = next(m for m in doc["modes"] if m["name"] == "Extended")
            if case == "not_an_object":
                # It has no key either, so nothing points at it: the fixtures
                # are left out as when the file carries no profile.
                document["profiles"][document["profiles"].index(doc)] = ["not", "a", "profile"]
            elif case == "no_model":
                doc["model"] = "  "
            elif case == "bad_fixture_type":
                doc["fixture_type"] = "disco_ball"
            elif case == "bad_weight":
                doc["weight"] = "heavy"
            elif case == "modes_not_a_list":
                doc["modes"] = {"Extended": 6}
            elif case == "zero_channels":
                extended["channel_count"] = 0
            elif case == "huge_mode":
                extended["channel_count"] = 513
            elif case == "channel_past_the_mode":
                extended["channels"][4]["channel_number"] = 40
            elif case == "channel_twice":
                extended["channels"][1]["channel_number"] = 1
            elif case == "not_a_dmx_value":
                extended["channels"][0]["max_value"] = 300
            elif case == "bad_channel_type":
                extended["channels"][0]["channel_type"] = "laser"
            elif case == "too_many_modes":
                doc["modes"] = [dict(extended, name=f"Mode {i}") for i in range(65)]
            elif case == "huge_ranges":
                extended["channels"][3]["value_ranges"] = [{"name": "x" * 100}] * 1000
            elif case == "shared_key":
                document["profiles"].append(dict(doc))
            elif case == "huge_number":
                doc["popularity_score"] = 2 ** 70
            elif case == "lone_surrogate":
                doc["model"] = "Spot \ud800"

        response = await load(client, rezip(content, edit=corrupt))

        assert response.status_code == 200, response.text
        summary = response.json()
        assert summary["fixtures_imported"] == 1
        assert {s["name"] for s in summary["skipped"]} == {"Spot 1", "Spot 2"}
        assert all(expected in s["reason"] for s in summary["skipped"]), summary["skipped"]
        assert summary["profiles_added_names"] == [f"{wash.manufacturer} Wash 19"]
        # Nothing of the bad profile reached the library, not even part of it.
        assert await profiles_named(db_session, spot.manufacturer) == []

    @pytest.mark.asyncio
    async def test_a_profile_the_database_refuses_is_undone_and_the_rest_loads(
        self, client: AsyncClient, db_session, monkeypatch
    ):
        # The checks normally stop this first; without them the database
        # refuses the number, and the savepoint must undo that profile only.
        rig, spot, wash = await venue_rig(db_session)
        content = await export(client, rig.id)
        await forget(db_session, rig, spot, wash)
        monkeypatch.setattr(venue_file, "_storable", lambda *a, **k: None)

        response = await load(client, rezip(content, edit=lambda d: spot_profile_doc(d).update(popularity_score=2 ** 70)))

        assert response.status_code == 200, response.text
        summary = response.json()
        assert summary["fixtures_imported"] == 1
        assert {s["name"] for s in summary["skipped"]} == {"Spot 1", "Spot 2"}
        assert all("could not be added" in s["reason"] for s in summary["skipped"])
        assert summary["profiles_added_names"] == [f"{wash.manufacturer} Wash 19"]
        assert await profiles_named(db_session, spot.manufacturer) == []

    @pytest.mark.asyncio
    async def test_a_reexported_added_profile_keeps_where_it_first_came_from(self, client: AsyncClient, db_session):
        rig, spot, wash = await venue_rig(db_session)
        content = await export(client, rig.id)
        await forget(db_session, rig, spot, wash)
        first = (await load(client, content)).json()

        again = await export(client, first["rig_id"])
        with zipfile.ZipFile(io.BytesIO(again)) as zf:
            definition = spot_profile_doc(json.loads(zf.read("venue.json")))
        assert definition["source"] == "venue_file"
        assert definition["source_id"] == f"gdtf:acme-{spot.manufacturer.split()[1]}"
        assert venue_file._provenance(definition) == definition["source_id"]

    @pytest.mark.asyncio
    async def test_a_file_from_before_profiles_were_carried_loads_as_it_did(self, client: AsyncClient, db_session):
        rig, spot, wash = await venue_rig(db_session)

        def older(document):
            document.pop("profiles")
            for f in document["fixtures"]:
                f["profile"].pop("key")

        content = rezip(await export(client, rig.id), edit=older)

        # With the profiles in the library: every fixture loads, nothing is added.
        matched = await load(client, content)
        assert matched.status_code == 200, matched.text
        assert matched.json()["fixtures_imported"] == 3
        assert matched.json()["profiles_matched"] == 2 and matched.json()["profiles_added"] == 0

        # Without them: left out with the reason, as before.
        await forget(db_session, rig, spot, wash)
        count = (await db_session.execute(select(func.count(Fixture.id)))).scalar_one()
        missing = await load(client, content)
        assert missing.status_code == 200, missing.text
        summary = missing.json()
        assert summary["fixtures_imported"] == 0 and summary["profiles_added"] == 0
        assert all("no fixture profile" in s["reason"] for s in summary["skipped"])
        assert (await db_session.execute(select(func.count(Fixture.id)))).scalar_one() == count


def _zip(members) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return out.getvalue()


class TestVenueFileRejected:

    @pytest.mark.asyncio
    @pytest.mark.parametrize("case, expected", [
        ("not_a_zip", "not a readable zip"),
        ("traversal", "unsafe path"),
        ("absolute", "unsafe path"),
        ("backslash", "unsafe path"),
        ("newer_version", "newer version"),
        ("wrong_format", "not a venue file this app writes"),
        ("no_venue_json", "no venue.json"),
        ("bad_json", "not valid JSON"),
        ("bad_rig_value", "stage_width is not a number"),
        ("plot_not_an_image", "not a PNG, JPEG or WebP"),
        ("plot_other_member", "may not hold"),
        ("profiles_not_a_list", "profiles is not a list"),
    ])
    async def test_a_bad_file_is_400_and_creates_nothing(self, client: AsyncClient, db_session, case, expected):
        rig = await full_rig(db_session)
        good = await export(client, rig.id)
        content = {
            "not_a_zip": lambda: b"this is not a zip at all",
            "traversal": lambda: rezip(good, extra={"../../evil.txt": b"x"}),
            "absolute": lambda: rezip(good, extra={"/etc/evil": b"x"}),
            "backslash": lambda: rezip(good, extra={"..\\evil.txt": b"x"}),
            "newer_version": lambda: rezip(good, edit=lambda d: d.update(format_version=2)),
            "wrong_format": lambda: rezip(good, edit=lambda d: d.update(format="someone-elses-format")),
            "no_venue_json": lambda: _zip({"readme.txt": b"hello"}),
            "bad_json": lambda: _zip({"venue.json": b"{not json"}),
            "bad_rig_value": lambda: rezip(good, edit=lambda d: d["rig"].update(stage_width="wide")),
            "plot_not_an_image": lambda: rezip(good, extra={"stage_plot.png": b"GIF89a not a png"}),
            "plot_other_member": lambda: rezip(good, edit=lambda d: d["stage_plot"].update(file="../venue.json")),
            "profiles_not_a_list": lambda: rezip(good, edit=lambda d: d.update(profiles={"a": 1})),
        }[case]()
        count = await rig_count(db_session)

        response = await load(client, content)

        assert response.status_code == 400, response.text
        assert expected in response.json()["detail"]
        assert await rig_count(db_session) == count

    @pytest.mark.asyncio
    async def test_an_oversize_file_is_400(self, client: AsyncClient, db_session, monkeypatch):
        rig = await full_rig(db_session)
        good = await export(client, rig.id)
        monkeypatch.setattr(venue_file, "MAX_VENUE_FILE_BYTES", len(good) - 1)
        count = await rig_count(db_session)

        response = await load(client, good)

        assert response.status_code == 400, response.text
        assert "larger than" in response.json()["detail"]
        assert await rig_count(db_session) == count

    @pytest.mark.asyncio
    async def test_venue_json_that_unpacks_too_large_is_400(self, client: AsyncClient, db_session, monkeypatch):
        rig = await full_rig(db_session)
        good = await export(client, rig.id)
        monkeypatch.setattr(venue_file, "MAX_VENUE_JSON_BYTES", 100)

        response = await load(client, good)

        assert response.status_code == 400, response.text
        assert "too large" in response.json()["detail"]
