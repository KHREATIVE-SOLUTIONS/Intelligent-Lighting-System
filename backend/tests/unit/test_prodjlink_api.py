"""
Beat source API: choose Audio / Pro DJ Link / Auto, remembered on the box.

The listener is replaced by a fake, so this never binds the real Pro DJ Link
ports and never touches a network.
"""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.endpoints import audio as audio_endpoints
from app.services.audio import beat_source, capture_settings


class FakeListener:
    instances = []

    def __init__(self, source, bind="0.0.0.0", **_):
        self.source, self.bind = source, bind
        self.running = False
        self.error = None
        self.status_error = None
        FakeListener.instances.append(self)

    async def start(self):
        self.running = True
        return True

    def stop(self):
        self.running = False


def _client(tmp_path, monkeypatch):
    FakeListener.instances = []
    monkeypatch.setattr(beat_source, "ProDJLinkListener", FakeListener)
    monkeypatch.setattr(
        capture_settings, "settings_path", lambda data_dir=None: tmp_path / "audio_capture.json"
    )
    app = FastAPI()
    app.include_router(audio_endpoints.router, prefix="/api/audio")
    return app, TestClient(app)


def test_defaults_to_audio_and_not_listening(tmp_path, monkeypatch):
    _, client = _client(tmp_path, monkeypatch)
    body = client.get("/api/audio/beat-source").json()
    assert body["beat_source"] == "audio"
    assert body["listening"] is False
    assert body["receive_only"] is True
    assert body["prodjlink_bind"] == "0.0.0.0"
    assert body["phase_locked"] is False


def test_choosing_auto_listens_and_is_remembered(tmp_path, monkeypatch):
    app, client = _client(tmp_path, monkeypatch)
    res = client.post(
        "/api/audio/beat-source", json={"beat_source": "auto", "prodjlink_bind": "192.168.1.20"}
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["beat_source"] == "auto" and body["listening"] is True
    assert body["phase_locked"] is False  # nothing heard, nothing steered yet
    assert FakeListener.instances[-1].bind == "192.168.1.20"
    assert capture_settings.load_beat_source() == {
        "beat_source": "auto", "prodjlink_bind": "192.168.1.20",
    }

    # Back to audio stops listening.
    body = client.post("/api/audio/beat-source", json={"beat_source": "audio"}).json()
    assert body["listening"] is False
    assert not FakeListener.instances[-1].running
    assert app.state.beat_selector.mode == "audio"


def test_get_reports_phase_locked_while_the_booth_steers(tmp_path, monkeypatch):
    import time
    import struct

    from app.services.audio.prodjlink import MAGIC, PITCH_NORMAL

    app, client = _client(tmp_path, monkeypatch)
    client.post("/api/audio/beat-source", json={"beat_source": "prodjlink"})
    sel = app.state.beat_selector
    now = time.monotonic()
    for k in range(4):  # four booth beats, the last one just now
        data = bytearray(0x60)
        data[0:10] = MAGIC
        data[0x0A] = 0x28
        data[0x21] = 2
        struct.pack_into(">I", data, 0x24, 469)
        struct.pack_into(">I", data, 0x54, PITCH_NORMAL)
        struct.pack_into(">H", data, 0x5A, 12800)
        data[0x5C] = k + 1
        sel.source.ingest(bytes(data), now - (3 - k) * 0.46875)
    assert sel.select({}, time.monotonic()).phase_ref is not None  # one analysis block
    body = client.get("/api/audio/beat-source").json()
    assert body["phase_locked"] is True and body["link"]["phase_locked"] is True


def test_bad_choices_are_refused(tmp_path, monkeypatch):
    _, client = _client(tmp_path, monkeypatch)
    assert client.post("/api/audio/beat-source", json={"beat_source": "midi"}).status_code == 422
    res = client.post(
        "/api/audio/beat-source", json={"beat_source": "prodjlink", "prodjlink_bind": "255.x"}
    )
    assert res.status_code == 422
    assert FakeListener.instances == []
