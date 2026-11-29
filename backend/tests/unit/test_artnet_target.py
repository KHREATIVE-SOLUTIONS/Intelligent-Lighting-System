"""
Remembered Art-Net output target
================================

The operator's chosen target (use-node, configure-unicast, configure-broadcast)
is saved to artnet_target.json and comes back at startup. Precedence is saved,
then ARTNET_IP set by the operator, then the default broadcast. A bad file is
ignored with a warning and never sent to; writes are atomic; forget reverts.
"""

import json
import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.endpoints import dmx as dmx_endpoints
from app.core.config import Settings
from app.schemas.dmx import ArtNetConfig
from app.services.dmx import artnet_target as store
from app.services.dmx.dmx_controller import DMXController


class StubController:
    def __init__(self, ip="127.0.0.1", net=0, subnet=1, universes=(0, 1)):
        self.config = ArtNetConfig(ip_address=ip, broadcast=False, net=net,
                                   subnet=subnet, universes=list(universes))
        self.universes = {u: None for u in universes}
        self.updates = []
        self.is_connected = True
        self.current_fps = 40.0
        self.packets_sent = 0

    @property
    def active_universes(self):
        return list(self.universes)

    def get_config(self):
        return self.config

    @property
    def target_ip(self):
        ip = (self.config.ip_address or "").strip()
        return "255.255.255.255" if self.config.broadcast or ip in ("", "0.0.0.0") else ip

    async def update_config(self, config):
        self.updates.append(config)
        self.config = config

    def get_transmit_status(self):
        return {"connected": self.is_connected, "target_ip": self.target_ip,
                "port": self.config.port, "broadcast": self.config.broadcast,
                "transmitting": True, "send_error_count": 0, "last_send_error": None}


def _client(controller, memory=None, **state):
    app = FastAPI()
    app.include_router(dmx_endpoints.router, prefix="/api/dmx")
    app.state.dmx_controller = controller
    app.state.artnet_target_memory = memory or store.TargetMemory(env_ip="127.0.0.1")
    for k, v in state.items():
        setattr(app.state, k, v)
    return TestClient(app), app


def _saved_file(data_dir=None):
    return store.settings_path(data_dir)


def _write(text, data_dir=None):
    path = _saved_file(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# --------------------------------------------------------------------------
# Saving through the endpoints
# --------------------------------------------------------------------------

def test_artnet_use_node_saves_the_target_with_its_name():
    client, app = _client(StubController())
    res = client.post("/api/dmx/artnet/use-node", json={"ip": " 2.0.0.50 ", "name": "MA NODE4"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["remembered"] is True and body["remember_error"] is None
    assert body["target_info"]["source"] == "saved"
    assert body["target_info"]["node_name"] == "MA NODE4"

    raw = json.loads(_saved_file().read_text())
    assert raw["ip"] == "2.0.0.50" and raw["mode"] == "unicast"
    assert raw["node_name"] == "MA NODE4" and raw["version"] == 1
    assert set(raw) == {"version", "ip", "mode", "node_name", "saved_at", "universe_offset"}, "nothing else stored"
    assert raw["universe_offset"] == 0


def test_artnet_use_node_without_a_name_still_saves():
    client, _ = _client(StubController())
    client.post("/api/dmx/artnet/use-node", json={"ip": "10.0.0.20"})
    saved, warning = store.load()
    assert saved.ip == "10.0.0.20" and saved.node_name is None and warning is None


def test_artnet_node_name_is_cleaned_and_capped():
    client, _ = _client(StubController())
    client.post("/api/dmx/artnet/use-node",
                json={"ip": "10.0.0.20", "name": "Node\x00\x1b[31m" + "x" * 200})
    saved, _ = store.load()
    assert "\x00" not in saved.node_name and "\x1b" not in saved.node_name
    assert len(saved.node_name) == store.NODE_NAME_MAX


def test_artnet_rejected_use_node_saves_nothing():
    client, _ = _client(StubController())
    res = client.post("/api/dmx/artnet/use-node", json={"ip": "2.255.255.255"})
    assert res.status_code == 400
    assert not _saved_file().exists()


def test_dmx_configure_unicast_saves_the_target():
    controller = StubController()
    client, _ = _client(controller)
    res = client.post("/api/dmx/previs/configure-unicast", params={"target_ip": "192.168.1.30"})
    assert res.status_code == 200 and res.json()["remembered"] is True
    saved, _ = store.load()
    assert (saved.ip, saved.mode, saved.node_name) == ("192.168.1.30", "unicast", None)


def test_dmx_configure_unicast_to_a_directed_broadcast_saves_it_as_broadcast():
    client, _ = _client(StubController())
    client.post("/api/dmx/previs/configure-unicast", params={"target_ip": "192.168.1.255"})
    saved, _ = store.load()
    assert (saved.ip, saved.mode) == ("192.168.1.255", "broadcast")
    assert saved.broadcast is False, "the flag would turn it into 255.255.255.255"


def test_dmx_configure_unicast_ipv6_applies_but_is_not_saved():
    controller = StubController()
    client, _ = _client(controller)
    body = client.post("/api/dmx/previs/configure-unicast", params={"target_ip": "fe80::1"}).json()
    assert controller.updates[-1].ip_address == "fe80::1"
    assert body["remembered"] is False and "not saved" in body["remember_error"]
    assert not _saved_file().exists()


def test_dmx_configure_broadcast_saves_broadcast_over_an_earlier_node():
    client, _ = _client(StubController())
    client.post("/api/dmx/artnet/use-node", json={"ip": "2.0.0.50"})
    res = client.post("/api/dmx/previs/configure-broadcast")
    assert res.json()["remembered"] is True
    saved, _ = store.load()
    assert (saved.ip, saved.mode, saved.broadcast) == ("255.255.255.255", "broadcast", True)
    assert res.json()["target_info"]["source"] == "saved"


def test_artnet_put_config_is_not_saved_and_says_session():
    client, _ = _client(StubController())
    client.post("/api/dmx/artnet/use-node", json={"ip": "2.0.0.50"})
    client.put("/api/dmx/config", json={"ip_address": "10.1.1.1", "universes": [0]})
    info = client.get("/api/dmx/artnet/target").json()
    assert info["target"] == "10.1.1.1" and info["source"] == "session"
    assert info["saved"]["ip"] == "2.0.0.50"


def test_artnet_a_failed_save_does_not_fail_the_switch(monkeypatch):
    def broken(*a, **k):
        raise PermissionError("read-only disk")

    monkeypatch.setattr(store, "save", broken)
    controller = StubController()
    client, _ = _client(controller)
    res = client.post("/api/dmx/artnet/use-node", json={"ip": "2.0.0.50"})
    assert res.status_code == 200
    body = res.json()
    assert controller.target_ip == "2.0.0.50"
    assert body["remembered"] is False and "read-only disk" in body["remember_error"]
    assert body["target_info"]["source"] == "session"
    assert any("read-only" in w for w in body["target_info"]["warnings"])


# --------------------------------------------------------------------------
# Atomic write
# --------------------------------------------------------------------------

def test_artnet_save_is_atomic_and_leaves_no_temp_file(monkeypatch, tmp_path):
    store.save("2.0.0.50", "unicast", "First", data_dir=tmp_path)
    before = _saved_file(tmp_path).read_text()

    def crash(src, dst):
        raise OSError("power cut")

    monkeypatch.setattr(store.os, "replace", crash)
    with pytest.raises(OSError):
        store.save("10.0.0.20", "unicast", "Second", data_dir=tmp_path)

    assert _saved_file(tmp_path).read_text() == before, "old file intact"
    assert [p.name for p in tmp_path.iterdir()] == [store.FILENAME], "no stray temp file"


def test_artnet_save_replaces_through_a_temp_file_in_the_same_folder(monkeypatch, tmp_path):
    seen = []
    real_replace = os.replace

    def spy(src, dst):
        seen.append((os.path.dirname(src), os.path.basename(str(dst))))
        assert json.loads(open(src, encoding="utf-8").read())["ip"] == "2.0.0.50"
        real_replace(src, dst)

    monkeypatch.setattr(store.os, "replace", spy)
    store.save("2.0.0.50", "unicast", data_dir=tmp_path)
    assert seen == [(str(tmp_path), store.FILENAME)]


def test_artnet_save_refuses_an_invalid_target(tmp_path):
    for ip, mode in [("0.0.0.0", "unicast"), ("2.0.0.50", "multicast"), ("10.0.0.1", "broadcast")]:
        with pytest.raises(ValueError):
            store.save(ip, mode, data_dir=tmp_path)
    assert not _saved_file(tmp_path).exists()


# --------------------------------------------------------------------------
# Loading and corrupt files
# --------------------------------------------------------------------------

def test_artnet_load_with_no_file_is_quiet(tmp_path):
    assert store.load(tmp_path) == (None, None)


@pytest.mark.parametrize("text, why", [
    ("{not json", "unreadable"),
    ("[1, 2]", "not a JSON object"),
    ('"2.0.0.50"', "not a JSON object"),
    ('{"ip": "2.0.0.999", "mode": "unicast"}', "Not an IPv4"),
    ('{"ip": "0.0.0.0", "mode": "unicast"}', "not a unicast"),
    ('{"ip": "239.1.1.1", "mode": "unicast"}', "not a unicast"),
    ('{"ip": "2.0.0.255", "mode": "unicast"}', "broadcast"),
    ('{"ip": "2.0.0.50", "mode": "broadcast"}', "not a broadcast"),
    ('{"ip": "2.0.0.50", "mode": "multicast"}', "Unknown output mode"),
    ('{"ip": 12345, "mode": "unicast"}', "Not an IPv4"),
    ('{"mode": "unicast"}', "Not an IPv4"),
    ("", "unreadable"),
])
def test_artnet_corrupt_file_is_ignored_with_a_warning(tmp_path, caplog, text, why):
    _write(text, tmp_path)
    with caplog.at_level("WARNING"):
        saved, warning = store.load(tmp_path)
    assert saved is None
    assert warning and why in warning
    assert any("Ignored the saved Art-Net target" in r.message for r in caplog.records)


def test_artnet_unreadable_bytes_are_ignored(tmp_path):
    _saved_file(tmp_path).write_bytes(b"\xff\xfe\x00garbage")
    saved, warning = store.load(tmp_path)
    assert saved is None and "unreadable" in warning


def test_artnet_corrupt_file_falls_through_to_env_and_shows_in_the_api():
    _write("{broken")
    memory = store.TargetMemory.from_disk()
    controller = DMXController()  # built from ARTNET_IP=127.0.0.1 (conftest)
    source = store.apply_at_startup(controller, memory)
    assert source == "env" and controller.target_ip == "127.0.0.1"

    client, _ = _client(controller, memory)
    info = client.get("/api/dmx/artnet/target").json()
    assert info["source"] == "env" and info["saved"] is None
    assert any("Ignored the saved Art-Net target" in w for w in info["warnings"])
    assert client.get("/api/dmx/status").json()["target_source"] == "env"


# --------------------------------------------------------------------------
# Startup and precedence
# --------------------------------------------------------------------------

def test_artnet_saved_target_is_applied_at_startup_before_connecting():
    store.save("2.0.0.50", "unicast", "MA NODE4")
    controller = DMXController()
    assert controller.is_connected is False
    memory = store.TargetMemory.from_disk()
    assert store.apply_at_startup(controller, memory) == "saved"
    assert controller.target_ip == "2.0.0.50" and controller.config.broadcast is False
    assert controller.config.universes == [0], "universes untouched"
    assert controller.is_connected is False, "applied before output starts"
    assert memory.source_of(controller.target_ip) == "saved"


def test_artnet_saved_limited_broadcast_is_applied_at_startup():
    store.save("255.255.255.255", "broadcast")
    controller = DMXController()
    store.apply_at_startup(controller, store.TargetMemory.from_disk())
    assert controller.target_ip == "255.255.255.255" and controller.is_broadcast


def test_artnet_saved_directed_broadcast_keeps_its_address_at_startup():
    store.save("192.168.1.255", "broadcast")
    controller = DMXController()
    store.apply_at_startup(controller, store.TargetMemory.from_disk())
    assert controller.target_ip == "192.168.1.255" and controller.is_broadcast


def test_artnet_precedence_saved_beats_env_beats_default():
    saved = store.SavedTarget("2.0.0.50", "unicast")
    assert store.resolve_startup(saved, "10.0.0.9", "255.255.255.255") == ("2.0.0.50", False, "saved")
    assert store.resolve_startup(None, "10.0.0.9", "255.255.255.255") == ("10.0.0.9", False, "env")
    assert store.resolve_startup(None, None, "255.255.255.255") == ("255.255.255.255", False, "default")


def test_artnet_env_is_only_what_the_operator_set(monkeypatch):
    monkeypatch.delenv("ARTNET_IP", raising=False)
    unset = Settings(_env_file=None)
    assert store.operator_env_ip(unset) is None
    assert store.default_ip(unset) == "255.255.255.255"

    monkeypatch.setenv("ARTNET_IP", "10.0.0.9")
    assert store.operator_env_ip(Settings(_env_file=None)) == "10.0.0.9"


def test_artnet_target_reports_env_and_default_sources():
    env = store.TargetMemory(env_ip="10.0.0.9")
    assert env.source_of("10.0.0.9") == "env"
    assert env.source_of("2.0.0.50") == "session"

    default = store.TargetMemory(env_ip=None, default="255.255.255.255")
    assert default.source_of("255.255.255.255") == "default"
    info = default.describe(StubController(ip="255.255.255.255"))
    assert info["source"] == "default" and info["mode"] == "broadcast"
    assert info["fallback"] == {"ip": "255.255.255.255", "source": "default"}
    assert "saved target file" in info["rule"]


def test_artnet_saved_beats_env_even_when_the_controller_matches_env():
    memory = store.TargetMemory(saved=store.SavedTarget("2.0.0.50", "unicast"), env_ip="127.0.0.1")
    assert memory.source_of("127.0.0.1") == "session", "env never wins while a file is saved"


def test_dmx_status_and_previs_status_carry_the_source():
    client, _ = _client(StubController())
    assert client.get("/api/dmx/status").json()["target_source"] == "env"
    client.post("/api/dmx/artnet/use-node", json={"ip": "2.0.0.50"})
    assert client.get("/api/dmx/status").json()["target_source"] == "saved"
    previs = client.get("/api/dmx/previs/status").json()
    assert previs["target_info"]["source"] == "saved"


# --------------------------------------------------------------------------
# Forget
# --------------------------------------------------------------------------

def test_artnet_forget_reverts_to_env_and_deletes_the_file():
    controller = StubController(net=0, subnet=3, universes=(0, 1, 2))
    client, _ = _client(controller)
    client.post("/api/dmx/artnet/use-node", json={"ip": "2.0.0.50", "name": "MA NODE4"})
    assert _saved_file().exists()

    res = client.delete("/api/dmx/artnet/saved-target")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "forgotten"
    assert body["target"] == "127.0.0.1" and body["source"] == "env" and body["saved"] is None
    assert not _saved_file().exists()
    cfg = controller.updates[-1]
    assert (cfg.ip_address, cfg.broadcast, cfg.net, cfg.subnet) == ("127.0.0.1", False, 0, 3)
    assert cfg.universes == [0, 1, 2]


def test_artnet_forget_reverts_to_the_default_broadcast_without_env():
    controller = StubController()
    client, _ = _client(controller, store.TargetMemory(env_ip=None, default="255.255.255.255"))
    client.post("/api/dmx/artnet/use-node", json={"ip": "2.0.0.50"})
    body = client.delete("/api/dmx/artnet/saved-target").json()
    assert body["target"] == "255.255.255.255" and body["source"] == "default"
    assert body["mode"] == "broadcast"


def test_artnet_forget_with_nothing_saved_is_harmless():
    client, _ = _client(StubController())
    res = client.delete("/api/dmx/artnet/saved-target")
    assert res.status_code == 200 and res.json()["status"] == "nothing_saved"


def test_artnet_forget_removes_a_corrupt_file_and_clears_its_warning():
    _write("{broken")
    memory = store.TargetMemory.from_disk()
    assert memory.warning
    client, _ = _client(StubController(), memory)
    body = client.delete("/api/dmx/artnet/saved-target").json()
    assert body["status"] == "forgotten" and body["warnings"] == []
    assert not _saved_file().exists()


def test_artnet_forget_on_a_locked_file_says_so_and_changes_nothing(monkeypatch):
    controller = StubController()
    client, app = _client(controller)
    client.post("/api/dmx/artnet/use-node", json={"ip": "2.0.0.50"})
    updates_before = len(controller.updates)

    def locked(data_dir=None):
        raise PermissionError("file is in use")

    monkeypatch.setattr(store, "forget", locked)
    res = client.delete("/api/dmx/artnet/saved-target")
    assert res.status_code == 500 and "Output is unchanged" in res.json()["detail"]
    assert len(controller.updates) == updates_before
    assert app.state.artnet_target_memory.saved.ip == "2.0.0.50"
    assert client.get("/api/dmx/artnet/target").json()["source"] == "saved"


def test_artnet_after_forget_a_restart_uses_env():
    client, _ = _client(StubController())
    client.post("/api/dmx/artnet/use-node", json={"ip": "2.0.0.50"})
    client.delete("/api/dmx/artnet/saved-target")
    controller = DMXController()
    assert store.apply_at_startup(controller, store.TargetMemory.from_disk()) == "env"
    assert controller.target_ip == "127.0.0.1"


def test_artnet_discover_carries_the_target_info(monkeypatch):
    from app.services.dmx import artnet_discovery as disco

    monkeypatch.setattr(disco, "discover_nodes",
                        lambda timeout: disco.DiscoveryResult([], [], 6454, ["255.255.255.255"], timeout))
    client, _ = _client(StubController())
    client.post("/api/dmx/artnet/use-node", json={"ip": "2.0.0.50", "name": "MA NODE4"})
    info = client.get("/api/dmx/artnet/discover").json()["target_info"]
    assert info["source"] == "saved" and info["node_name"] == "MA NODE4"
