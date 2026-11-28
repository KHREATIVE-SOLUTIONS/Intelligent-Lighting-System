"""
grandMA2 starter effects in the handoff pack
============================================

GET /api/rigs/{id}/handoff-pack carries <rig>_ma2_starter_effects.txt by
default and leaves it out with ?starter_effects=false. The effects use no
preset, so ?starter_presets=false keeps them. In the LIV subset import the
five groups are on Effect 101 to 115; the four groups on the demo GDTF modes
(pan and tilt) get all three effects, and Booth Wash (fixtures 130 and 131, no
DMX mode) gets a dimmer wave only. The numbering and attribute rules are in
tests/unit/test_console_export_starter_effects.py.
"""

import pytest
from httpx import AsyncClient

from tests.integration.test_api_handoff_pack import pack
from tests.integration.test_api_readiness import imported_liv
from tests.integration.test_api_starter_cues import pack_with

NAME = "Readiness_LIV_ma2_starter_effects.txt"
PRESETS = "Readiness_LIV_ma2_starter_presets.txt"
CUES = "Readiness_LIV_ma2_starter_cues.txt"


@pytest.mark.asyncio
async def test_the_pack_holds_the_starter_effects_for_the_liv_rig(client: AsyncClient, db_session):
    rig_id = await imported_liv(client)

    zf = await pack(client, rig_id)

    assert NAME in zf.namelist()
    text = zf.read(NAME).decode("utf-8")
    assert text.startswith("# Readiness LIV: grandMA2 starter effects")
    assert ('ClearAll\nGroup 1\nAttribute "Dim"\nEffectForm "Sin"\nEffectLow 0\nEffectHigh 100\nEffectBPM 32\n'
            'EffectPhase 0 Thru 360\nEffectWidth 100\nStore Effect 101 /overwrite\n'
            'Label Effect 101 "Dance Floor Spots Dimmer Wave"') in text
    assert 'Store Effect 102 /overwrite\nLabel Effect 102 "Dance Floor Spots Circle"' in text
    assert 'Store Effect 103 /overwrite\nLabel Effect 103 "Dance Floor Spots Tilt Wave"' in text
    stored = [int(line.split()[2]) for line in text.splitlines() if line.startswith("Store Effect ")]
    assert stored == list(range(101, 114))
    # Booth Wash: no DMX mode. A dimmer is assumed; it is not taken for a moving head.
    assert "#   fixture 130 + 131: no DMX mode is set, so its channels are not known; a dimmer is assumed" in text
    header = text.split("\nClearAll\n", 1)[0]
    assert ("#   Effect 114 Booth Wash Circle: not stored. "
            "No fixture in the group is known to have pan and tilt channels.") in header
    assert "#   Effect 115 Booth Wash Tilt Wave: not stored." in header
    # Effects refer to no preset and sit on no executor or sequence.
    assert "Preset" not in "\n".join(line for line in text.splitlines() if not line.startswith("#"))
    assert "Executor" not in text.replace("No effect is put on an executor", "")
    readme = zf.read("README.txt").decode("utf-8")
    assert NAME in readme and "LEFT OUT" not in readme


@pytest.mark.asyncio
async def test_the_same_rig_gives_the_same_effects(client: AsyncClient, db_session):
    rig_id = await imported_liv(client)

    first = (await pack(client, rig_id)).read(NAME)
    second = (await pack(client, rig_id)).read(NAME)

    assert first == second


@pytest.mark.asyncio
async def test_starter_effects_false_leaves_only_the_effects_out(client: AsyncClient, db_session):
    rig_id = await imported_liv(client)

    zf = await pack_with(client, rig_id, starter_effects="false")

    assert NAME not in zf.namelist()
    assert PRESETS in zf.namelist() and CUES in zf.namelist()
    readme = zf.read("README.txt").decode("utf-8")
    assert NAME not in readme and "LEFT OUT" not in readme and "MISSING FILES" not in readme


@pytest.mark.asyncio
async def test_the_effects_do_not_need_the_starter_presets(client: AsyncClient, db_session):
    rig_id = await imported_liv(client)

    zf = await pack_with(client, rig_id, starter_presets="false")

    assert PRESETS not in zf.namelist() and CUES not in zf.namelist()
    assert NAME in zf.namelist()
    readme = zf.read("README.txt").decode("utf-8")
    assert NAME in readme
    assert NAME not in readme.split("LEFT OUT", 1)[1]
