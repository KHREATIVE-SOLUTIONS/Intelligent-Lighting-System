"""
Universe check: the off-by-one fixes
====================================

POST /api/dmx/universe-check/shift-patch (dry run, the refusals, apply),
/undo-shift (the round trip, a stale token, a patch changed since) and
/offset-output (the mapping, the check turning ok, the saved file, input
checks). Every test runs against a real DMXController whose socket is a
recorder and whose transmitter is never started, so any packet an endpoint
sent would be caught: none may be.
"""

import json
from types import SimpleNamespace

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.main import app
from app.models.fixture import ChannelType, FixtureChannel
from app.models.rig import RigFixture
from app.services.dmx import artnet_discovery as disco
from app.services.dmx import artnet_target
from app.services.dmx.dmx_controller import DMXController
from app.services.rig.rig_loader import build_manager_for_rig_id
from tests.integration.test_api_readiness import make_rig, profile
from tests.integration.test_output_stage_wire import Recorder
from tests.unit.test_universe_check import node

NODE_IP = "2.0.0.50"
SHIFT = "/api/dmx/universe-check/shift-patch"
UNDO = "/api/dmx/universe-check/undo-shift"
OFFSET = "/api/dmx/universe-check/offset-output"


@pytest.fixture
def stage(monkeypatch):
    """A controller aimed at the node, a scan that heard it, and app.state put back afterwards."""
    controller = DMXController()
    controller.config = controller.config.model_copy(update={"ip_address": NODE_IP, "broadcast": False})
    controller.socket = Recorder()
    controller.is_connected = True        # no thread: nothing transmits unless a test steps it
    for name, value in {
        "dmx_controller": controller, "effects_engine": None, "fixture_manager": None,
        "live_rig": None, "dmx_output_held": False, "live_rig_version": 0,
        "universe_shift_undo": None,
        "artnet_last_scan": {"nodes": [node(ip=NODE_IP, sw_out=(1, 2), short="DOCK")], "at": 1.0},
    }.items():
        monkeypatch.setattr(app.state, name, value, raising=False)

    def refuse(*args, **kwargs):  # pragma: no cover - only runs on a bug
        raise AssertionError("the fixes must never scan")

    monkeypatch.setattr(disco, "discover_nodes", refuse)
    return controller


async def drivable_profile(db, channels=4):
    fixture, mode = await profile(db, channels=channels, model=f"Shift Par {channels}")
    db.add_all([
        FixtureChannel(mode_id=mode.id, channel_number=n + 1, channel_type=ChannelType.DIMMER, name=f"Dim {n + 1}")
        for n in range(channels)
    ])
    await db.flush()
    return fixture, mode


async def live_rig(db, rows):
    """A rig in the database, put on stage as Activate would."""
    prof = await drivable_profile(db)
    rig, made = await make_rig(db, [{"profile": prof, **r} for r in rows], name="Venue rig")
    rig.is_active = True
    # Plain ids: the endpoints commit, which expires the ORM objects.
    rig_ref = SimpleNamespace(id=rig.id, name=rig.name)
    refs = [SimpleNamespace(id=rf.id) for rf in made]
    await db.commit()
    app.state.fixture_manager = await build_manager_for_rig_id(db, rig_ref.id)
    app.state.live_rig = {"id": rig_ref.id, "name": rig_ref.name, "demo": False, "fixtures": len(refs)}
    return rig_ref, refs


async def universes(db, made):
    db.expire_all()
    ids = [rf.id for rf in made]
    rows = (await db.execute(select(RigFixture).where(RigFixture.id.in_(ids)))).scalars().all()
    by = {rf.id: rf.universe for rf in rows}
    return [by[i] for i in ids]


def nothing_sent(controller):
    assert controller.socket.packets == [], "an endpoint put DMX on the wire"
    assert controller.universes == {}, "an endpoint wrote a DMX buffer"


TWO_ON_0_AND_1 = [{"universe": 0, "dmx_address": 1}, {"universe": 0, "dmx_address": 5},
                  {"universe": 1, "dmx_address": 1}]


# ---------------------------------------------------------------------------
# Shift patch
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_dry_run_lists_every_move_and_changes_nothing(client: AsyncClient, db_session, stage):
    rig, made = await live_rig(db_session, TWO_ON_0_AND_1)
    check = (await client.get("/api/dmx/universe-check")).json()
    assert check["status"] == "mismatch" and check["off_by_one"]["shift"] == 1

    res = await client.post(SHIFT, json={"shift": 1, "dry_run": True})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True and body["problems"] == [] and body["dry_run"] is True
    assert [(m["id"], m["old_universe"], m["new_universe"], m["problem"]) for m in body["moves"]] == [
        (made[0].id, 0, 1, None), (made[1].id, 0, 1, None), (made[2].id, 1, 2, None),
    ]
    assert body["moves"][1]["dmx_address"] == 5, "addresses are kept"
    assert await universes(db_session, made) == [0, 0, 1]
    assert "undo_token" not in body
    nothing_sent(stage)


@pytest.mark.asyncio
async def test_a_shift_below_universe_0_is_refused(client: AsyncClient, db_session, stage):
    _, made = await live_rig(db_session, TWO_ON_0_AND_1)

    dry = (await client.post(SHIFT, json={"shift": -1, "dry_run": True})).json()
    assert dry["ok"] is False
    assert {m["problem"] for m in dry["moves"] if m["old_universe"] == 0} == {"below_minimum"}
    assert "there is no universe -1" in dry["problems"][0]

    res = await client.post(SHIFT, json={"shift": -1, "dry_run": False})
    assert res.status_code == 409 and "not shifted" in res.json()["detail"]
    assert await universes(db_session, made) == [0, 0, 1]
    nothing_sent(stage)


@pytest.mark.asyncio
async def test_a_shift_onto_a_switched_off_fixture_is_a_collision(client: AsyncClient, db_session, stage):
    _, made = await live_rig(db_session, [
        {"universe": 0, "dmx_address": 1},
        # Switched off, so it stays on universe 1, over channels 3-6.
        {"universe": 1, "dmx_address": 3, "is_active": False, "name": "Spare"},
    ])

    dry = (await client.post(SHIFT, json={"shift": 1, "dry_run": True})).json()
    assert [m["id"] for m in dry["moves"]] == [made[0].id], "the switched-off fixture does not move"
    assert dry["moves"][0]["problem"] == "collision"
    assert "over Spare (3-6)" in dry["problems"][0]

    res = await client.post(SHIFT, json={"shift": 1, "dry_run": False})
    assert res.status_code == 409
    assert await universes(db_session, made) == [0, 1]


@pytest.mark.asyncio
async def test_apply_then_undo_round_trip(client: AsyncClient, db_session, stage):
    rig, made = await live_rig(db_session, TWO_ON_0_AND_1)
    version_before = app.state.live_rig_version

    res = await client.post(SHIFT, json={"shift": 1, "dry_run": False})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["applied"] is True and body["undo_token"]
    assert await universes(db_session, made) == [1, 1, 2]
    assert body["check"]["status"] == "ok", "the node outputs 1 and 2, where the rig now is"
    # On stage through the Activate path: a new rig version, the live patch moved.
    assert body["live_rig_version"] != version_before
    assert sorted({f.universe for f in app.state.fixture_manager.fixtures.values()}) == [1, 2]
    assert app.state.live_rig["id"] == rig.id
    nothing_sent(stage)

    undo = await client.post(UNDO, json={"token": body["undo_token"]})
    assert undo.status_code == 200, undo.text
    assert await universes(db_session, made) == [0, 0, 1]
    assert undo.json()["check"]["status"] == "mismatch"
    assert sorted({f.universe for f in app.state.fixture_manager.fixtures.values()}) == [0, 1]
    nothing_sent(stage)

    again = await client.post(UNDO, json={"token": body["undo_token"]})
    assert again.status_code == 409, "an undo is used once"


@pytest.mark.asyncio
async def test_only_the_last_shift_can_be_undone(client: AsyncClient, db_session, stage):
    _, made = await live_rig(db_session, TWO_ON_0_AND_1)
    first = (await client.post(SHIFT, json={"shift": 1, "dry_run": False})).json()["undo_token"]
    second = (await client.post(SHIFT, json={"shift": -1, "dry_run": False})).json()["undo_token"]
    assert await universes(db_session, made) == [0, 0, 1]

    assert (await client.post(UNDO, json={"token": first})).status_code == 409
    assert (await client.post(UNDO, json={"token": "made-up"})).status_code == 409
    assert (await client.post(UNDO, json={"token": second})).status_code == 200
    assert await universes(db_session, made) == [1, 1, 2]


@pytest.mark.asyncio
async def test_undo_is_refused_after_a_later_patch_change(client: AsyncClient, db_session, stage):
    rig, made = await live_rig(db_session, TWO_ON_0_AND_1)
    token = (await client.post(SHIFT, json={"shift": 1, "dry_run": False})).json()["undo_token"]

    # The operator moves one fixture's address afterwards, through the rig editor.
    edit = await client.put(f"/api/rigs/{rig.id}/fixtures/{made[1].id}", json={"dmx_address": 9})
    assert edit.status_code == 200, edit.text

    res = await client.post(UNDO, json={"token": token})
    assert res.status_code == 409 and "changed since" in res.json()["detail"]
    assert await universes(db_session, made) == [1, 1, 2]


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [
    {"shift": 2, "dry_run": True}, {"shift": 0, "dry_run": True}, {"shift": -1.0, "dry_run": True},
    {"shift": True, "dry_run": True}, {"shift": "1", "dry_run": True}, {"dry_run": True},
])
async def test_shift_patch_takes_only_plus_or_minus_one(client: AsyncClient, db_session, stage, payload):
    _, made = await live_rig(db_session, TWO_ON_0_AND_1)
    res = await client.post(SHIFT, json=payload)
    assert res.status_code == 422, res.text
    assert await universes(db_session, made) == [0, 0, 1]


@pytest.mark.asyncio
async def test_the_demo_rig_cannot_be_shifted(client: AsyncClient, db_session, stage):
    app.state.live_rig = {"id": None, "name": "Demo", "demo": True, "fixtures": 8}
    res = await client.post(SHIFT, json={"shift": 1, "dry_run": True})
    assert res.status_code == 409 and "demo rig" in res.json()["detail"]


# ---------------------------------------------------------------------------
# Offset output
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_offset_output_maps_the_universes_and_the_check_turns_ok(client: AsyncClient, db_session, stage):
    _, made = await live_rig(db_session, TWO_ON_0_AND_1)
    stage.is_connected = False            # not live: the config changes at once

    res = await client.post(OFFSET, json={"shift": 1})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["universe_offset"] == 1 and body["previous_offset"] == 0
    assert stage.config.universe_offset == 1
    assert body["check"]["status"] == "ok" and body["check"]["universe_offset"] == 1
    assert {r["universe"]: r["art_net"] for r in body["check"]["universes"]}[0] == "0:0:1"
    assert await universes(db_session, made) == [0, 0, 1], "the patch is kept"
    nothing_sent(stage)

    # Saved with the remembered target, so a restart keeps it.
    assert body["remembered"] is True
    saved, warning = artnet_target.load(artnet_target.memory_for(app.state).data_dir)
    assert warning is None and saved.ip == NODE_IP and saved.universe_offset == 1

    # The GET agrees, and the wire does too: app universe 0 goes out on Port-Address 1.
    assert (await client.get("/api/dmx/universe-check")).json()["status"] == "ok"
    stage.is_connected = True
    stage.write_universe(0, [0] * 512)
    stage._transmit_frame(0.0)
    assert [u for u, _ in stage.socket.packets] == [1]


@pytest.mark.asyncio
async def test_offset_output_can_be_set_back_to_zero(client: AsyncClient, db_session, stage):
    await live_rig(db_session, TWO_ON_0_AND_1)
    stage.is_connected = False
    await client.post(OFFSET, json={"shift": 1})
    res = await client.post(OFFSET, json={"offset": 0})
    assert res.status_code == 200 and stage.config.universe_offset == 0
    assert res.json()["check"]["status"] == "mismatch"


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [
    {"shift": 2}, {"shift": 0}, {"shift": True}, {"offset": 17}, {"offset": -17}, {"offset": 1.5},
    {}, {"shift": 1, "offset": 1},
])
async def test_offset_output_validates_its_input(client: AsyncClient, db_session, stage, payload):
    await live_rig(db_session, TWO_ON_0_AND_1)
    res = await client.post(OFFSET, json=payload)
    assert res.status_code == 422, res.text
    assert stage.config.universe_offset == 0 and stage.universe_offset == 0
    nothing_sent(stage)


@pytest.mark.asyncio
async def test_an_offset_that_would_put_universe_0_below_0_is_refused(client: AsyncClient, db_session, stage):
    await live_rig(db_session, TWO_ON_0_AND_1)
    res = await client.post(OFFSET, json={"shift": -1})
    assert res.status_code == 409 and "below Art-Net 0:0:0" in res.json()["detail"]
    assert stage.universe_offset == 0


@pytest.mark.asyncio
async def test_offset_output_while_live_waits_for_the_transmitter(client: AsyncClient, db_session, stage):
    """Live, the endpoint only asks; the switch happens in the transmitter's next frame."""
    await live_rig(db_session, TWO_ON_0_AND_1)
    res = await client.post(OFFSET, json={"shift": 1})
    assert res.status_code == 200 and res.json()["switching"] is True
    assert stage.universe_offset == 1 and stage.config.universe_offset == 0
    nothing_sent(stage)


@pytest.mark.asyncio
async def test_rebuilding_the_target_keeps_the_offset_and_forget_resets_it(client: AsyncClient, db_session, stage):
    await live_rig(db_session, TWO_ON_0_AND_1)
    stage.is_connected = False
    await client.post(OFFSET, json={"shift": 1})

    res = await client.post("/api/dmx/artnet/use-node", json={"ip": "2.0.0.60"})
    assert res.status_code == 200, res.text
    assert stage.config.universe_offset == 1, "changing node must not silently drop the offset"
    data_dir = artnet_target.memory_for(app.state).data_dir
    raw = json.loads(artnet_target.settings_path(data_dir).read_text())
    assert raw["ip"] == "2.0.0.60" and raw["universe_offset"] == 1

    res = await client.delete("/api/dmx/artnet/saved-target")
    assert res.status_code == 200
    assert stage.config.universe_offset == 0
