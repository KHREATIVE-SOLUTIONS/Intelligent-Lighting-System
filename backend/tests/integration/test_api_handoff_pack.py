"""
Venue handoff pack over HTTP
============================

GET /api/rigs/{id}/handoff-pack: one zip with patch.csv, groups.csv,
readiness.md, the grandMA2 and MVR exports and a README. What matters to the
operator: every fixture is in the patch with its address and whether its
position was guessed; the console files are the ones the export routes give;
a writer that fails leaves its file out but the pack still builds and says so;
and building it changes nothing.
"""

import csv
import io
import zipfile

import pytest
from httpx import AsyncClient

from app.models.fixture import FixtureMode
from app.services.fixture_test import function_walk as fw
from app.services.fixture_test.setup_check import patch_signature
from app.services.rig import handoff_pack, readiness as readiness_service
from app.services.venue_import.apply import TAG_UNCONFIRMED, TAG_UNPLACED
from tests.integration.test_api_readiness import imported_liv, make_rig, snapshot

PACK = "/api/rigs/{}/handoff-pack"


async def pack(client, rig_id):
    response = await client.get(PACK.format(rig_id))
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    assert "_handoff_pack.zip" in response.headers["content-disposition"]
    return zipfile.ZipFile(io.BytesIO(response.content))


def read_csv(zf, name):
    return list(csv.DictReader(io.StringIO(zf.read(name).decode("utf-8"))))


def header(zf, name):
    return next(csv.reader(io.StringIO(zf.read(name).decode("utf-8"))))


class TestTheLivDemoRig:

    @pytest.mark.asyncio
    async def test_every_file_is_there_and_the_patch_has_every_fixture(self, client: AsyncClient, db_session):
        rig_id = await imported_liv(client)

        zf = await pack(client, rig_id)

        names = set(zf.namelist())
        assert {"README.txt", "patch.csv", "groups.csv", "readiness.md", "patch-sheet.html"} <= names
        assert {"Readiness_LIV_ma2.xml", "Readiness_LIV_ma2_script.txt", "Readiness_LIV.mvr"} <= names
        assert header(zf, "patch.csv") == handoff_pack.PATCH_COLUMNS
        assert header(zf, "groups.csv") == handoff_pack.GROUP_COLUMNS
        patch = read_csv(zf, "patch.csv")
        assert len(patch) == 36
        assert len({r["fixture_id"] for r in patch}) == 36
        # Universes counted from 1, as the readiness check names them ("universe 4 channels 337-340").
        booth = next(r for r in patch if r["name"] == "Booth Wash 1")
        assert (booth["universe"], booth["address"]) == ("4", "325")
        # The import sets no DMX mode: blank, not the guessed 16 channels.
        assert booth["mode"] == "" and booth["channels"] == ""
        for row in patch:
            assert row["position"] in ("confirmed", "guessed", "none")
            if row["position"] != "none":
                assert row["position_name"] and row["x"] and row["y"] and row["z"]

    @pytest.mark.asyncio
    async def test_the_console_files_are_the_ones_the_export_routes_give(self, client: AsyncClient, db_session):
        rig_id = await imported_liv(client)

        zf = await pack(client, rig_id)

        for route, name in (("ma2-xml", "Readiness_LIV_ma2.xml"), ("ma2-macro", "Readiness_LIV_ma2_script.txt"),
                            ("mvr", "Readiness_LIV.mvr")):
            response = await client.get(f"/api/rigs/{rig_id}/export/{route}")
            assert response.status_code == 200
            assert zf.read(name) == response.content, name

    @pytest.mark.asyncio
    async def test_groups_list_the_same_ids_as_the_patch(self, client: AsyncClient, db_session):
        rig_id = await imported_liv(client)

        zf = await pack(client, rig_id)

        patch = read_csv(zf, "patch.csv")
        groups = read_csv(zf, "groups.csv")
        assert groups
        for group in groups:
            expected = [r["fixture_id"] for r in patch if group["group"] in r["groups"].split("; ")]
            assert group["fixture_ids"].split(" ") == expected

    @pytest.mark.asyncio
    async def test_readiness_is_in_words_worst_first_with_a_time(self, client: AsyncClient, db_session):
        rig_id = await imported_liv(client)
        report = (await client.get(f"/api/rigs/{rig_id}/readiness")).json()

        zf = await pack(client, rig_id)

        text = zf.read("readiness.md").decode("utf-8")
        assert "Read at " in text and "(UTC)" in text
        ranks = {"Fail": 2, "Warn": 1, "OK": 0}
        headings = [line[3:].split(":", 1)[0] for line in text.splitlines() if line.startswith("## ")]
        assert len(headings) == len(report["checks"])
        assert [ranks[h] for h in headings] == sorted((ranks[h] for h in headings), reverse=True)
        for check in report["checks"]:
            assert check["message"] in text

    @pytest.mark.asyncio
    async def test_building_it_changes_nothing(self, client: AsyncClient, db_session):
        rig_id = await imported_liv(client)
        before = await snapshot(db_session, rig_id)

        await pack(client, rig_id)

        assert await snapshot(db_session, rig_id) == before


class TestAHandMadeRig:

    async def rig(self, db):
        return await make_rig(db, [
            {"name": "Read Spot", "x": -2.0, "tags": ["position_source:mvr", "hang_position:Front truss"]},
            {"name": "Guess Spot", "x": 2.0, "tags": [TAG_UNCONFIRMED], "group_name": "Spots"},
            {"name": "Lost Spot", "x": 0.0, "y": 0.0, "tags": [TAG_UNPLACED], "group_name": None,
             "universe": 1, "dmx_address": 101},
        ], name="Hand Rig")

    @pytest.mark.asyncio
    async def test_confirmed_guessed_and_unplaced_are_told_apart(self, client: AsyncClient, db_session):
        rig, made = await self.rig(db_session)

        zf = await pack(client, rig.id)

        rows = {r["name"]: r for r in read_csv(zf, "patch.csv")}
        read, guess, lost = rows["Read Spot"], rows["Guess Spot"], rows["Lost Spot"]
        assert read["position"] == "confirmed"
        assert read["position_name"] == "Front truss"
        assert (read["x"], read["y"], read["z"]) == ("-2.000", "5.000", "0.000")
        assert (read["mode"], read["channels"], read["universe"], read["address"]) == ("10ch", "10", "1", "1")
        # Maker and model as a console lists them; the repeated "Test" is said once.
        assert read["type"] == "Readiness Test spot"
        assert (read["manufacturer"], read["model"]) == ("Readiness Test", "Test spot")
        assert read["groups"] == "Spots"
        assert read["rig_fixture_id"] == str(made[0].id)
        assert guess["position"] == "guessed"
        assert guess["position_name"]  # a guess from where it stands
        # Never placed: no place name, no 0,0,0 that would read as a real place.
        assert lost["position"] == "none"
        assert (lost["position_name"], lost["x"], lost["y"], lost["z"]) == ("", "", "", "")
        assert (lost["universe"], lost["address"], lost["groups"]) == ("2", "101", "")

        readme = zf.read("README.txt").decode("utf-8")
        assert "1 fixture(s) stand where a layout guessed" in readme
        assert f"Fixture ids: {guess['fixture_id']}" in readme
        assert "1 fixture(s) have no position at all" in readme
        groups = read_csv(zf, "groups.csv")
        assert groups == [{"group": "Spots", "fixture_ids": f"{read['fixture_id']} {guess['fixture_id']}"}]

    @pytest.mark.asyncio
    async def test_a_writer_that_fails_leaves_its_file_out_and_says_why(
        self, client: AsyncClient, db_session, monkeypatch,
    ):
        rig, _ = await self.rig(db_session)

        def broken(*args, **kwargs):
            raise RuntimeError("no MVR today")

        # Both copies, so the readiness report in the pack agrees with the pack.
        monkeypatch.setattr(handoff_pack, "mvr_bytes", broken)
        monkeypatch.setattr(readiness_service, "mvr_bytes", broken)

        zf = await pack(client, rig.id)

        names = set(zf.namelist())
        assert "Hand_Rig.mvr" not in names
        assert {"README.txt", "patch.csv", "groups.csv", "readiness.md", "Hand_Rig_ma2.xml"} <= names
        readme = zf.read("README.txt").decode("utf-8")
        assert "MISSING FILES" in readme
        assert "Hand_Rig.mvr: the writer stopped with an error: RuntimeError: no MVR today" in readme
        assert "FAIL" in readme and "MVR export" in readme
        report = zf.read("readiness.md").decode("utf-8")
        assert "## Missing from this pack" in report
        assert "- Hand_Rig.mvr: the writer stopped with an error" in report
        assert report.index("## Fail: MVR export") < report.index("## OK:")

    @pytest.mark.asyncio
    async def test_no_fail_says_so(self, client: AsyncClient, db_session):
        rig, _ = await self.rig(db_session)

        zf = await pack(client, rig.id)

        assert "No check fails." in zf.read("README.txt").decode("utf-8")
        assert "MISSING FILES" not in zf.read("README.txt").decode("utf-8")


def _answers(*steps):
    """(key, title, result, note) per step, as a walk saves them."""
    return {key: {"function": key.split("_")[0], "title": title, "result": result, "note": note}
            for key, title, result, note in steps}


PASSED = _answers(("intensity_full", "Intensity: full", "pass", None), ("colour_red", "Colour: Red", "pass", None))


class TestTheFunctionWalk:
    """Each fixture's last function walk travels in README.txt, function-walk.md,
    function-walk.csv and the patch sheet; read only, from rigs.function_walks."""

    async def rig(self, db, walks=None):
        rig, made = await make_rig(db, [
            {"name": "Spot A", "x": -2.0},
            {"name": "Spot B", "x": 0.0},
            {"name": "Spot C", "x": 2.0},
        ], name="Walk Rig")
        if walks:
            rig.function_walks = {
                str(made[i].id): fw.fixture_record(
                    "walk-1", made[i].name, patch_signature(made[i].universe, made[i].dmx_address, made[i].mode_id),
                    answers)
                for i, answers in walks.items()
            }
        await db.flush()
        return rig, made

    async def files(self, client, rig_id):
        zf = await pack(client, rig_id)
        ids = {r["name"]: r["fixture_id"] for r in read_csv(zf, "patch.csv")}
        return (zf, ids, zf.read("README.txt").decode("utf-8"), zf.read("function-walk.md").decode("utf-8"),
                read_csv(zf, "function-walk.csv"), zf.read("patch-sheet.html").decode("utf-8"))

    @pytest.mark.asyncio
    async def test_a_rig_never_walked_says_so_in_one_line(self, client: AsyncClient, db_session):
        rig, _ = await self.rig(db_session)

        zf, ids, readme, md, rows, html = await self.files(client, rig.id)

        assert "FUNCTION WALK\n  No function walk was done on this rig.\n" in readme
        assert "function-walk.md" in readme and "MISSING FILES" not in readme
        assert "**No function walk was done on this rig.**" in md and "- " not in md
        assert header(zf, "function-walk.csv") == handoff_pack.WALK_COLUMNS
        assert [(r["name"], r["result"], r["stale"], r["step_result"]) for r in rows] == [
            ("Spot A", "not walked", "", "not walked"), ("Spot B", "not walked", "", "not walked"),
            ("Spot C", "not walked", "", "not walked")]
        assert "<h2>Function walk</h2>" in html
        assert "<p data-walk-summary><b>No function walk was done on this rig.</b></p>" in html
        assert "data-walk-fixture" not in html

    @pytest.mark.asyncio
    async def test_all_passed(self, client: AsyncClient, db_session):
        rig, _ = await self.rig(db_session, {0: PASSED, 1: PASSED, 2: PASSED})

        zf, ids, readme, md, rows, html = await self.files(client, rig.id)

        line = "Walked 3 of 3, 0 failed, 0 no response, 0 not walked."
        assert f"FUNCTION WALK\n  {line}\n" in readme and "Failed, no response or stale" not in readme
        assert f"**{line}**" in md
        assert f"- {ids['Spot B']} Spot B: PASS. Walked on universe 1 address 11, mode 10ch at " in md
        assert "STALE: " not in md
        b =[r for r in rows if r["name"] == "Spot B"]
        assert [(r["step"], r["step_result"]) for r in b] == [("Intensity: full", "pass"), ("Colour: Red", "pass")]
        assert {(r["fixture_id"], r["result"], r["stale"], r["universe"], r["address"], r["walked_on_universe"],
                 r["walked_on_address"], r["walked_in_mode"]) for r in b} == {
            (ids["Spot B"], "pass", "no", "1", "11", "1", "11", "10ch")}
        assert b[0]["walked_at"]
        assert f"<p data-walk-summary><b>{line}</b></p>" in html
        assert html.count('data-walk-outcome="pass" data-walk-stale="no"') == 3

    @pytest.mark.asyncio
    async def test_a_failed_fixture_names_what_failed_with_its_notes(self, client: AsyncClient, db_session):
        failed = _answers(("intensity_full", "Intensity: full", "pass", None),
                          ("colour_red", "Colour: Red", "fail", "came up\ngreen <b>"),
                          ("tilt", "Tilt", "fail", None))
        skipped = _answers(("intensity_full", "Intensity: full", "pass", None),
                           ("colour_red", "Colour: Red", "skip", "no time"))
        rig, _ = await self.rig(db_session, {0: failed, 1: skipped})

        zf, ids, readme, md, rows, html = await self.files(client, rig.id)

        line = "Walked 2 of 3, 1 failed, 0 no response, 1 not walked."
        a = f"{ids['Spot A']} Spot A: FAIL: Colour: Red (came up green <b>), Tilt. Walked on universe 1 address 1"
        assert f"  {line}\n  Failed, no response or stale:\n  - {a}" in readme
        assert f"- {a}" in md
        assert f"- {ids['Spot B']} Spot B: PASS (1 step(s) skipped)." in md
        assert f"- {ids['Spot C']} Spot C: NOT WALKED" in md
        red = next(r for r in rows if r["name"] == "Spot A" and r["step"] == "Colour: Red")
        assert (red["result"], red["step_result"], red["note"]) == ("fail", "fail", "came up\ngreen <b>")
        # The operator's note cannot break or script the sheet.
        assert "came up green &lt;b&gt;" in html and "green <b>" not in html
        assert 'data-walk-outcome="fail" data-walk-stale="no"' in html
        assert 'data-walk-outcome="not walked"' in html
        # Readiness, in the same pack, warns about the same fixture.
        assert "## Warn: Function walk" in zf.read("readiness.md").decode("utf-8")

    @pytest.mark.asyncio
    async def test_a_walk_from_before_a_re_patch_is_marked_stale_and_does_not_count(
        self, client: AsyncClient, db_session,
    ):
        failed = _answers(("colour_red", "Colour: Red", "fail", "came up green"))
        rig, made = await self.rig(db_session, {0: PASSED, 1: failed})
        made[1].dmx_address = 201  # re-addressed after the walk
        await db_session.flush()
        report = (await client.get(f"/api/rigs/{rig.id}/readiness")).json()

        zf, ids, readme, md, rows, html = await self.files(client, rig.id)

        line = "Walked 1 of 3, 0 failed, 0 no response, 1 not walked, 1 stale (re-patched since the walk, walk again)."
        assert f"**{line}**" in md and f"  {line}\n" in readme
        stale = (f"{ids['Spot B']} Spot B: FAIL: Colour: Red (came up green). Walked on universe 1 address 11, "
                 "mode 10ch at ")
        assert f"- {stale}" in md and f"  - {stale}" in readme
        assert ("STALE: re-patched since the walk (now universe 1 address 201, mode 10ch); "
                "this result does not count, walk it again.") in md
        b = next(r for r in rows if r["name"] == "Spot B")
        assert (b["stale"], b["address"], b["walked_on_address"]) == ("yes", "201", "11")
        assert 'data-walk-outcome="fail" data-walk-stale="yes"' in html and "STALE: re-patched" in html
        # The same rule as readiness: the stale failure is not a warning there.
        check = next(c for c in report["checks"] if c["id"] == "function_walk")
        assert check["status"] == "ok" and "1 fixture" in check["message"]

    @pytest.mark.asyncio
    async def test_a_light_that_did_not_respond_is_its_own_status_everywhere(self, client: AsyncClient, db_session):
        gone = _answers(("intensity_full", "Intensity: full", "no_response", "no DMX light on the unit"))
        failed = _answers(("colour_red", "Colour: Red", "fail", None))
        # A record saved before no response existed: no "no_response" key, no such step. It still loads.
        rig, made = await self.rig(db_session, {0: gone, 1: failed, 2: PASSED})
        old = {k: dict(v) for k, v in rig.function_walks.items()}
        for record in old.values():
            record.pop("no_response", None)
        rig.function_walks = old
        await db_session.flush()

        zf, ids, readme, md, rows, html = await self.files(client, rig.id)

        line = "Walked 3 of 3, 1 failed, 1 no response, 0 not walked."
        assert f"  {line}\n  Failed, no response or stale:\n" in readme and f"**{line}**" in md
        a = (f"{ids['Spot A']} Spot A: NO RESPONSE: the light did not respond at all; find its address, "
             "then check its DMX mode (no DMX light on the unit). Walked on universe 1 address 1")
        assert f"  - {a}" in readme and f"- {a}" in md
        assert f"- {ids['Spot B']} Spot B: FAIL: Colour: Red." in md
        a_rows = [r for r in rows if r["name"] == "Spot A"]
        assert [(r["result"], r["step"], r["step_result"], r["note"]) for r in a_rows] == [
            ("no response", "Intensity: full", "no response", "no DMX light on the unit")]
        assert 'data-walk-outcome="no response" data-walk-stale="no"' in html
        assert 'class="walk-no-response"' in html and '<span class="mark">NO RESPONSE' in html
        check = next(c for c in (await client.get(f"/api/rigs/{rig.id}/readiness")).json()["checks"]
                     if c["id"] == "function_walk")
        assert check["status"] == "warn" and set(check["fixture_ids"]) == {made[0].id, made[1].id}
        assert "did not respond at all" in check["message"] and "Spot A" in check["message"]
        assert "failed a function" in check["message"] and "Find address" in check["message"]

        # Re-patched since: no longer counted, marked STALE, readiness OK for it.
        made[0].dmx_address = 301
        await db_session.flush()
        zf, ids, readme, md, rows, html = await self.files(client, rig.id)
        assert "Walked 2 of 3, 1 failed, 0 no response, 0 not walked, 1 stale" in md
        assert 'data-walk-outcome="no response" data-walk-stale="yes"' in html
        check = next(c for c in (await client.get(f"/api/rigs/{rig.id}/readiness")).json()["checks"]
                     if c["id"] == "function_walk")
        assert check["fixture_ids"] == [made[1].id] and "did not respond" not in check["message"]

    @pytest.mark.asyncio
    async def test_a_stale_walk_in_another_mode_names_that_mode(self, client: AsyncClient, db_session):
        rig, made = await self.rig(db_session, {0: PASSED})
        old = made[0].mode_id
        record = dict(rig.function_walks[str(made[0].id)])
        other = FixtureMode(fixture_id=made[0].fixture_id, name="16ch extended", channel_count=16)
        db_session.add(other)
        await db_session.flush()
        record["signature"] = patch_signature(made[0].universe, made[0].dmx_address, other.id)
        rig.function_walks = {str(made[0].id): record}
        await db_session.flush()
        assert made[0].mode_id == old

        zf, ids, readme, md, rows, html = await self.files(client, rig.id)

        assert "Walked on universe 1 address 1, mode 16ch extended at " in md
        assert "(now universe 1 address 1, mode 10ch)" in md
        sheet = (await client.get(f"/api/rigs/{rig.id}/patch-sheet")).text
        assert "mode 16ch extended" in sheet

    @pytest.mark.asyncio
    async def test_unreadable_walk_results_leave_the_walk_files_out_and_say_why(
        self, client: AsyncClient, db_session, monkeypatch,
    ):
        rig, _ = await self.rig(db_session, {0: PASSED})

        def broken(*args, **kwargs):
            raise RuntimeError("no walk today")

        monkeypatch.setattr(handoff_pack.walk_report, "walk_summary", broken)

        zf = await pack(client, rig.id)

        names = set(zf.namelist())
        assert "function-walk.md" not in names and "function-walk.csv" not in names
        readme = zf.read("README.txt").decode("utf-8")
        assert "function-walk.csv: the function walk results could not be read: RuntimeError: no walk today" in readme
        assert "The function walk results could not be read (see MISSING FILES)." in readme
        assert "patch-sheet.html" in names

    @pytest.mark.asyncio
    async def test_building_it_changes_nothing(self, client: AsyncClient, db_session):
        rig, _ = await self.rig(db_session, {0: PASSED})
        before = await snapshot(db_session, rig.id)

        await pack(client, rig.id)

        assert await snapshot(db_session, rig.id) == before


@pytest.mark.asyncio
async def test_an_unknown_rig_is_404(client: AsyncClient, db_session):
    response = await client.get(PACK.format(987654))
    assert response.status_code == 404
