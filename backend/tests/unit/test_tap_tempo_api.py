"""
Tap tempo over HTTP: choosing Tap, tapping with browser stamps, nudge,
resync, half/double, clear, and the saved tempo surviving a restart.
Nothing is opened: the booth listener and MIDI input are fakes.
"""

import json
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.endpoints import audio as audio_endpoints
from app.services.audio import beat_source, capture_settings
from app.services.effects.effects_engine import EffectsConfig, EffectsEngine

P128_MS = 60000.0 / 128.0


class FakeListener:
    def __init__(self, source, bind="0.0.0.0"):
        self.source, self.bind = source, bind
        self.running, self.error, self.status_error = False, None, None

    async def start(self):
        self.running = True
        return True

    def stop(self):
        self.running = False


class FakeInput:
    def __init__(self, source, port):
        self.source, self.port = source, port
        self.running = self.connected = False
        self.error = None

    def start(self):
        self.running = True
        return True

    def stop(self):
        self.running = False


class FakeClock:
    """The endpoint module's `time`: the backend receives each tap `delay`
    seconds after the browser stamped it."""

    def __init__(self):
        self.now = 500.0

    def monotonic(self):
        return self.now


def _client(tmp_path, monkeypatch, engine=None):
    monkeypatch.setattr(beat_source, "ProDJLinkListener", FakeListener)
    monkeypatch.setattr(beat_source, "MidiClockInput", FakeInput)
    monkeypatch.setattr(
        capture_settings, "settings_path", lambda data_dir=None: tmp_path / "audio_capture.json"
    )
    app = FastAPI()
    app.include_router(audio_endpoints.router, prefix="/api/audio")
    if engine is not None:
        app.state.effects_engine = engine
    return app, TestClient(app)


def _tap_8(client, monkeypatch, delays=(0.01, 0.09, 0.03, 0.12, 0.02, 0.07, 0.05, 0.11)):
    clock = FakeClock()
    monkeypatch.setattr(audio_endpoints, "time", clock)
    origin = 500.0
    body = None
    for k, delay in enumerate(delays):
        stamped = 1000.0 + k * P128_MS
        clock.now = origin + stamped / 1000.0 + delay
        body = client.post(
            "/api/audio/beat-source/tap",
            json={"tapped_at_ms": stamped, "sent_at_ms": stamped + 1.0, "client_id": "page"},
        ).json()
    return body


def test_get_reports_the_tap_block_and_old_fields_stay(tmp_path, monkeypatch):
    _, client = _client(tmp_path, monkeypatch)
    body = client.get("/api/audio/beat-source").json()
    assert body["beat_source"] == "audio" and body["receive_only"] is True
    assert "link" in body and "midi_clock" in body  # older clients see the same
    assert body["tap"] == {"running": False, "bpm": None, "taps": 0, "beat_in_bar": None}
    assert body["nudge_ms"] == 0.0


def test_tap_needs_tap_chosen(tmp_path, monkeypatch):
    _, client = _client(tmp_path, monkeypatch)
    r = client.post("/api/audio/beat-source/tap", json={})
    assert r.status_code == 409


def test_auto_does_not_take_tap(tmp_path, monkeypatch):
    _, client = _client(tmp_path, monkeypatch)
    client.post("/api/audio/beat-source", json={"beat_source": "tap"})
    _tap_8(client, monkeypatch)
    body = client.post("/api/audio/beat-source", json={"beat_source": "auto"}).json()
    assert body["beat_source"] == "auto" and body["in_use"] == "audio"


def test_eight_stamped_taps_over_a_jittery_network_give_128(tmp_path, monkeypatch):
    _, client = _client(tmp_path, monkeypatch)
    assert client.post("/api/audio/beat-source", json={"beat_source": "tap"}).status_code == 200
    body = _tap_8(client, monkeypatch)
    assert body["beat_source"] == "tap"
    assert body["tap"]["running"] is True and body["tap"]["taps"] == 8
    assert body["tap"]["bpm"] == pytest.approx(128.0, abs=0.3)
    assert body["tap"]["last_tap"]["accepted"] is True
    saved = json.loads((tmp_path / "audio_capture.json").read_text())
    assert saved["tap_bpm"] == pytest.approx(128.0, abs=0.3)


def test_a_tap_without_a_stamp_uses_the_receive_time(tmp_path, monkeypatch):
    _, client = _client(tmp_path, monkeypatch)
    client.post("/api/audio/beat-source", json={"beat_source": "tap"})
    clock = FakeClock()
    monkeypatch.setattr(audio_endpoints, "time", clock)
    for k in range(4):
        clock.now = 10.0 + k * 0.5
        body = client.post("/api/audio/beat-source/tap").json()
    assert body["tap"]["bpm"] == pytest.approx(120.0)


def test_half_double_resync_nudge_and_clear(tmp_path, monkeypatch):
    _, client = _client(tmp_path, monkeypatch)
    client.post("/api/audio/beat-source", json={"beat_source": "tap"})
    # Nothing tapped yet: these need a tempo.
    assert client.post("/api/audio/beat-source/tempo", json={"action": "half"}).status_code == 409
    assert client.post("/api/audio/beat-source/nudge", json={}).status_code == 409
    _tap_8(client, monkeypatch)
    r = client.post("/api/audio/beat-source/tempo", json={"action": "half"})
    assert r.status_code == 200 and r.json()["tap"]["bpm"] == pytest.approx(64.0, abs=0.2)
    r = client.post("/api/audio/beat-source/tempo", json={"action": "double"})
    assert r.json()["tap"]["bpm"] == pytest.approx(128.0, abs=0.3)
    # 256 is past what the lights follow: refused, tempo kept.
    assert client.post("/api/audio/beat-source/tempo", json={"action": "double"}).status_code == 409
    assert client.post("/api/audio/beat-source/tempo", json={"action": "triple"}).status_code == 422
    assert client.post("/api/audio/beat-source/resync").status_code == 200
    r = client.post("/api/audio/beat-source/nudge", json={"direction": "later", "ms": 10})
    assert r.status_code == 200
    assert client.post("/api/audio/beat-source/nudge", json={"direction": "up"}).status_code == 422
    body = client.post("/api/audio/beat-source/clear").json()
    assert body["tap"]["running"] is False and body["tap"]["bpm"] is None
    assert "tap_bpm" not in json.loads((tmp_path / "audio_capture.json").read_text())


def test_nudge_and_resync_on_audio_go_to_the_engine(tmp_path, monkeypatch):
    engine = EffectsEngine(EffectsConfig())
    _, client = _client(tmp_path, monkeypatch, engine=engine)
    client.post("/api/audio/beat-source", json={"beat_source": "audio"})
    body = client.post("/api/audio/beat-source/nudge", json={"direction": "earlier"}).json()
    assert body["nudge_ms"] == pytest.approx(10.0)
    body = client.post("/api/audio/beat-source/nudge", json={"direction": "later", "ms": 25}).json()
    assert body["nudge_ms"] == pytest.approx(-15.0)
    assert client.post("/api/audio/beat-source/resync").status_code == 200
    assert engine._beat_resync_wanted is True
    # Half/double make no sense off Tap.
    assert client.post("/api/audio/beat-source/tempo", json={"action": "half"}).status_code == 409
    # A change of source drops the nudge.
    body = client.post("/api/audio/beat-source", json={"beat_source": "midiclock"}).json()
    assert body["nudge_ms"] == 0.0
    client.post("/api/audio/beat-source/nudge", json={"direction": "earlier"})
    body = client.post("/api/audio/beat-source/nudge", json={"reset": True}).json()
    assert body["nudge_ms"] == 0.0


def test_nudge_without_an_engine_is_refused(tmp_path, monkeypatch):
    _, client = _client(tmp_path, monkeypatch)
    client.post("/api/audio/beat-source", json={"beat_source": "audio"})
    assert client.post("/api/audio/beat-source/nudge", json={}).status_code == 409


def test_the_saved_tempo_survives_a_restart(tmp_path, monkeypatch):
    _, client = _client(tmp_path, monkeypatch)
    client.post("/api/audio/beat-source", json={"beat_source": "tap"})
    _tap_8(client, monkeypatch)
    # Picking a capture device rewrites the file: the tempo must stay.
    capture_settings.save("Loopback", True)
    assert capture_settings.load_tap_bpm() == pytest.approx(128.0, abs=0.3)

    # A fresh backend, booting as main.py does.
    state = types.SimpleNamespace()
    import asyncio

    chosen = capture_settings.load_beat_source()
    status = asyncio.run(
        beat_source.apply_beat_source(
            state, chosen["beat_source"], chosen["prodjlink_bind"],
            capture_settings.load_midi_clock_port(), tap_bpm=capture_settings.load_tap_bpm(),
        )
    )
    assert status["beat_source"] == "tap"
    assert status["tap"]["running"] is True
    assert status["tap"]["bpm"] == pytest.approx(128.0, abs=0.3)

    # And over HTTP: a new app choosing Tap picks the saved tempo up.
    _, again = _client(tmp_path, monkeypatch)
    body = again.post("/api/audio/beat-source", json={"beat_source": "tap"}).json()
    assert body["tap"]["running"] is True
    assert body["tap"]["bpm"] == pytest.approx(128.0, abs=0.3)


def test_an_unreadable_saved_tempo_is_ignored(tmp_path, monkeypatch):
    _client(tmp_path, monkeypatch)
    (tmp_path / "audio_capture.json").write_text(json.dumps({"tap_bpm": "fast"}))
    assert capture_settings.load_tap_bpm() is None
    (tmp_path / "audio_capture.json").write_text(json.dumps({"tap_bpm": 400}))
    assert capture_settings.load_tap_bpm() is None
