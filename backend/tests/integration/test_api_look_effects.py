"""
grandMA2 look library effects in the handoff pack
=================================================

GET /api/rigs/{id}/handoff-pack carries <rig>_ma2_look_effects.txt by default
and leaves it out with ?look_effects=false. The effects use no preset, so
?starter_presets=false keeps them. In the LIV subset import the five groups get
Effect 501 upward, never on a starter effect's number; Booth Wash (no DMX mode)
gets the looks with a dimmer part only. The mapping rules are in
tests/unit/test_console_export_look_effects.py.
"""

import pytest
from httpx import AsyncClient

from tests.integration.test_api_handoff_pack import pack
from tests.integration.test_api_readiness import imported_liv
from tests.integration.test_api_starter_cues import pack_with

NAME = "Readiness_LIV_ma2_look_effects.txt"
STARTER = "Readiness_LIV_ma2_starter_effects.txt"
PRESETS = "Readiness_LIV_ma2_starter_presets.txt"
CUES = "Readiness_LIV_ma2_starter_cues.txt"


def stored(text):
    return [int(line.split()[2]) for line in text.splitlines() if line.startswith("Store Effect ")]


@pytest.mark.asyncio
async def test_the_pack_holds_the_look_effects_for_the_liv_rig(client: AsyncClient, db_session):
    rig_id = await imported_liv(client)

    zf = await pack(client, rig_id)

    assert NAME in zf.namelist()
    text = zf.read(NAME).decode("utf-8")
    assert text.startswith("# Readiness LIV: grandMA2 look library effects")
    assert ('ClearAll\nGroup 1\nAttribute "Tilt"\nEffectForm "Sin"\nEffectLow -11.7\nEffectHigh 11.7\n'
            'EffectBPM 2\nEffectPhase 0\nEffectWidth 100\nStore Effect 501 /overwrite\n'
            'Label Effect 501 "Dance Floor Spots slow_breathe_deep"') in text
    numbers = stored(text)
    assert numbers and min(numbers) == 501 and max(numbers) <= 999
    assert not set(numbers) & set(stored(zf.read(STARTER).decode("utf-8")))
    # The fly-outs with a level dimmer are listed, not stored.
    assert "#   predrop_freeze: Its movement flies from one position to another" in text
    # Every dimmer line inside the flash limit, read off the text.
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line == 'Attribute "Dim"':
            bpm = float(lines[i + 4].split()[1])
            assert lines[i + 4].startswith("EffectBPM ") and bpm / 60.0 < 3.0
    assert "Preset" not in "\n".join(line for line in lines if not line.startswith("#"))
    readme = zf.read("README.txt").decode("utf-8")
    assert NAME in readme and "LEFT OUT" not in readme and "MISSING FILES" not in readme


@pytest.mark.asyncio
async def test_the_same_rig_gives_the_same_look_effects(client: AsyncClient, db_session):
    rig_id = await imported_liv(client)

    first = (await pack(client, rig_id)).read(NAME)
    second = (await pack(client, rig_id)).read(NAME)

    assert first == second


@pytest.mark.asyncio
async def test_look_effects_false_leaves_only_the_look_effects_out(client: AsyncClient, db_session):
    rig_id = await imported_liv(client)

    zf = await pack_with(client, rig_id, look_effects="false")

    assert NAME not in zf.namelist()
    assert {PRESETS, CUES, STARTER} <= set(zf.namelist())
    readme = zf.read("README.txt").decode("utf-8")
    assert NAME not in readme and "LEFT OUT" not in readme and "MISSING FILES" not in readme


@pytest.mark.asyncio
async def test_the_look_effects_do_not_need_the_starter_presets_or_effects(client: AsyncClient, db_session):
    rig_id = await imported_liv(client)

    zf = await pack_with(client, rig_id, starter_presets="false", starter_effects="false")

    assert STARTER not in zf.namelist() and PRESETS not in zf.namelist()
    assert NAME in zf.namelist()
