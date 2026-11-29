"""
OFL file import
===============

A venue patch names a fixture the library lacks, and no GDTF exists. The
operator downloads its Open Fixture Library JSON and uploads it. Nothing may
go online: the uploaded file is the definition.

The three files in tests/fixtures/ofl are hand-written to the published OFL
schema: a moving head with 16-bit pan/tilt and a shutter channel carrying a
strobe range, an RGBW par with a fine dimmer and a strobe channel, and an
effect with a capability type, a colour and a mode key this build cannot read.
"""

import json
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models.rig import RigFixture
from app.services.fixture_library.ofl_file_import import OFLFileError, parse_ofl_file
from app.services.fixture_library.ofl_snapshot import get_snapshot

OFL_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "ofl"
SPOT = "ofltest-spot-300.json"
PAR = "ofltest-rgbw-par.json"
ODD = "ofltest-odd-effect.json"
ROUTE = "/api/fixtures/import/ofl"


def _bytes(name: str) -> bytes:
    return (OFL_DIR / name).read_bytes()


def _parse(name: str, manufacturer: str = "Testco"):
    return parse_ofl_file(name, _bytes(name), manufacturer=manufacturer, snapshot=get_snapshot())


def _mode(parsed, name):
    return next(m for m in parsed.fixture_data["modes"] if m["name"] == name)


def _upload(*names: str, contents=None):
    contents = contents or {}
    return [
        ("files", (name, contents.get(name, _bytes(name) if (OFL_DIR / name).exists() else b""), "application/json"))
        for name in names
    ]


@pytest.fixture(autouse=True)
def no_internet(monkeypatch):
    """A file import must never reach for the online library."""
    from app.api.endpoints import fixture_library

    def refuse():
        raise AssertionError("OFL file import tried to use the online library")

    monkeypatch.setattr(fixture_library, "get_ofl_client", refuse)


# -- conversion -------------------------------------------------------------


def test_moving_head_channels_map_to_internal_types():
    parsed = _parse(SPOT)
    data = parsed.fixture_data
    assert data["manufacturer"] == "Testco"
    assert data["model"] == "OFLTest Spot 300"
    assert data["fixture_type"] == "moving_head"
    assert data["source"] == "ofl"
    assert data["pan_range"] == 540
    assert data["tilt_range"] == 270
    assert data["has_color_wheel"] is True

    mode = _mode(parsed, "9-channel")
    assert mode["channel_count"] == 9
    assert [c["channel_type"] for c in mode["channels"]] == [
        "pan", "pan_fine", "tilt", "tilt_fine", "shutter", "dimmer", "color_wheel", "other", "other",
    ]
    assert [c["channel_type"] for c in _mode(parsed, "5-channel")["channels"]] == [
        "pan", "tilt", "shutter", "dimmer", "color_wheel",
    ]


def test_fine_channels_pair_with_their_coarse_slot():
    channels = _mode(_parse(SPOT), "9-channel")["channels"]
    pan, pan_fine, tilt, tilt_fine = channels[:4]
    assert (pan["is_fine"], pan["coarse_channel"]) == (False, None)
    assert (pan_fine["is_fine"], pan_fine["coarse_channel"]) == (True, 1)
    assert (tilt_fine["is_fine"], tilt_fine["coarse_channel"]) == (True, 3)
    # A 50% default on a 16-bit channel splits across both bytes.
    assert (pan["default_value"], pan_fine["default_value"]) == (127, 255)

    par = _mode(_parse(PAR), "8-channel")["channels"]
    assert par[1]["name"] == "Dimmer fine"
    assert (par[1]["is_fine"], par[1]["coarse_channel"]) == (True, 1)


def test_shutter_and_strobe_ranges_come_from_dmx_range():
    shutter = _mode(_parse(SPOT), "9-channel")["channels"][4]
    assert shutter["default_value"] == 255
    assert [(r["name"], r["min_value"], r["max_value"]) for r in shutter["value_ranges"]] == [
        ("Closed", 0, 7), ("Open", 8, 15), ("Strobe", 16, 131), ("Open", 132, 255),
    ]

    strobe = _mode(_parse(PAR), "8-channel")["channels"][6]
    assert strobe["channel_type"] == "strobe"
    assert [(r["name"], r["min_value"], r["max_value"]) for r in strobe["value_ranges"]] == [
        ("Open", 0, 9), ("Strobe", 10, 255),
    ]


def test_rgbw_par_colours():
    parsed = _parse(PAR)
    assert parsed.fixture_data["has_rgb"] is True
    assert [c["channel_type"] for c in _mode(parsed, "4-channel")["channels"]] == [
        "red", "green", "blue", "white",
    ]
    assert parsed.warnings == []


def test_unknown_capabilities_become_generic_channels_with_warnings():
    parsed = _parse(ODD)
    channels = _mode(parsed, "5-channel")["channels"]
    assert [c["channel_type"] for c in channels] == ["dimmer", "other", "other", "other", "other"]
    assert [c["name"] for c in channels] == ["Dimmer", "Teleport", "Mystery Colour", "Reset", "Ghost"]

    text = "\n".join(parsed.warnings)
    assert len(parsed.warnings) == 3, parsed.warnings
    assert "'Teleport' (DMX 0-127): capability type 'Teleporter'" in text
    assert "colour 'Octarine'" in text
    assert "'Ghost' is not defined" in text
    # Maintenance and NoFunction are known, and deliberately left undriven.
    assert "Maintenance" not in text and "NoFunction" not in text


def test_manufacturer_missing_everywhere_is_a_warning():
    parsed = parse_ofl_file(SPOT, _bytes(SPOT), manufacturer=None, snapshot=get_snapshot())
    assert parsed.manufacturer == "Unknown"
    assert parsed.fixture_data["source_id"] is None
    assert any("does not name its manufacturer" in w for w in parsed.warnings)


def test_manufacturer_recovered_from_offline_library_by_file_name():
    snapshot = get_snapshot()
    if not snapshot.available:
        pytest.skip("no offline OFL snapshot in this checkout")
    definition = snapshot.get("chauvet-dj", "intimidator-spot-260")
    parsed = parse_ofl_file(
        "intimidator-spot-260.json", json.dumps(definition).encode(), snapshot=snapshot,
    )
    assert parsed.fixture_data["source_id"] == "chauvet-dj/intimidator-spot-260"
    assert parsed.manufacturer == snapshot.manufacturer_name("chauvet-dj")
    assert not any("manufacturer" in w for w in parsed.warnings)


def test_a_shared_file_name_with_another_fixture_name_is_not_claimed():
    snapshot = get_snapshot()
    if not snapshot.available:
        pytest.skip("no offline OFL snapshot in this checkout")
    # Same key as a catalog fixture, different fixture: a generic file name.
    parsed = parse_ofl_file("intimidator-spot-260.json", _bytes(SPOT), snapshot=snapshot)
    assert parsed.manufacturer == "Unknown"
    assert parsed.fixture_data["source_id"] is None


def test_manufacturer_key_in_the_file_resolves_through_the_snapshot():
    snapshot = get_snapshot()
    if not snapshot.available:
        pytest.skip("no offline OFL snapshot in this checkout")
    data = json.loads(_bytes(SPOT))
    data.update({"manufacturerKey": "chauvet-dj", "fixtureKey": "ofltest-spot-300"})
    parsed = parse_ofl_file("download.json", json.dumps(data).encode(), manufacturer="Ignored", snapshot=snapshot)
    assert parsed.manufacturer == snapshot.manufacturer_name("chauvet-dj")
    assert parsed.fixture_data["source_id"] == "chauvet-dj/ofltest-spot-300"
    assert parsed.warnings == []


@pytest.mark.parametrize("content, reason", [
    (b"{ not json", "invalid JSON"),
    (b"[1, 2]", "a JSON object"),
    (json.dumps({"name": "No Modes", "availableChannels": {}}).encode(), "missing 'modes'"),
    (json.dumps({"name": "Empty", "availableChannels": {}, "modes": []}).encode(), "missing 'modes'"),
    (json.dumps({"name": "Bad", "modes": [{"name": "x"}]}).encode(), "no 'channels' list"),
    (json.dumps({"modes": [{"name": "x", "channels": []}]}).encode(), "missing the fixture 'name'"),
    (json.dumps({"name": "Shapeless", "physical": [300, 200], "modes": [{"name": "x", "channels": ["A"]}]}).encode(),
     "not a valid OFL fixture definition"),
    (json.dumps({"name": "Silent", "modes": [{"name": "x", "channels": []}]}).encode(), "no mode lists any channel"),
])
def test_unusable_files_are_refused(content, reason):
    with pytest.raises(OFLFileError, match=reason):
        parse_ofl_file("bad.json", content)


# -- API --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_import_creates_profiles_with_warnings(client: AsyncClient):
    response = await client.post(ROUTE, files=_upload(SPOT, PAR, ODD), data={"manufacturer": "Testco"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total_created"] == 3 and body["skipped"] == []

    by_model = {entry["model"]: entry for entry in body["created"]}
    spot = by_model["OFLTest Spot 300"]
    assert spot["manufacturer"] == "Testco"
    assert spot["fixture_type"] == "moving_head"
    assert spot["modes"] == [
        {"name": "9-channel", "channel_count": 9}, {"name": "5-channel", "channel_count": 5},
    ]
    assert spot["warnings"] == [] and spot["replaced"] is False
    assert len(by_model["OFLTest Odd Effect"]["warnings"]) == 3

    stored = await client.get(f"/api/fixtures/{spot['fixture_id']}")
    assert stored.status_code == 200, stored.text
    mode = next(m for m in stored.json()["modes"] if m["name"] == "9-channel")
    channels = sorted(mode["channels"], key=lambda c: c["channel_number"])
    assert channels[1]["channel_type"] == "pan_fine" and channels[1]["coarse_channel"] == 1
    assert [r["name"] for r in channels[4]["value_ranges"]] == ["Closed", "Open", "Strobe", "Open"]


@pytest.mark.asyncio
async def test_duplicates_are_skipped_unless_replace(client: AsyncClient):
    first = await client.post(ROUTE, files=_upload(PAR), data={"manufacturer": "Testco"})
    fixture_id = first.json()["created"][0]["fixture_id"]

    again = await client.post(ROUTE, files=_upload(PAR), data={"manufacturer": "testco"})
    assert again.status_code == 200, again.text
    body = again.json()
    assert body["created"] == []
    assert body["skipped"][0]["fixture_id"] == fixture_id
    assert "already in the library" in body["skipped"][0]["reason"]

    # The same fixture twice in one upload is one profile.
    twice = await client.post(
        ROUTE,
        files=[("files", ("a.json", _bytes(SPOT), "application/json")),
               ("files", ("b.json", _bytes(SPOT), "application/json"))],
        data={"manufacturer": "Testco"},
    )
    assert twice.json()["total_created"] == 1
    assert "earlier in this upload" in twice.json()["skipped"][0]["reason"]


@pytest.mark.asyncio
async def test_naming_the_manufacturer_later_fixes_the_unknown_profile(client: AsyncClient):
    first = await client.post(ROUTE, files=_upload(SPOT))
    created = first.json()["created"][0]
    assert created["manufacturer"] == "Unknown"
    assert any("does not name its manufacturer" in w for w in created["warnings"])

    # The recovery the warning gives: import again, naming it, with replace.
    again = await client.post(ROUTE, files=_upload(SPOT), data={"manufacturer": "Testco", "replace": "true"})
    fixed = again.json()["created"][0]
    assert fixed["fixture_id"] == created["fixture_id"] and fixed["replaced"] is True
    assert fixed["manufacturer"] == "Testco"

    listing = await client.get("/api/fixtures/", params={"search": "OFLTest Spot 300"})
    assert listing.json()["total"] == 1


@pytest.mark.asyncio
async def test_replace_keeps_the_profile_id_and_the_patch(client: AsyncClient, db_session, sample_rig_data):
    first = await client.post(ROUTE, files=_upload(PAR), data={"manufacturer": "Testco"})
    fixture_id = first.json()["created"][0]["fixture_id"]
    stored = (await client.get(f"/api/fixtures/{fixture_id}")).json()
    old_mode_id = next(m["id"] for m in stored["modes"] if m["name"] == "8-channel")

    rig = await client.post("/api/rigs/", json={**sample_rig_data, "name": "OFL replace rig"})
    assert rig.status_code == 201, rig.text
    patched = RigFixture(rig_id=rig.json()["id"], fixture_id=fixture_id, dmx_address=1, mode_id=old_mode_id)
    db_session.add(patched)
    await db_session.flush()

    # The new file renames the white channel; the patched mode still exists.
    edited = json.loads(_bytes(PAR))
    edited["availableChannels"]["Cool White"] = edited["availableChannels"].pop("White")
    for mode in edited["modes"]:
        mode["channels"] = ["Cool White" if c == "White" else c for c in mode["channels"]]
    response = await client.post(
        ROUTE,
        files=_upload(PAR, contents={PAR: json.dumps(edited).encode()}),
        data={"manufacturer": "Testco", "replace": "true"},
    )
    assert response.status_code == 200, response.text
    created = response.json()["created"][0]
    assert created["fixture_id"] == fixture_id and created["replaced"] is True

    after = (await client.get(f"/api/fixtures/{fixture_id}")).json()
    new_mode = next(m for m in after["modes"] if m["name"] == "8-channel")
    assert new_mode["id"] != old_mode_id
    assert len(after["modes"]) == 2
    assert "Cool White" in {c["name"] for c in new_mode["channels"]}

    # SQLite does not enforce the foreign key, so check the patch directly.
    mode_id = (await db_session.execute(
        select(RigFixture.mode_id).where(RigFixture.id == patched.id)
    )).scalar_one()
    assert mode_id == new_mode["id"]


@pytest.mark.asyncio
async def test_replace_refused_when_a_patched_mode_would_vanish(client: AsyncClient, db_session, sample_rig_data):
    first = await client.post(ROUTE, files=_upload(PAR), data={"manufacturer": "Testco"})
    fixture_id = first.json()["created"][0]["fixture_id"]
    stored = (await client.get(f"/api/fixtures/{fixture_id}")).json()
    mode_id = next(m["id"] for m in stored["modes"] if m["name"] == "4-channel")
    rig = await client.post("/api/rigs/", json={**sample_rig_data, "name": "OFL refuse rig"})
    db_session.add(RigFixture(rig_id=rig.json()["id"], fixture_id=fixture_id, dmx_address=1, mode_id=mode_id))
    await db_session.flush()

    edited = json.loads(_bytes(PAR))
    edited["modes"] = [m for m in edited["modes"] if m["name"] != "4-channel"]
    response = await client.post(
        ROUTE,
        files=_upload(PAR, contents={PAR: json.dumps(edited).encode()}),
        data={"manufacturer": "Testco", "replace": "true"},
    )
    body = response.json()
    assert body["created"] == []
    assert "'4-channel'" in body["skipped"][0]["reason"]
    after = (await client.get(f"/api/fixtures/{fixture_id}")).json()
    assert {m["id"] for m in after["modes"]} == {m["id"] for m in stored["modes"]}


@pytest.mark.asyncio
@pytest.mark.parametrize("name, content, detail", [
    ("broken.json", b"{ nope", "broken.json: invalid JSON"),
    ("nomodes.json", json.dumps({"name": "X", "availableChannels": {}}).encode(), "nomodes.json: missing 'modes'"),
    ("fixture.gdtf", b"PK", "must be a .json file"),
])
async def test_bad_files_are_a_400_and_nothing_is_written(client: AsyncClient, name, content, detail):
    response = await client.post(
        ROUTE,
        files=[("files", (SPOT, _bytes(SPOT), "application/json")),
               ("files", (name, content, "application/json"))],
        data={"manufacturer": "Testco"},
    )
    assert response.status_code == 400, response.text
    assert detail in response.json()["detail"]

    listing = await client.get("/api/fixtures/", params={"search": "OFLTest Spot 300"})
    assert listing.json()["total"] == 0
