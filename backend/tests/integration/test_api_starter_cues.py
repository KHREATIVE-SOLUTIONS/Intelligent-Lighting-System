"""
grandMA2 starter cue lists in the handoff pack
==============================================

GET /api/rigs/{id}/handoff-pack carries <rig>_ma2_starter_cues.txt by default,
leaves it out with ?starter_cues=false, and leaves it out with
?starter_presets=false too (its cues point at those presets), saying so in
README.txt. In the LIV subset import the five groups are on Sequence and
Executor 101 to 110; Booth Wash (fixtures 130 and 131, no DMX mode) gets a
dimmer cue list and no colour one. The numbering and preset rules are in
tests/unit/test_console_export_starter_cues.py.
"""

import io
import zipfile

import pytest
from httpx import AsyncClient

from tests.integration.test_api_handoff_pack import PACK, pack
from tests.integration.test_api_readiness import imported_liv

NAME = "Readiness_LIV_ma2_starter_cues.txt"
PRESETS = "Readiness_LIV_ma2_starter_presets.txt"


async def pack_with(client: AsyncClient, rig_id: int, **params) -> zipfile.ZipFile:
    response = await client.get(PACK.format(rig_id), params=params)
    assert response.status_code == 200, response.text
    return zipfile.ZipFile(io.BytesIO(response.content))


@pytest.mark.asyncio
async def test_the_pack_holds_the_starter_cues_for_the_liv_rig(client: AsyncClient, db_session):
    rig_id = await imported_liv(client)

    zf = await pack(client, rig_id)

    assert NAME in zf.namelist() and PRESETS in zf.namelist()
    text = zf.read(NAME).decode("utf-8")
    assert text.startswith("# Readiness LIV: grandMA2 starter cue lists")
    assert ("ClearAll\nGroup 1\nAt Preset 4.3\nStore Sequence 101 Cue 1 /overwrite\n"
            'Label Sequence 101 Cue 1 "Red"') in text
    assert 'Label Sequence 101 "Dance Floor Spots Colour"\nAssign Sequence 101 At Executor 1.101' in text
    assert 'Label Sequence 102 "Dance Floor Spots Dimmer"\nAssign Sequence 102 At Executor 1.102' in text
    # Booth Wash: no DMX mode, so no colour cue list, but a dimmer one (a dimmer is assumed).
    assert ("# Sequence 109 Booth Wash Colour, Executor 1.109, Group 5: not stored. "
            "No fixture in the group is in any colour preset.") in text
    assert "#   fixture 130 + 131 left out: no DMX mode is set" in text
    assert "Store Sequence 109 " not in text
    header = text.split("\nClearAll\n", 1)[0]
    assert "#   Sequence 109 Booth Wash Colour: not stored. No fixture in the group is in any colour preset." in header
    assert "Assign Sequence 110 At Executor 1.110" in text
    # Every preset a cue uses is one the presets file stores.
    presets = zf.read(PRESETS).decode("utf-8")
    used = {line[len("At Preset "):] for line in text.splitlines() if line.startswith("At Preset ")}
    assert used and all(f"Store Preset {p}\n" in presets for p in used)
    readme = zf.read("README.txt").decode("utf-8")
    assert NAME in readme and "LEFT OUT" not in readme


@pytest.mark.asyncio
async def test_the_same_rig_gives_the_same_cues(client: AsyncClient, db_session):
    rig_id = await imported_liv(client)

    first = (await pack(client, rig_id)).read(NAME)
    second = (await pack(client, rig_id)).read(NAME)

    assert first == second


@pytest.mark.asyncio
async def test_starter_cues_false_leaves_only_the_cues_out(client: AsyncClient, db_session):
    rig_id = await imported_liv(client)

    zf = await pack_with(client, rig_id, starter_cues="false")

    assert NAME not in zf.namelist()
    assert PRESETS in zf.namelist()
    readme = zf.read("README.txt").decode("utf-8")
    assert NAME not in readme and "LEFT OUT" not in readme


@pytest.mark.asyncio
async def test_starter_presets_false_leaves_both_out_and_says_why(client: AsyncClient, db_session):
    rig_id = await imported_liv(client)

    zf = await pack_with(client, rig_id, starter_presets="false")

    assert NAME not in zf.namelist() and PRESETS not in zf.namelist()
    assert "Readiness_LIV_ma2_script.txt" in zf.namelist()
    readme = zf.read("README.txt").decode("utf-8")
    assert "LEFT OUT" in readme
    assert f"{NAME}: its cue lists use the starter presets, which were turned off for this pack." in readme
    # Turned off on purpose is not a failure: nothing is listed as missing.
    assert "MISSING FILES" not in readme
    assert "Missing from this pack" not in zf.read("readiness.md").decode("utf-8")


@pytest.mark.asyncio
async def test_both_false_says_nothing_about_the_cues(client: AsyncClient, db_session):
    rig_id = await imported_liv(client)

    zf = await pack_with(client, rig_id, starter_presets="false", starter_cues="false")

    assert NAME not in zf.namelist() and PRESETS not in zf.namelist()
    readme = zf.read("README.txt").decode("utf-8")
    assert NAME not in readme and "LEFT OUT" not in readme
