"""
Re-match stand-in fixtures to an imported profile, over HTTP
===========================================================

GET /api/fixtures/rematch/preview and POST /api/fixtures/rematch/apply. What
matters to the operator: after importing the real profile for a type the
venue file named, the fixtures on its stand-in are found (by name, ignoring
case and punctuation), the mode that fits their patched footprint is
proposed, and Apply moves only those chosen, keeping address, position and
group, refusing (and writing nothing) when a new footprint would overlap.
"""

import pytest
from app.models.fixture import Fixture, FixtureMode, FixtureType
from app.models.rig import Rig, RigFixture
from app.services.venue_import.apply import PLACEHOLDER_MANUFACTURER, TAG_UNMATCHED
from app.services.venue_import.matching import PLACEHOLDER_SOURCE


async def stand_in(db, model, footprint):
    fixture = Fixture(manufacturer=PLACEHOLDER_MANUFACTURER, model=model, fixture_type=FixtureType.OTHER, source=PLACEHOLDER_SOURCE)
    db.add(fixture)
    await db.flush()
    mode = FixtureMode(fixture_id=fixture.id, name=f"Imported footprint ({footprint} ch)", channel_count=footprint)
    db.add(mode)
    await db.flush()
    return fixture, mode


async def real(db, manufacturer, model, counts):
    fixture = Fixture(manufacturer=manufacturer, model=model, fixture_type=FixtureType.MOVING_HEAD, source="ofl")
    db.add(fixture)
    await db.flush()
    modes = []
    for i, count in enumerate(counts):
        mode = FixtureMode(fixture_id=fixture.id, name=f"Mode {i + 1} ({count}ch)", channel_count=count)
        db.add(mode)
        modes.append(mode)
    await db.flush()
    return fixture, modes


async def rig_with(db, fixtures):
    """fixtures: list of ((profile, mode), address, extra kwargs)."""
    rig = Rig(name="Rematch rig", is_active=False)
    db.add(rig)
    await db.flush()
    made = []
    for i, ((profile, mode), address, extra) in enumerate(fixtures):
        rf = RigFixture(
            rig_id=rig.id, fixture_id=profile.id, mode_id=mode.id if mode else None, name=f"Light {i + 1}",
            universe=1, dmx_address=address, position_x=1.5 + i, position_y=6.0, position_z=-2.0,
            group_name="Truss movers", tags=["position_source:mvr", TAG_UNMATCHED, "group:Truss"], is_active=False,
            **extra,
        )
        db.add(rf)
        made.append(rf)
    await db.flush()
    return rig, made


@pytest.mark.asyncio
async def test_preview_matches_by_name_ignoring_case_and_punctuation(client, db_session):
    placeholder = await stand_in(db_session, "ROBE mega-pointe", 34)
    other = await stand_in(db_session, "Some Wash", 12)
    profile, modes = await real(db_session, "Robe", "MegaPointe", [20, 34, 39])
    _, (a, b, c) = await rig_with(db_session, [(placeholder, 1, {}), (placeholder, 41, {}), (other, 81, {})])

    response = await client.get("/api/fixtures/rematch/preview", params={"profile_id": profile.id})
    assert response.status_code == 200, response.text
    body = response.json()
    assert [f["id"] for f in body["fixtures"]] == [a.id, b.id]
    first = body["fixtures"][0]
    assert first["proposed_mode_id"] == modes[1].id
    assert first["footprint"] == 34
    assert first["current_profile"]["stand_in"] is True
    assert first["current_profile"]["model"] == "ROBE mega-pointe"


@pytest.mark.asyncio
async def test_preview_name_alone_matches_and_no_match_is_empty(client, db_session):
    placeholder = await stand_in(db_session, "Pointe", 16)
    profile, modes = await real(db_session, "Robe", "Pointe", [16, 24])
    unrelated, _ = await real(db_session, "Clay Paky", "Sharpy", [16])
    await rig_with(db_session, [(placeholder, 1, {})])

    hit = (await client.get("/api/fixtures/rematch/preview", params={"profile_id": profile.id})).json()
    assert hit["fixture_count"] == 1 and hit["fixtures"][0]["proposed_mode_id"] == modes[0].id
    miss = (await client.get("/api/fixtures/rematch/preview", params={"profile_id": unrelated.id})).json()
    assert miss["fixtures"] == []


@pytest.mark.asyncio
async def test_preview_ambiguous_or_unfit_mode_picks_none(client, db_session):
    twelve = await stand_in(db_session, "Twin Par", 12)
    profile, modes = await real(db_session, "Acme", "Twin Par", [12, 12, 8])
    await rig_with(db_session, [(twelve, 1, {})])
    body = (await client.get("/api/fixtures/rematch/preview", params={"profile_id": profile.id})).json()
    entry = body["fixtures"][0]
    assert entry["proposed_mode_id"] is None
    assert sorted(m["id"] for m in entry["candidate_modes"]) == sorted([modes[0].id, modes[1].id])

    nine = await stand_in(db_session, "Odd Par", 9)
    profile2, modes2 = await real(db_session, "Acme", "Odd Par", [6, 12])
    await rig_with(db_session, [(nine, 1, {})])
    entry2 = (await client.get("/api/fixtures/rematch/preview", params={"profile_id": profile2.id})).json()["fixtures"][0]
    assert entry2["proposed_mode_id"] is None
    assert len(entry2["candidate_modes"]) == 2 and "No mode has 9" in entry2["reason"]


@pytest.mark.asyncio
async def test_apply_moves_only_chosen_and_keeps_address_position_group(client, db_session):
    placeholder = await stand_in(db_session, "MegaPointe", 34)
    profile, modes = await real(db_session, "Robe", "MegaPointe", [34])
    _, (a, b) = await rig_with(db_session, [(placeholder, 1, {}), (placeholder, 41, {})])

    response = await client.post("/api/fixtures/rematch/apply", json={
        "profile_id": profile.id, "moves": [{"rig_fixture_id": a.id, "mode_id": modes[0].id}],
    })
    assert response.status_code == 200, response.text
    assert response.json()["moved_count"] == 1

    moved, kept = a, b
    for rf in (moved, kept):
        await db_session.refresh(rf)
    assert (moved.fixture_id, moved.mode_id) == (profile.id, modes[0].id)
    assert (moved.universe, moved.dmx_address) == (1, 1)
    assert (moved.position_x, moved.position_y, moved.position_z) == (1.5, 6.0, -2.0)
    assert moved.group_name == "Truss movers"
    assert moved.tags == ["position_source:mvr", "group:Truss"]
    assert moved.is_active is False
    assert kept.fixture_id == placeholder[0].id
    # The stand-in stays in the library.
    assert (await db_session.get(Fixture, placeholder[0].id)) is not None


@pytest.mark.asyncio
async def test_apply_refuses_overlap_and_writes_nothing(client, db_session):
    placeholder = await stand_in(db_session, "MegaPointe", 20)
    profile, modes = await real(db_session, "Robe", "MegaPointe", [20, 39])
    _, (a, b) = await rig_with(db_session, [(placeholder, 1, {}), (placeholder, 21, {})])

    # a in 20ch is clean; b in 39ch would run 21-59 and a in 39ch would reach 39, over b.
    response = await client.post("/api/fixtures/rematch/apply", json={
        "profile_id": profile.id,
        "moves": [{"rig_fixture_id": b.id, "mode_id": modes[0].id}, {"rig_fixture_id": a.id, "mode_id": modes[1].id}],
    })
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "Light 1" in detail and "Light 2" in detail and "overlapping" in detail

    for rf in (a, b):
        await db_session.refresh(rf)
        assert rf.fixture_id == placeholder[0].id
        assert rf.mode_id == placeholder[1].id
        assert TAG_UNMATCHED in rf.tags


@pytest.mark.asyncio
async def test_apply_refuses_a_fixture_that_does_not_match(client, db_session):
    placeholder = await stand_in(db_session, "Some Wash", 12)
    profile, modes = await real(db_session, "Robe", "MegaPointe", [12])
    _, (a,) = await rig_with(db_session, [(placeholder, 1, {})])
    response = await client.post("/api/fixtures/rematch/apply", json={
        "profile_id": profile.id, "moves": [{"rig_fixture_id": a.id, "mode_id": modes[0].id}],
    })
    assert response.status_code == 400
    await db_session.refresh(a)
    assert a.fixture_id == placeholder[0].id


async def assert_unmoved(db, rf, placeholder):
    await db.refresh(rf)
    assert (rf.fixture_id, rf.mode_id) == (placeholder[0].id, placeholder[1].id)
    assert TAG_UNMATCHED in rf.tags


@pytest.mark.asyncio
async def test_apply_refuses_overlap_with_a_neighbour_that_is_not_moving(client, db_session):
    placeholder = await stand_in(db_session, "MegaPointe", 20)
    profile, modes = await real(db_session, "Robe", "MegaPointe", [39])
    wash, wash_modes = await real(db_session, "Acme", "Wash", [10])
    _, (a, neighbour) = await rig_with(db_session, [(placeholder, 1, {}), ((wash, wash_modes[0]), 30, {})])

    # a in 39ch would run 1-39, over the wash at 30-39.
    response = await client.post("/api/fixtures/rematch/apply", json={
        "profile_id": profile.id, "moves": [{"rig_fixture_id": a.id, "mode_id": modes[0].id}],
    })
    assert response.status_code == 400
    assert "overlapping Light 2 at 1.30-39" in response.json()["detail"]
    await assert_unmoved(db_session, a, placeholder)


@pytest.mark.asyncio
async def test_apply_refuses_a_run_past_512_and_writes_nothing(client, db_session):
    placeholder = await stand_in(db_session, "MegaPointe", 12)
    profile, modes = await real(db_session, "Robe", "MegaPointe", [20])
    _, (a,) = await rig_with(db_session, [(placeholder, 500, {})])

    response = await client.post("/api/fixtures/rematch/apply", json={
        "profile_id": profile.id, "moves": [{"rig_fixture_id": a.id, "mode_id": modes[0].id}],
    })
    assert response.status_code == 400
    assert "past channel 512" in response.json()["detail"]
    await assert_unmoved(db_session, a, placeholder)


@pytest.mark.asyncio
async def test_apply_refuses_a_mode_of_another_profile(client, db_session):
    placeholder = await stand_in(db_session, "MegaPointe", 34)
    profile, _ = await real(db_session, "Robe", "MegaPointe", [34])
    _, foreign_modes = await real(db_session, "Robe", "Spiider", [34])
    _, (a,) = await rig_with(db_session, [(placeholder, 1, {})])

    response = await client.post("/api/fixtures/rematch/apply", json={
        "profile_id": profile.id, "moves": [{"rig_fixture_id": a.id, "mode_id": foreign_modes[0].id}],
    })
    assert response.status_code == 400
    assert "is not a mode of Robe MegaPointe" in response.json()["detail"]
    await assert_unmoved(db_session, a, placeholder)


@pytest.mark.asyncio
async def test_same_addresses_in_another_universe_or_rig_are_not_a_clash(client, db_session):
    placeholder = await stand_in(db_session, "MegaPointe", 20)
    profile, modes = await real(db_session, "Robe", "MegaPointe", [39])
    wash, wash_modes = await real(db_session, "Acme", "Wash", [10])
    _, (a, other_universe) = await rig_with(db_session, [(placeholder, 1, {}), ((wash, wash_modes[0]), 30, {})])
    other_universe.universe = 2
    await rig_with(db_session, [((wash, wash_modes[0]), 30, {})])  # same 1.30 in a second rig
    await db_session.flush()

    response = await client.post("/api/fixtures/rematch/apply", json={
        "profile_id": profile.id, "moves": [{"rig_fixture_id": a.id, "mode_id": modes[0].id}],
    })
    assert response.status_code == 200, response.text
    await db_session.refresh(a)
    assert (a.fixture_id, a.mode_id, a.dmx_address) == (profile.id, modes[0].id, 1)


@pytest.mark.asyncio
async def test_after_apply_readiness_no_longer_names_the_fixture(client, db_session):
    placeholder = await stand_in(db_session, "MegaPointe", 34)
    profile, modes = await real(db_session, "Robe", "MegaPointe", [34])
    rig, (a, b) = await rig_with(db_session, [(placeholder, 1, {}), (placeholder, 41, {})])
    response = await client.post("/api/fixtures/rematch/apply", json={
        "profile_id": profile.id, "moves": [{"rig_fixture_id": a.id, "mode_id": modes[0].id}],
    })
    assert response.status_code == 200, response.text
    checks = (await client.get(f"/api/rigs/{rig.id}/readiness")).json()["checks"]
    profiles = next(c for c in checks if c["id"] == "profiles")
    assert profiles["fixture_ids"] == [b.id]
    again = (await client.get("/api/fixtures/rematch/preview", params={"profile_id": profile.id})).json()
    assert [f["id"] for f in again["fixtures"]] == [b.id]
