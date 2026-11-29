"""
Readiness: Art-Net universes
============================

GET /api/rigs/{id}/readiness adds an "Art-Net universes" warning when the
output target node, as the last Art-Net scan heard it, does not output a
universe the rig is patched on, and nothing when the answer is ok or
unknown. It never scans: any ArtPoll here fails the test.
"""

import pytest
from httpx import AsyncClient

from app.main import app
from app.services.dmx import artnet_discovery as disco
from tests.integration.test_api_readiness import CHECK_IDS, get, make_rig
from tests.unit.test_universe_check import node
from tests.unit.test_artnet_discovery import StubController


@pytest.fixture
def no_scan(monkeypatch):
    def refuse(*args, **kwargs):  # pragma: no cover - only runs on a bug
        raise AssertionError("readiness must never scan the network")

    monkeypatch.setattr(disco, "discover_nodes", refuse)


def target(monkeypatch, ip, nodes):
    """Output goes to ``ip``; the last scan heard ``nodes`` (None: no scan yet)."""
    monkeypatch.setattr(app.state, "dmx_controller", StubController(ip=ip), raising=False)
    scan = None if nodes is None else {"nodes": nodes, "at": 1.0}
    monkeypatch.setattr(app.state, "artnet_last_scan", scan, raising=False)


@pytest.mark.asyncio
async def test_a_universe_the_node_does_not_output_warns(client: AsyncClient, db_session, monkeypatch, no_scan):
    rig, made = await make_rig(db_session, [
        {"universe": 0, "dmx_address": 1},
        {"universe": 1, "dmx_address": 1},
        # Switched off: the engine does not drive it, so universe 5 is not checked.
        {"universe": 5, "dmx_address": 1, "is_active": False},
    ])
    target(monkeypatch, "2.0.0.50", [node(ip="2.0.0.50", sw_out=(1, 2), short="DOCK")])

    body, checks = await get(client, rig.id)

    assert [c["id"] for c in body["checks"]] == CHECK_IDS + ["universes"]
    check = checks["universes"]
    assert check["status"] == "warn" and check["title"] == "Art-Net universes"
    assert "DOCK does not output universe 0" in check["message"]
    assert "Probably off by one" in check["message"]
    assert "counted from 0" in check["message"]
    assert "universe 5" not in check["message"]
    # Names the fixtures that stay dark: the one on universe 0, not the switched-off one.
    assert check["fixture_ids"] == [made[0].id] and check["fixture_count"] == 1
    assert body["counts"]["warn"] >= 1 and sum(body["counts"].values()) == len(CHECK_IDS) + 1
    assert body["status"] in ("warn", "fail")


@pytest.mark.asyncio
@pytest.mark.parametrize("ip,nodes", [
    ("2.0.0.50", [node(ip="2.0.0.50", sw_out=(0, 1))]),   # ok
    ("255.255.255.255", [node(ip="2.0.0.50")]),            # broadcast: unknown
    ("2.0.0.50", None),                                    # no scan yet: unknown
    ("2.0.0.50", [node(ip="2.0.0.77")]),                   # no reply: unknown
])
async def test_ok_and_unknown_add_nothing(client: AsyncClient, db_session, monkeypatch, no_scan, ip, nodes):
    rig, _ = await make_rig(db_session, [{"universe": 0, "dmx_address": 1}, {"universe": 1, "dmx_address": 1}])
    target(monkeypatch, ip, nodes)

    body, checks = await get(client, rig.id)

    assert "universes" not in checks
    assert [c["id"] for c in body["checks"]] == CHECK_IDS


@pytest.mark.asyncio
async def test_without_a_dmx_controller_nothing_is_added(client: AsyncClient, db_session, monkeypatch, no_scan):
    rig, _ = await make_rig(db_session, [{"universe": 0, "dmx_address": 1}])
    monkeypatch.setattr(app.state, "dmx_controller", None, raising=False)
    monkeypatch.setattr(app.state, "artnet_last_scan", None, raising=False)

    body, checks = await get(client, rig.id)

    assert "universes" not in checks
