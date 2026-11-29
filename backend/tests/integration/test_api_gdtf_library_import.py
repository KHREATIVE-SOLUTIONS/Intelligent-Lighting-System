"""
GDTF library import
===================

The Fixture Library's "Import GDTF fixture" button: .gdtf files go into the
fixture library only, never a rig. The contract is the OFL file import's:
every file checked before any write, duplicates skipped (or replaced in place,
keeping the id), and attributes this build cannot map reported as warnings.

Archives are built here with zipfile, small enough to read at a glance.
"""

import io
import zipfile
from typing import Dict, List, Optional, Sequence, Tuple

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models.rig import RigFixture
from app.services.fixture_library import gdtf_file_import
from app.services.fixture_library.gdtf_file_import import GDTFFileError, parse_gdtf_file

ROUTE = "/api/fixtures/import/gdtf/files"

# (attribute, offset) per channel; offset "1,2" is a 16-bit channel.
Mode = Tuple[str, Sequence[Tuple[str, str]]]

PAR_MODES: List[Mode] = [
    ("4ch", [("ColorAdd_R", "1"), ("ColorAdd_G", "2"), ("ColorAdd_B", "3"), ("Dimmer", "4")]),
    ("6ch", [("Dimmer", "1,2"), ("ColorAdd_R", "3"), ("ColorAdd_G", "4"), ("ColorAdd_B", "5"),
             ("Shutter1", "6")]),
]


def _description(modes: Sequence[Mode], manufacturer: str, model: str, fixture_type_id: str) -> str:
    body = []
    for name, channels in modes:
        rows = "".join(
            f'<DMXChannel Offset="{offset}" Geometry="Body">'
            f'<LogicalChannel Attribute="{attribute}">'
            f'<ChannelFunction Attribute="{attribute}" DMXFrom="0/1"/>'
            f"</LogicalChannel></DMXChannel>"
            for attribute, offset in channels
        )
        body.append(f'<DMXMode Name="{name}" Geometry="Body"><DMXChannels>{rows}</DMXChannels></DMXMode>')
    ids = f' FixtureTypeID="{fixture_type_id}"' if fixture_type_id else ""
    return (
        '<?xml version="1.0" encoding="UTF-8"?><GDTF DataVersion="1.2">'
        f'<FixtureType Name="{model}" ShortName="{model}" Manufacturer="{manufacturer}"{ids}>'
        f'<DMXModes>{"".join(body)}</DMXModes></FixtureType></GDTF>'
    )


def gdtf(
    modes: Sequence[Mode] = PAR_MODES,
    manufacturer: str = "Gdtfco",
    model: str = "Gdtf Par 7",
    fixture_type_id: str = "11111111-2222-3333-4444-555555555555",
    description: Optional[str] = None,
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "description.xml",
            description if description is not None
            else _description(modes, manufacturer, model, fixture_type_id),
        )
    return buffer.getvalue()


def _upload(*named: Tuple[str, bytes]):
    return [("files", (name, content, "application/octet-stream")) for name, content in named]


def _zip_without_description() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("thumbnail.png", b"not a description")
    return buffer.getvalue()


async def _library_total(client: AsyncClient, search: str) -> int:
    return (await client.get("/api/fixtures/", params={"search": search})).json()["total"]


# -- parsing ----------------------------------------------------------------


def test_parse_reuses_the_gdtf_parser_and_stamps_the_file():
    parsed = parse_gdtf_file("par.gdtf", gdtf())
    data = parsed.fixture_data
    assert (parsed.manufacturer, parsed.model) == ("Gdtfco", "Gdtf Par 7")
    assert data["source"] == "gdtf" and data["gdtf_file"] == "par.gdtf"
    assert data["has_rgb"] is True
    six = next(m for m in data["modes"] if m["name"] == "6ch")
    assert [c["channel_type"] for c in six["channels"]] == [
        "dimmer", "dimmer", "red", "green", "blue", "shutter",
    ]
    assert (six["channels"][1]["is_fine"], six["channels"][1]["coarse_channel"]) == (True, 1)
    assert parsed.warnings == []


def test_unmapped_attributes_are_warnings_once_each():
    modes = [
        ("a", [("Dimmer", "1"), ("Fogginess", "2,3")]),
        ("b", [("Fogginess", "1"), ("Wobble", "2")]),
    ]
    parsed = parse_gdtf_file("odd.gdtf", gdtf(modes))
    assert len(parsed.warnings) == 2, parsed.warnings
    assert "'Fogginess' (mode 'a', 'b') could not be mapped" in parsed.warnings[0]
    assert "'Wobble' (mode 'b')" in parsed.warnings[1]


def test_missing_manufacturer_is_a_warning():
    parsed = parse_gdtf_file("anon.gdtf", gdtf(manufacturer=""))
    assert parsed.manufacturer == "Unknown"
    assert any("does not name its manufacturer" in w for w in parsed.warnings)


@pytest.mark.parametrize("content, reason", [
    (b"plain text", "not a valid GDTF file"),
    (_zip_without_description(), "no description.xml"),
    (gdtf(modes=[]), "no DMX mode"),
    (gdtf(description="<GDTF><FixtureType Name='x'"), "Invalid GDTF XML"),
])
def test_unusable_files_are_refused_naming_the_file(content, reason):
    with pytest.raises(GDTFFileError, match=reason) as caught:
        parse_gdtf_file("bad.gdtf", content)
    assert str(caught.value).startswith("bad.gdtf: ")


def test_oversized_file_is_refused(monkeypatch):
    monkeypatch.setattr(gdtf_file_import, "MAX_GDTF_FILE_BYTES", 100)
    with pytest.raises(GDTFFileError, match="larger than"):
        parse_gdtf_file("big.gdtf", gdtf())


# -- API --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_import_adds_library_profiles_only(client: AsyncClient):
    rigs_before = (await client.get("/api/rigs/")).json()
    response = await client.post(ROUTE, files=_upload(
        ("par.gdtf", gdtf()),
        ("odd.gdtf", gdtf([("m", [("Dimmer", "1"), ("Wobble", "2")])], model="Gdtf Odd", fixture_type_id="")),
    ))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total_created"] == 2 and body["skipped"] == []

    by_model = {entry["model"]: entry for entry in body["created"]}
    par = by_model["Gdtf Par 7"]
    assert par["replaced"] is False and par["warnings"] == []
    assert par["gdtf_id"] == "11111111-2222-3333-4444-555555555555"
    assert par["modes"] == [{"name": "4ch", "channel_count": 4}, {"name": "6ch", "channel_count": 6}]
    assert any("'Wobble'" in w for w in by_model["Gdtf Odd"]["warnings"])

    stored = (await client.get(f"/api/fixtures/{par['fixture_id']}")).json()
    assert stored["source"] == "gdtf"
    six = next(m for m in stored["modes"] if m["name"] == "6ch")
    channels = sorted(six["channels"], key=lambda c: c["channel_number"])
    assert channels[1]["is_fine"] is True and channels[1]["coarse_channel"] == 1

    assert (await client.get("/api/rigs/")).json() == rigs_before


@pytest.mark.asyncio
@pytest.mark.parametrize("name, content, detail", [
    ("fixture.json", b"{}", "fixture.json: a GDTF fixture file must be a .gdtf file"),
    ("broken.gdtf", b"PK not really", "broken.gdtf: not a valid GDTF file"),
    ("empty.gdtf", _zip_without_description(), "empty.gdtf: no description.xml"),
    ("silent.gdtf", gdtf(modes=[], model="Silent"), "silent.gdtf: no DMX mode"),
])
async def test_one_bad_file_rejects_the_upload_and_nothing_is_written(client: AsyncClient, name, content, detail):
    response = await client.post(ROUTE, files=_upload(("par.gdtf", gdtf()), (name, content)))
    assert response.status_code == 400, response.text
    assert detail in response.json()["detail"]
    assert await _library_total(client, "Gdtf Par 7") == 0


@pytest.mark.asyncio
async def test_oversized_upload_is_a_400(client: AsyncClient, monkeypatch):
    monkeypatch.setattr(gdtf_file_import, "MAX_GDTF_FILE_BYTES", 100)
    response = await client.post(ROUTE, files=_upload(("par.gdtf", gdtf())))
    assert response.status_code == 400
    assert "par.gdtf: file is larger than" in response.json()["detail"]


@pytest.mark.asyncio
async def test_duplicates_are_skipped_unless_replace(client: AsyncClient):
    first = await client.post(ROUTE, files=_upload(("par.gdtf", gdtf())))
    fixture_id = first.json()["created"][0]["fixture_id"]

    # Same manufacturer and name (different case, no GDTF id) is the same profile.
    again = await client.post(ROUTE, files=_upload(
        ("par-again.gdtf", gdtf(manufacturer="GDTFCO", model="gdtf par 7", fixture_type_id="")),
    ))
    body = again.json()
    assert body["created"] == []
    assert body["skipped"][0]["fixture_id"] == fixture_id
    assert "already in the library" in body["skipped"][0]["reason"]

    # The same fixture twice in one upload is one profile.
    twice = await client.post(ROUTE, files=_upload(
        ("a.gdtf", gdtf(model="Twin", fixture_type_id="")),
        ("b.gdtf", gdtf(model="Twin", fixture_type_id="")),
    ))
    assert twice.json()["total_created"] == 1
    assert "earlier in this upload" in twice.json()["skipped"][0]["reason"]
    assert await _library_total(client, "Gdtf Par 7") == 1


@pytest.mark.asyncio
async def test_replace_keeps_the_profile_id_and_the_patch(client: AsyncClient, db_session, sample_rig_data):
    first = await client.post(ROUTE, files=_upload(("par.gdtf", gdtf())))
    fixture_id = first.json()["created"][0]["fixture_id"]
    stored = (await client.get(f"/api/fixtures/{fixture_id}")).json()
    old_mode_id = next(m["id"] for m in stored["modes"] if m["name"] == "6ch")

    rig = await client.post("/api/rigs/", json={**sample_rig_data, "name": "GDTF replace rig"})
    assert rig.status_code == 201, rig.text
    patched = RigFixture(rig_id=rig.json()["id"], fixture_id=fixture_id, dmx_address=1, mode_id=old_mode_id)
    db_session.add(patched)
    await db_session.flush()

    edited = [PAR_MODES[0], ("6ch", [*PAR_MODES[1][1][:-1], ("ColorAdd_W", "6")])]
    response = await client.post(
        ROUTE, files=_upload(("par.gdtf", gdtf(edited))), data={"replace": "true"},
    )
    assert response.status_code == 200, response.text
    created = response.json()["created"][0]
    assert created["fixture_id"] == fixture_id and created["replaced"] is True

    after = (await client.get(f"/api/fixtures/{fixture_id}")).json()
    assert after["gdtf_id"] == "11111111-2222-3333-4444-555555555555"
    assert len(after["modes"]) == 2
    new_mode = next(m for m in after["modes"] if m["name"] == "6ch")
    assert new_mode["id"] != old_mode_id
    assert "white" in {c["channel_type"] for c in new_mode["channels"]}

    mode_id = (await db_session.execute(
        select(RigFixture.mode_id).where(RigFixture.id == patched.id)
    )).scalar_one()
    assert mode_id == new_mode["id"]
    assert await _library_total(client, "Gdtf Par 7") == 1


@pytest.mark.asyncio
async def test_replace_refused_when_a_patched_mode_would_vanish(client: AsyncClient, db_session, sample_rig_data):
    first = await client.post(ROUTE, files=_upload(("par.gdtf", gdtf())))
    fixture_id = first.json()["created"][0]["fixture_id"]
    stored = (await client.get(f"/api/fixtures/{fixture_id}")).json()
    mode_id = next(m["id"] for m in stored["modes"] if m["name"] == "4ch")
    rig = await client.post("/api/rigs/", json={**sample_rig_data, "name": "GDTF refuse rig"})
    db_session.add(RigFixture(rig_id=rig.json()["id"], fixture_id=fixture_id, dmx_address=1, mode_id=mode_id))
    await db_session.flush()

    response = await client.post(
        ROUTE, files=_upload(("par.gdtf", gdtf([PAR_MODES[1]]))), data={"replace": "true"},
    )
    body = response.json()
    assert body["created"] == []
    assert "'4ch'" in body["skipped"][0]["reason"]
    after = (await client.get(f"/api/fixtures/{fixture_id}")).json()
    assert {m["id"] for m in after["modes"]} == {m["id"] for m in stored["modes"]}


@pytest.mark.asyncio
async def test_rig_dialog_single_file_route_is_unchanged(client: AsyncClient):
    response = await client.post(
        "/api/fixtures/import/gdtf", files={"file": ("par.gdtf", gdtf(), "application/octet-stream")},
    )
    assert response.status_code == 200, response.text
    assert response.json()["created"] is True and response.json()["fixture_id"]
