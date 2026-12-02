"""
Flash-and-tap's own placing keeps out of pillars (slice 48, backlog #58)
========================================================================

Slice 47 slid a flash-and-tap tap clear of a pillar. The walkthrough places
lights three more ways, and here each does the same: the **row fit** (the
lights spaced between two tapped ends), the **mirror** of the guesses that are
left, and a row's **trim height** (a new height can bring a row into a short
or raised pillar).

What has to hold: a light that would stand inside a pillar (its footprint
grown by 0.15 m, between its base and top) stands beside it instead, and the
state's `pillar_note` names it; every other light, and every other field, is
what it was; and in a room with no pillars (or no room at all) a fit and a
mirror store exactly what they stored before this slice.

The room is put on the rig directly rather than by a scan: applying a scan
moves template guesses (slice 46), and the walkthrough is what is under test.
"""

import math

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.api.endpoints.rig_identify import _PillarSlides, _sessions
from app.models.rig import Rig
from tests.integration.test_flash_and_tap import (  # noqa: F401 - dmx_state and fast_row_check are fixtures
    GUESS, MEASURED, build_rig, dmx_state, fast_row_check, fixtures_by_name, light, row, start, tap,
)

CLEARANCE = 0.15
ROOM = {"width": 20.0, "depth": 16.0, "height": 8.0}


def pillar(x: float, z: float, radius: float = 0.3, **extra) -> dict:
    return {"name": f"Pillar {extra.pop('number', 1)}", "shape": "round", "center_x": x, "center_z": z,
            "radius": radius, "base_height": 0.0, **extra}


async def put_room(db_session, rig_id: int, pillars) -> None:
    """A scanned room on the rig; `pillars` None stores a room with no pillars key at all."""
    rig = (await db_session.execute(select(Rig).where(Rig.id == rig_id))).scalar_one()
    shell = {"source": "scan", "room": dict(ROOM)}
    if pillars is not None:
        shell["pillars"] = list(pillars)
    rig.room_shell = shell
    await db_session.commit()


def clear_of(item: dict, x: float, z: float) -> bool:
    return math.hypot(x - item["center_x"], z - item["center_z"]) >= item["radius"] + CLEARANCE


def comparable(entry: dict) -> dict:
    """Every field but the timestamps and the ids, which differ between two rigs: what must be unchanged."""
    # `fixture` is the library profile, made afresh for each rig here: not something a placement writes.
    return {k: v for k, v in entry.items()
            if k not in ("created_at", "updated_at", "fixture", "mode") and not k.endswith("id")}


def steps_of(state: dict) -> dict:
    """The walkthrough's own record of each light, by label, as the session holds it."""
    return {step.label: step for step in _sessions[state["session_id"]].steps}


async def fitted_row(client, sample_rig_data, sample_fixture_data, db_session, pillars, *, room=True):
    """A five-light row tapped at both ends and fitted; returns the fit's state and the rig's lights."""
    lights = row("Spot ", 1, [-4.0, -2.0, 0.0, 2.0, 4.0], -3.0, "US Truss Spots")
    rig_id, _ = await build_rig(client, sample_rig_data, sample_fixture_data, lights)
    if room:
        await put_room(db_session, rig_id, pillars)
    state, base = await start(client, rig_id)
    state = await tap(client, base, state, -4.0, -3.0)
    state = await tap(client, base, state, 4.0, -3.0)
    assert state["row"]["stage"] == "fit_offer"
    fitted = await client.post(f"{base}/fit-row")
    assert fitted.status_code == 200, fitted.text
    rows = await fixtures_by_name(client, rig_id)
    await client.post(f"{base}/end")
    return fitted.json(), rows


class TestTheRowFit:

    @pytest.mark.asyncio
    async def test_a_light_the_line_puts_inside_a_pillar_stands_beside_it_and_is_named(
        self, client: AsyncClient, db_session, sample_rig_data, sample_fixture_data, dmx_state, fast_row_check,  # noqa: F811
    ):
        column = pillar(0.0, -3.0)
        state, rows = await fitted_row(client, sample_rig_data, sample_fixture_data, db_session, [column])

        spot = rows["Spot 3"]
        assert clear_of(column, spot["position_x"], spot["position_z"])
        # Slid along X at the row's own depth, so the row keeps its line.
        assert spot["position_z"] == -3.0 and abs(spot["position_x"]) == pytest.approx(0.452)
        assert state["pillar_note"] == (
            "Pillar 1: 1 fixture that would have stood inside it was slid clear of it: Spot 3."
        )
        # The session's own record agrees with what is stored.
        shown = {f["label"]: f for f in state["row"]["fixtures"]}
        assert (shown["Spot 3"]["position_x"], shown["Spot 3"]["position_z"]) == (
            spot["position_x"], spot["position_z"])

        # The others are where the arithmetic put them, and every light is still a fit, unconfirmed.
        assert [rows[f"Spot {n}"]["position_x"] for n in (1, 2, 4, 5)] == [-4.0, -2.0, 2.0, 4.0]
        assert {rows[f"Spot {n}"]["position_y"] for n in range(1, 6)} == {6.0}
        assert "position_source:row_fit" in spot["tags"] and "position_unconfirmed" in spot["tags"]
        assert [f["label"] for f in state["row"]["fixtures"]] == [f"Spot {n}" for n in range(1, 6)]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("room", ["none", "no pillars key", "empty list", "pillar elsewhere"])
    async def test_a_room_with_no_pillar_in_the_way_fits_exactly_as_before(
        self, room, client: AsyncClient, db_session, sample_rig_data, sample_fixture_data,
        dmx_state, fast_row_check,  # noqa: F811
    ):
        before, before_rows = await fitted_row(
            client, sample_rig_data, sample_fixture_data, db_session, None, room=False)
        pillars = {"none": None, "no pillars key": None, "empty list": [],
                   "pillar elsewhere": [pillar(6.0, 5.0)]}[room]
        after, after_rows = await fitted_row(
            client, sample_rig_data, sample_fixture_data, db_session, pillars, room=room != "none")

        assert after["pillar_note"] is None
        assert [comparable(f) for f in after["row"]["fixtures"]] == [
            comparable(f) for f in before["row"]["fixtures"]]
        assert sorted(after_rows) == sorted(before_rows)
        for name in before_rows:
            assert comparable(after_rows[name]) == comparable(before_rows[name]), name


async def mirrored(client, sample_rig_data, sample_fixture_data, db_session, pillars, *, xs, z, room=True):
    """Taps that run right to left, then the mirror taken; returns its state and the rig's lights."""
    lights = (
        row("Spot ", 1, [-4.0, -2.0, 0.0, 2.0, 4.0], -3.0, "US Truss Spots")
        + row("Tower ", 201, xs, z, "SL Tower Wash")
        + [light("Off", 401, -2.0, 4.0, active=False, tags=GUESS + ["unmatched_type"])]
        + [light("Measured", 441, -1.0, 1.0, tags=MEASURED)]
    )
    rig_id, _ = await build_rig(client, sample_rig_data, sample_fixture_data, lights)
    if room:
        await put_room(db_session, rig_id, pillars)
    state, base = await start(client, rig_id)
    state = await tap(client, base, state, 4.0, -3.0)
    state = await tap(client, base, state, -4.0, -3.0)
    assert state["mirror_offer"] == {"fixtures": 3}
    answered = await client.post(f"{base}/mirror")
    assert answered.status_code == 200, answered.text
    steps = steps_of(answered.json())
    rows = await fixtures_by_name(client, rig_id)
    await client.post(f"{base}/end")
    return answered.json(), steps, rows


class TestTheMirror:

    @pytest.mark.asyncio
    async def test_a_guess_mirrored_into_a_pillar_stands_beside_it_and_is_named(
        self, client: AsyncClient, db_session, sample_rig_data, sample_fixture_data, dmx_state, fast_row_check,  # noqa: F811
    ):
        # Mirrored, the towers land at x 5.0, 4.5 and 4.0; the pillar at 4.6 holds the first two.
        column = pillar(4.6, 2.0)
        state, following, rows = await mirrored(
            client, sample_rig_data, sample_fixture_data, db_session, [column], xs=[-5.0, -4.5, -4.0], z=2.0)

        assert state["mirrored"] is True
        assert state["pillar_note"] == (
            "Pillar 1: 2 fixtures that would have stood inside it were slid clear of it: Tower 1, Tower 2."
        )
        for name in ("Tower 1", "Tower 2"):
            assert clear_of(column, rows[name]["position_x"], rows[name]["position_z"])
            assert rows[name]["position_z"] == 2.0
        # Each the nearer way: Tower 1 out of the right side, Tower 2 out of the left.
        assert rows["Tower 1"]["position_x"] == pytest.approx(5.052)
        # Its nearer way out would be Tower 1's right side, but that place is held.
        assert rows["Tower 2"]["position_x"] == pytest.approx(4.148)
        assert rows["Tower 3"]["position_x"] == 4.0, "a light already clear is mirrored and nothing more"
        assert rows["Off"]["position_x"] == 2.0 and rows["Measured"]["position_x"] == -1.0
        assert "position_unconfirmed" in rows["Tower 1"]["tags"]

        for name in ("Tower 1", "Tower 2", "Tower 3"):
            assert (following[name].position_x, following[name].position_z) == (
                rows[name]["position_x"], rows[name]["position_z"])

    @pytest.mark.asyncio
    @pytest.mark.parametrize("room", ["none", "empty list", "pillar elsewhere"])
    async def test_a_room_with_no_pillar_in_the_way_mirrors_exactly_as_before(
        self, room, client: AsyncClient, db_session, sample_rig_data, sample_fixture_data,
        dmx_state, fast_row_check,  # noqa: F811
    ):
        # Unrounded places: the mirror must negate X exactly and leave Z exactly alone.
        xs, z = [-5.1234567, -4.5000001, -3.9876543], 2.0004567
        pillars = {"none": None, "empty list": [], "pillar elsewhere": [pillar(-6.0, -5.0)]}[room]
        state, following, rows = await mirrored(
            client, sample_rig_data, sample_fixture_data, db_session, pillars, xs=xs, z=z, room=room != "none")

        assert state["pillar_note"] is None
        assert [rows[f"Tower {n}"]["position_x"] for n in (1, 2, 3)] == [-x for x in xs]
        assert {rows[f"Tower {n}"]["position_z"] for n in (1, 2, 3)} == {z}
        assert [following[f"Tower {n}"].position_x for n in (1, 2, 3)] == [-x for x in xs]
        assert {following[f"Tower {n}"].position_z for n in (1, 2, 3)} == {z}


class TestTheTrimHeight:

    @pytest.mark.asyncio
    async def test_a_new_trim_that_brings_a_row_into_a_short_pillar_slides_the_light_in_it(
        self, client: AsyncClient, db_session, sample_rig_data, sample_fixture_data, dmx_state,  # noqa: F811
    ):
        column = pillar(0.0, -3.0, height=2.0)
        rig_id, _ = await build_rig(
            client, sample_rig_data, sample_fixture_data, row("Spot ", 1, [-2.0, 0.0, 2.0], -3.0, "US Truss"))
        await put_room(db_session, rig_id, [column])
        state, base = await start(client, rig_id)

        # At 6 m the row hangs over the 2 m column: nothing moves.
        same = await client.post(f"{base}/row-height", json={"height": 6.5})
        assert same.status_code == 200 and same.json()["pillar_note"] is None
        assert (await fixtures_by_name(client, rig_id))["Spot 2"]["position_x"] == 0.0

        low = await client.post(f"{base}/row-height", json={"height": 1.5})
        assert low.status_code == 200, low.text
        assert low.json()["pillar_note"] == (
            "Pillar 1: 1 fixture that would have stood inside it was slid clear of it: Spot 2."
        )
        rows = await fixtures_by_name(client, rig_id)
        assert clear_of(column, rows["Spot 2"]["position_x"], rows["Spot 2"]["position_z"])
        assert rows["Spot 2"]["position_y"] == 1.5 and rows["Spot 2"]["position_z"] == -3.0
        assert [rows[n]["position_x"] for n in ("Spot 1", "Spot 3")] == [-2.0, 2.0]
        assert "position_unconfirmed" in rows["Spot 2"]["tags"], "a height is not a location"
        shown = {f["label"]: f for f in low.json()["row"]["fixtures"]}
        assert shown["Spot 2"]["position_x"] == rows["Spot 2"]["position_x"]
        await client.post(f"{base}/end")


class TestTwoLightsOffOnePillar:

    def test_the_second_light_slid_to_a_held_place_goes_the_other_way(self):
        shell = {"source": "scan", "room": dict(ROOM), "pillars": [pillar(0.3, 0.0)]}
        slides = _PillarSlides(shell)
        first = slides.ask("A", 0.0, 1.0, 0.0)
        second = slides.ask("B", 0.05, 1.0, 0.0)
        assert first == pytest.approx((-0.152, 0.0))
        assert second == pytest.approx((0.752, 0.0)), "not stacked on the first"
        assert slides.note() == "Pillar 1: 2 fixtures that would have stood inside it were slid clear of it: A, B."

    def test_hemmed_in_by_held_places_it_shares_one_rather_than_being_called_stuck(self):
        shell = {"source": "scan", "room": dict(ROOM), "pillars": [pillar(0.0, 0.0)]}
        slides = _PillarSlides(shell)
        places = [slides.ask(name, x, 1.0, 0.0) for name, x in (("A", -0.1), ("B", 0.1), ("C", 0.0))]
        assert places[0] == pytest.approx((-0.452, 0.0)) and places[1] == pytest.approx((0.452, 0.0))
        assert places[2] is not None and not slides.stuck

    def test_a_place_already_clear_comes_back_as_none_and_says_nothing(self):
        slides = _PillarSlides({"source": "scan", "room": dict(ROOM), "pillars": [pillar(0.0, 0.0)]})
        assert slides.ask("A", 3.0, 1.0, 0.0) is None and slides.note() is None
        assert _PillarSlides(None).ask("A", 0.0, 1.0, 0.0) is None


class TestTheFixtureRoutes:
    """The properties panel types a place through PUT .../fixtures/{id}; a fixture can be added with one."""

    @pytest.mark.asyncio
    async def test_a_place_typed_into_a_pillar_is_stored_beside_it_and_batch_update_stays_exact(
        self, client: AsyncClient, db_session, sample_rig_data, sample_fixture_data,
    ):
        rig_id, ids = await build_rig(
            client, sample_rig_data, sample_fixture_data, row("Spot ", 1, [-2.0, 2.0], -3.0, "US Truss"))
        column = pillar(0.0, 1.0)
        await put_room(db_session, rig_id, [column])
        path = f"/api/rigs/{rig_id}/fixtures/{ids['Spot 1']}"

        typed = await client.put(path, json={"position_x": 0.1})
        assert typed.status_code == 200, typed.text
        assert typed.json()["position_x"] == 0.1 and typed.json()["position_z"] == -3.0, "clear: as typed"

        typed = await client.put(path, json={"position_z": 1.0})
        stored = typed.json()
        assert clear_of(column, stored["position_x"], stored["position_z"])
        assert stored["position_z"] == 1.0 and stored["position_x"] == pytest.approx(0.452)

        # A name typed does not ask the pillars, and a place already clear is stored as it is.
        renamed = await client.put(path, json={"name": "Spot One"})
        assert renamed.json()["position_x"] == stored["position_x"]

        # Undo and redo write through batch-update: that puts back exactly what it is given.
        exact = await client.put(f"/api/rigs/{rig_id}/fixtures/batch-update", json={"fixtures": [
            {"id": ids["Spot 1"], "position_x": 0.0, "position_z": 1.0}]})
        assert exact.status_code == 200, exact.text
        assert (await fixtures_by_name(client, rig_id))["Spot One"]["position_x"] == 0.0

    @pytest.mark.asyncio
    async def test_a_fixture_added_inside_a_pillar_is_added_beside_it(
        self, client: AsyncClient, db_session, sample_rig_data, sample_fixture_data,
    ):
        rig_id, _ = await build_rig(
            client, sample_rig_data, sample_fixture_data, [light("Old", 1, -4.0, -3.0)])
        column = pillar(1.0, 1.0)
        await put_room(db_session, rig_id, [column])
        old = (await fixtures_by_name(client, rig_id))["Old"]
        added = await client.post(f"/api/rigs/{rig_id}/fixtures", json={
            "fixture_id": old["fixture_id"], "mode_id": old["mode_id"], "universe": 0,
            **light("New", 101, 1.05, 1.0),
        })
        assert added.status_code == 201, added.text
        assert clear_of(column, added.json()["position_x"], added.json()["position_z"])
        assert added.json()["position_z"] == 1.0 and added.json()["position_y"] == 6.0

    @pytest.mark.asyncio
    async def test_a_fixture_a_qr_scan_adds_at_the_middle_of_the_floor_is_added_beside_a_pillar_there(
        self, client: AsyncClient, db_session, sample_rig_data, sample_fixture_data,
    ):
        rig_id, _ = await build_rig(
            client, sample_rig_data, sample_fixture_data, [light("Old", 1, -4.0, -3.0)])
        old = (await fixtures_by_name(client, rig_id))["Old"]
        column = pillar(0.0, 0.0)
        await put_room(db_session, rig_id, [column])

        scanned = await client.post(f"/api/rigs/{rig_id}/scan", json={"qr_data": str(old["fixture_id"])})
        assert scanned.status_code == 200, scanned.text
        added = next(f for f in (await fixtures_by_name(client, rig_id)).values()
                     if f["id"] == scanned.json()["rig_fixture_id"])
        assert clear_of(column, added["position_x"], added["position_z"])
        assert added["position_y"] == 0.0


class TestSlideOneFixture:

    def test_a_record_with_no_place_yet_is_taken_as_the_middle_of_the_floor(self):
        from types import SimpleNamespace

        from app.services.room_scan.pillars import slide_fixture_clear_of_pillars

        shell = {"source": "scan", "room": dict(ROOM), "pillars": [pillar(0.0, 0.0)]}
        record = SimpleNamespace(position_x=None, position_y=None, position_z=None)
        assert slide_fixture_clear_of_pillars(shell, record) == "Pillar 1"
        assert clear_of(pillar(0.0, 0.0), record.position_x, record.position_z) and record.position_y is None

        elsewhere = SimpleNamespace(position_x=3.0, position_y=None, position_z=None)
        assert slide_fixture_clear_of_pillars(shell, elsewhere) is None
        assert (elsewhere.position_x, elsewhere.position_z) == (3.0, None), "a clear place is not touched"
        assert slide_fixture_clear_of_pillars(None, record) is None
