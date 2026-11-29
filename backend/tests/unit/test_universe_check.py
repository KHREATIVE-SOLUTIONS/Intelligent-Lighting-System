"""
Universe routing check
======================

The patch's universes against what the output target node outputs: the pure
compare (all ok, a missing universe, node-only universes, the off-by-one
hint, broadcast and no-reply unknowns, no patch) and GET /api/dmx/universe-check
with discovery faked. No real network: a scan is a fake, and the tests that
do not ask for one make any scan fail loudly.
"""

import pytest

from app.services.dmx import artnet_discovery as disco
from app.services.dmx import universe_check as uc
from tests.unit.test_artnet_discovery import StubController, _client, artpoll_reply


def node(ip="2.0.0.50", sw_out=(0, 1), net=0, sub=0, short="NODE", bind_index=1):
    """A parsed ArtPollReply from ``ip`` with one output port per ``sw_out`` value."""
    ports = len(sw_out)
    packet = artpoll_reply(
        ip=tuple(int(p) for p in ip.split(".")), net=net, sub=sub, short=short,
        num_ports=ports,
        port_types=tuple([0x80] * ports + [0] * (4 - ports)),
        good_output=tuple([0x80] * ports + [0] * (4 - ports)),
        sw_out=tuple(list(sw_out) + [0] * (4 - ports)),
        bind_index=bind_index,
    )
    parsed = disco.parse_artpoll_reply(packet, (ip, 6454))
    assert parsed is not None
    return parsed


def compare(patched, nodes, target="2.0.0.50", net=0, subnet=0):
    return uc.compare_universes(patched, target_ip=target, nodes=nodes, net=net, subnet=subnet)


def rows(result):
    return {r["universe"]: r for r in result["universes"]}


# --------------------------------------------------------------------------
# The compare
# --------------------------------------------------------------------------

def test_all_patched_universes_output_is_ok():
    result = compare({0: 12, 1: 4}, [node(sw_out=(0, 1))])
    assert result["status"] == "ok"
    assert result["missing"] == [] and result["node_only"] == []
    assert result["off_by_one"] is None
    by = rows(result)
    assert by[0] == {"universe": 0, "fixtures": 12, "node_outputs": True, "status": "ok", "art_net": "0:0:0"}
    assert by[1]["status"] == "ok" and by[1]["fixtures"] == 4
    assert "Every patched universe (0 and 1) goes out of NODE" in result["reason"]


def test_a_universe_the_node_does_not_output_is_a_mismatch():
    result = compare({0: 10, 2: 6}, [node(sw_out=(0, 1))])
    assert result["status"] == "mismatch"
    assert result["missing"] == [2]
    by = rows(result)
    assert by[0]["status"] == "ok"
    assert by[2] == {"universe": 2, "fixtures": 6, "node_outputs": False, "status": "not_output_by_node",
                     "art_net": "0:0:2"}
    assert by[1]["status"] == "node_only" and by[1]["fixtures"] == 0
    assert "does not output universe 2, where 6 fixtures are patched" in result["reason"]
    # 0 is output, so this is a missing universe, not a numbering slip.
    assert result["off_by_one"] is None


def test_node_only_universes_are_listed_but_still_ok():
    result = compare({0: 3}, [node(sw_out=(0, 1, 2, 3))])
    assert result["status"] == "ok"
    assert result["node_only"] == [1, 2, 3]
    assert [r["status"] for r in result["universes"]] == ["ok", "node_only", "node_only", "node_only"]
    assert "also outputs 1, 2 and 3, where nothing is patched" in result["reason"]


def test_every_patched_universe_one_below_the_node_is_off_by_one():
    # The rig counts from 0, the node was set up counting from 1.
    result = compare({0: 8, 1: 8}, [node(sw_out=(1, 2))])
    assert result["status"] == "mismatch"
    hint = result["off_by_one"]
    assert hint is not None
    assert hint["shift"] == 1 and hint["suggested_universes"] == [1, 2] and hint["both_ways"] is False
    assert "one below" in hint["message"]
    assert "(Shift patch)" in hint["message"] and "(Offset output)" in hint["message"]
    assert hint["offset_before"] == 0 and hint["offset_after"] == 1
    assert "Art-Net 0:0:0, 0:0:1" in hint["message"]


def test_every_patched_universe_one_above_the_node_is_off_by_one_the_other_way():
    result = compare({1: 5, 2: 5}, [node(sw_out=(0, 1))])
    assert result["status"] == "mismatch" and result["missing"] == [2]
    hint = result["off_by_one"]
    assert hint["shift"] == -1 and hint["suggested_universes"] == [0, 1]
    assert "one above" in hint["message"] and "one universe down" in hint["message"]


def test_a_patch_that_is_merely_a_subset_is_not_off_by_one():
    assert compare({0: 1, 1: 1}, [node(sw_out=(0, 1, 2))])["off_by_one"] is None


def test_a_shift_must_fit_every_patched_universe():
    # 0 -> 1 fits, 5 -> 6 does not: not a numbering slip.
    result = compare({0: 1, 5: 1}, [node(sw_out=(1, 2))])
    assert result["status"] == "mismatch" and result["off_by_one"] is None


def test_off_by_one_both_ways_says_so():
    result = compare({1: 1}, [node(sw_out=(0, 2))])
    assert result["off_by_one"]["both_ways"] is True
    assert "both directions" in result["off_by_one"]["message"]


def test_broadcast_target_is_unknown():
    for target in ("255.255.255.255", "2.255.255.255", "192.168.1.255"):
        result = compare({0: 4}, [node()], target=target)
        assert result["status"] == "unknown", target
        assert result["target_mode"] == "broadcast"
        assert "broadcast" in result["reason"]
        assert [r["status"] for r in result["universes"]] == ["unknown"]
        assert result["universes"][0]["node_outputs"] is None


def test_no_scan_yet_and_no_reply_are_different_unknowns():
    no_scan = compare({0: 4}, None)
    assert no_scan["status"] == "unknown" and "No Art-Net scan has run yet" in no_scan["reason"]
    no_reply = compare({0: 4}, [node(ip="2.0.0.99")])
    assert no_reply["status"] == "unknown" and "did not answer the last Art-Net scan" in no_reply["reason"]
    assert compare({0: 4}, [], target=None)["status"] == "unknown"


def test_no_patch_is_its_own_status_and_still_lists_the_node():
    result = compare({}, [node(sw_out=(0, 1))])
    assert result["status"] == "no_patch"
    assert result["node_only"] == [0, 1]
    assert [r["status"] for r in result["universes"]] == ["node_only", "node_only"]
    assert compare({}, None, target="255.255.255.255")["status"] == "no_patch"


def test_a_node_with_several_bind_indexes_counts_every_reply():
    # A node with more than four ports answers once per BindIndex, from one IP.
    replies = [node(sw_out=(0, 1, 2, 3), bind_index=1), node(sw_out=(4, 5), bind_index=2)]
    result = compare({0: 1, 5: 1}, replies)
    assert result["status"] == "ok"
    assert result["node"]["replies"] == 2
    assert result["node"]["universes_out"] == [0, 1, 2, 3, 4, 5]


def test_universes_map_with_the_engines_net_and_subnet_now():
    # The node outputs Art-Net 0:1:0 and 0:1:1. With the engine on Sub-Net 1
    # those are app universes 0 and 1; on Sub-Net 0 they are Port-Addresses 16, 17.
    replies = [node(sw_out=(0, 1), sub=1)]
    on_sub1 = compare({0: 2, 1: 2}, replies, subnet=1)
    assert on_sub1["status"] == "ok"
    assert rows(on_sub1)[0]["art_net"] == "0:1:0"
    on_sub0 = compare({0: 2, 1: 2}, replies, subnet=0)
    assert on_sub0["status"] == "mismatch"
    assert on_sub0["node_universes"] == [16, 17]


def test_ports_out_of_reach_are_named_in_the_mismatch():
    # Port-Address 0 (0:0:0) cannot be reached by an engine on Net 0 / Sub-Net 2:
    # its app universes 0-15 go out as 0:2:x, and 0-15 are not Port-Addresses.
    replies = [node(sw_out=(0,), sub=0)]
    result = compare({0: 3}, replies, subnet=2)
    assert result["status"] == "mismatch"
    assert result["node"]["unreachable_ports"] == ["0:0:0"]
    assert "another Art-Net Net/Sub-Net than this app's 0:2" in result["reason"]
    assert "outputs no universe this app can reach" in result["reason"]


def test_patched_counts_reads_one_universe_per_fixture():
    # None and a negative universe land on 0, as the rig loader puts them.
    assert uc.patched_counts([0, 0, 1, None, "2", -3]) == {0: 4, 1: 1, 2: 1}


def test_art_net_label_follows_the_engine_rule():
    assert uc.art_net_label(3, 0, 1) == "0:1:3"
    assert uc.art_net_label(256, 0, 1) == "1:0:0"  # above 15 is itself the Port-Address


# --------------------------------------------------------------------------
# The endpoint
# --------------------------------------------------------------------------

class Fixture:
    def __init__(self, universe):
        self.universe = universe


class Manager:
    def __init__(self, universes):
        self.fixtures = {f"f{i}": Fixture(u) for i, u in enumerate(universes)}


def _no_scan(monkeypatch):
    def refuse(*args, **kwargs):  # pragma: no cover - only runs on a bug
        raise AssertionError("the universe check must not scan unless asked")

    monkeypatch.setattr(disco, "discover_nodes", refuse)


def _fake_scan(monkeypatch, replies, seen):
    def fake(timeout):
        seen.append(timeout)
        return disco.DiscoveryResult(list(replies), ["a scan warning"], 6454, ["255.255.255.255"], timeout)

    monkeypatch.setattr(disco, "discover_nodes", fake)


def test_endpoint_without_a_scan_is_unknown_and_sends_nothing(monkeypatch):
    _no_scan(monkeypatch)
    controller = StubController(ip="2.0.0.50")
    client = _client(controller, fixture_manager=Manager([0, 0, 1]),
                     live_rig={"id": 7, "name": "Club", "demo": False, "fixtures": 3})
    body = client.get("/api/dmx/universe-check").json()
    assert body["status"] == "unknown" and "No Art-Net scan has run yet" in body["reason"]
    assert body["patched_universes"] == [0, 1]
    assert body["rig"] == {"id": 7, "name": "Club", "demo": False}
    assert body["scanned"] is False and body["scanned_at"] is None
    assert controller.updates == []


def test_endpoint_uses_the_last_discovery_scan(monkeypatch):
    seen = []
    _fake_scan(monkeypatch, [node(ip="2.0.0.50", sw_out=(1, 2))], seen)
    controller = StubController(ip="2.0.0.50")
    client = _client(controller, fixture_manager=Manager([0, 0, 1]))
    assert client.get("/api/dmx/artnet/discover").status_code == 200

    _no_scan(monkeypatch)
    body = client.get("/api/dmx/universe-check").json()
    assert body["status"] == "mismatch"
    assert body["missing"] == [0]
    assert body["off_by_one"]["shift"] == 1
    assert {r["universe"]: r["fixtures"] for r in body["universes"]} == {0: 2, 1: 1, 2: 0}
    assert isinstance(body["scanned_at"], float)
    assert controller.updates == []


def test_endpoint_scan_true_polls_once_and_clamps_to_two_seconds(monkeypatch):
    seen = []
    _fake_scan(monkeypatch, [node(ip="2.0.0.50", sw_out=(0, 1))], seen)
    controller = StubController(ip="2.0.0.50")
    client = _client(controller, fixture_manager=Manager([0, 1]))
    body = client.get("/api/dmx/universe-check", params={"scan": "true", "timeout": 30}).json()
    assert seen == [2.0]
    assert body["status"] == "ok" and body["scanned"] is True
    assert body["scan_warnings"] == ["a scan warning"]
    client.get("/api/dmx/universe-check", params={"scan": "true", "timeout": 0.01})
    assert seen == [2.0, 0.5]
    assert controller.updates == []


def test_endpoint_broadcast_target_is_unknown(monkeypatch):
    _no_scan(monkeypatch)
    client = _client(StubController(), fixture_manager=Manager([0]))
    body = client.get("/api/dmx/universe-check").json()
    assert body["status"] == "unknown" and body["target_mode"] == "broadcast"


def test_endpoint_with_nothing_patched(monkeypatch):
    _no_scan(monkeypatch)
    client = _client(StubController(ip="2.0.0.50"))
    assert client.get("/api/dmx/universe-check").json()["status"] == "no_patch"


def test_endpoint_reports_a_scan_socket_failure(monkeypatch):
    def broken(timeout):
        raise OSError(10013, "access denied")

    monkeypatch.setattr(disco, "discover_nodes", broken)
    res = _client(StubController(ip="2.0.0.50")).get("/api/dmx/universe-check", params={"scan": "true"})
    assert res.status_code == 503


@pytest.mark.parametrize("path", ["/api/dmx/universe-check"])
def test_endpoint_is_not_shadowed_by_another_route(monkeypatch, path):
    _no_scan(monkeypatch)
    res = _client(StubController(ip="2.0.0.50")).get(path)
    assert res.status_code == 200 and "status" in res.json()
