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


def test_choosing_auto_listens_and_is_remembered(tmp_path, monkeypatch):
    app, client = _client(tmp_path, monkeypatch)
    res = client.post(
        "/api/audio/beat-source", json={"beat_source": "auto", "prodjlink_bind": "192.168.1.20"}
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["beat_source"] == "auto" and body["listening"] is True
    assert FakeListener.instances[-1].bind == "192.168.1.20"
    assert capture_settings.load_beat_source() == {
        "beat_source": "auto", "prodjlink_bind": "192.168.1.20",
    }

    # Back to audio stops listening.
    body = client.post("/api/audio/beat-source", json={"beat_source": "audio"}).json()
    assert body["listening"] is False
    assert not FakeListener.instances[-1].running
    assert app.state.beat_selector.mode == "audio"


def test_bad_choices_are_refused(tmp_path, monkeypatch):
    _, client = _client(tmp_path, monkeypatch)
    assert client.post("/api/audio/beat-source", json={"beat_source": "midi"}).status_code == 422
    res = client.post(
        "/api/audio/beat-source", json={"beat_source": "prodjlink", "prodjlink_bind": "255.x"}
    )
    assert res.status_code == 422
    assert FakeListener.instances == []
