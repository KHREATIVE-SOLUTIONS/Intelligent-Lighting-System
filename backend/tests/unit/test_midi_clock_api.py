"""
MIDI clock input and API. mido is replaced by a fake everywhere: no real MIDI
port is listed or opened, and nothing can be sent.
"""

import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.endpoints import audio as audio_endpoints
from app.services.audio import beat_source, capture_settings, midi_clock
from app.services.audio.midi_clock import (
    CLOCK,
    MidiClockInput,
    MidiClockSource,
    match_port,
)


class FakeMsg:
    def __init__(self, *raw):
        self._raw = list(raw)

    def bytes(self):
        return list(self._raw)


class FakePort:
    def __init__(self, name, callback):
        self.name, self.callback = name, callback
        self.closed = False

    def close(self):
        self.closed = True


class FakeMido:
    """Inputs only: the fake has no open_output, so any attempt to send
    would fail the test with an AttributeError."""

    def __init__(self, names=("DJM-900NXS2 0",), fail_open=False):
        self.names = list(names)
        self.fail_open = fail_open
        self.opened = []

    def get_input_names(self):
        return list(self.names)

    def open_input(self, name, callback=None):
        if self.fail_open or name not in self.names:
            raise OSError(f"cannot open {name}")
        port = FakePort(name, callback)
        self.opened.append(port)
        return port


@pytest.fixture
def fake_mido(monkeypatch):
    fake = FakeMido()
    monkeypatch.setattr(midi_clock, "mido", fake)
    monkeypatch.setattr(midi_clock, "_ports_cache", (-1.0e9, [], None))
    return fake


def wait_for(cond, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


# --- the input thread ------------------------------------------------------


def test_input_opens_the_port_and_feeds_clock_bytes(fake_mido):
    src = MidiClockSource()
    stamps = iter(i * (60.0 / 128.0 / 24.0) for i in range(1000))
    inp = MidiClockInput(src, "DJM-900NXS2 0", retry_s=0.05, clock=lambda: next(stamps))
    try:
        assert inp.start()
        assert wait_for(lambda: inp.connected)
        port = fake_mido.opened[-1]
        for _ in range(24 * 4):
            port.callback(FakeMsg(CLOCK))
        port.callback(FakeMsg(0x90, 60, 100))  # a note: not clock, ignored
        assert src.status(24 * 4 * (60.0 / 128.0 / 24.0))["bpm"] == 128.0
    finally:
        inp.stop()
    assert port.closed and not inp.running


def test_missing_port_retries_until_it_is_plugged_in(fake_mido):
    fake_mido.names = []
    inp = MidiClockInput(MidiClockSource(), "Xone:96 1", retry_s=0.02)
    try:
        inp.start()
        assert wait_for(lambda: inp.error and "not found" in inp.error)
        assert not inp.connected
        fake_mido.names = ["Xone:96 3"]  # back, under a new index
        assert wait_for(lambda: inp.connected)
        assert inp.opened_name == "Xone:96 3" and inp.error is None
    finally:
        inp.stop()


def test_unplugged_port_is_noticed_and_reopened(fake_mido):
    inp = MidiClockInput(MidiClockSource(), "DJM-900NXS2 0", retry_s=0.02)
    try:
        inp.start()
        assert wait_for(lambda: inp.connected)
        first = fake_mido.opened[-1]
        fake_mido.names = []
        assert wait_for(lambda: not inp.connected)
        assert first.closed and "unplugged" in inp.error
        fake_mido.names = ["DJM-900NXS2 0"]
        assert wait_for(lambda: inp.connected)
        assert len(fake_mido.opened) == 2
    finally:
        inp.stop()


def test_a_port_that_fails_to_open_does_not_raise(fake_mido):
    fake_mido.fail_open = True
    inp = MidiClockInput(MidiClockSource(), "DJM-900NXS2 0", retry_s=0.02)
    try:
        inp.start()
        assert wait_for(lambda: inp.error and "Could not open" in inp.error)
        assert inp.running and not inp.connected  # still retrying
    finally:
        inp.stop()


def test_mido_missing_is_a_clean_unavailable_state(monkeypatch):
    monkeypatch.setattr(midi_clock, "mido", None)
    assert midi_clock.list_input_ports() == ([], midi_clock.MIDO_MISSING)
    inp = MidiClockInput(MidiClockSource(), "anything")
    assert inp.start() is False and inp.error == midi_clock.MIDO_MISSING
    assert not inp.running
    inp.stop()  # harmless


def test_port_names_match_across_a_changed_index():
    assert match_port("DJM-900NXS2 0", ["DJM-900NXS2 0"]) == "DJM-900NXS2 0"
    assert match_port("DJM-900NXS2 0", ["Other 0", "DJM-900NXS2 2"]) == "DJM-900NXS2 2"
    assert match_port("DJM-900NXS2 0", ["DJM-750 0"]) is None
    assert match_port("", ["DJM-750 0"]) is None


def test_the_module_never_opens_an_output():
    import inspect

    source = inspect.getsource(midi_clock)
    assert "open_output" not in source and "open_ioport" not in source
    assert ".send(" not in source


# --- the API ----------------------------------------------------------------


class FakeInput:
    instances = []

    def __init__(self, source, port, **_):
        self.source, self.port = source, port
        self.running = False
        self.connected = False
        self.error = None
        FakeInput.instances.append(self)

    def start(self):
        self.running = self.connected = True
        return True

    def stop(self):
        self.running = self.connected = False


class FakeListener:
    def __init__(self, source, bind="0.0.0.0", **_):
        self.source, self.bind = source, bind
        self.running = False
        self.error = self.status_error = None

    async def start(self):
        self.running = True
        return True

    def stop(self):
        self.running = False


def _client(tmp_path, monkeypatch):
    FakeInput.instances = []
    monkeypatch.setattr(beat_source, "ProDJLinkListener", FakeListener)
    monkeypatch.setattr(beat_source, "MidiClockInput", FakeInput)
    monkeypatch.setattr(
        capture_settings, "settings_path", lambda data_dir=None: tmp_path / "audio_capture.json"
    )
    app = FastAPI()
    app.include_router(audio_endpoints.router, prefix="/api/audio")
    return app, TestClient(app)


def test_get_lists_ports_and_reports_the_clock(tmp_path, monkeypatch, fake_mido):
    _, client = _client(tmp_path, monkeypatch)
    body = client.get("/api/audio/beat-source").json()
    assert body["beat_source"] == "audio"  # unchanged default
    assert body["prodjlink_bind"] == "0.0.0.0" and body["receive_only"] is True
    midi = body["midi_clock"]
    assert midi["available"] is True
    assert midi["ports"] == ["DJM-900NXS2 0"]
    assert midi["port"] is None and body["midi_clock_port"] is None
    assert midi["connected"] is False and midi["running"] is False
    assert midi["bpm"] is None and midi["phase_locked"] is False


def test_post_midi_clock_round_trip_saves_the_port(tmp_path, monkeypatch, fake_mido):
    app, client = _client(tmp_path, monkeypatch)
    res = client.post(
        "/api/audio/beat-source",
        json={"beat_source": "midiclock", "midi_clock_port": "DJM-900NXS2 0"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["beat_source"] == "midiclock"
    assert body["listening"] is False  # Pro DJ Link is not listened to
    assert body["midi_clock"]["port"] == "DJM-900NXS2 0"
    assert body["midi_clock"]["connected"] is True
    assert FakeInput.instances[-1].port == "DJM-900NXS2 0"
    assert capture_settings.load_midi_clock_port() == "DJM-900NXS2 0"
    # The existing setting keeps its shape for older readers.
    assert capture_settings.load_beat_source() == {
        "beat_source": "midiclock", "prodjlink_bind": "0.0.0.0",
    }

    # Ticks arrive: GET shows the tempo and running.
    sel = app.state.beat_selector
    now = time.monotonic()
    p = 60.0 / 128.0 / 24.0
    for k in range(24 * 8):
        sel.midi.feed(CLOCK, now - (24 * 8 - 1 - k) * p)
    sel.select({}, time.monotonic())
    body = client.get("/api/audio/beat-source").json()
    assert body["midi_clock"]["bpm"] == 128.0
    assert body["midi_clock"]["running"] is True
    assert body["in_use"] == "midiclock"
    assert body["phase_locked"] is True

    # Changing mode without a port keeps the saved one and the input.
    body = client.post("/api/audio/beat-source", json={"beat_source": "auto"}).json()
    assert body["midi_clock_port"] == "DJM-900NXS2 0"
    assert body["listening"] is True  # Auto listens to the booth too
    assert len(FakeInput.instances) == 1 and FakeInput.instances[0].running

    # Audio closes the MIDI input but keeps the port for next time.
    body = client.post("/api/audio/beat-source", json={"beat_source": "audio"}).json()
    assert not FakeInput.instances[0].running
    assert body["midi_clock"]["connected"] is False
    assert client.get("/api/audio/beat-source").json()["midi_clock_port"] == "DJM-900NXS2 0"

    # An empty port clears it.
    client.post("/api/audio/beat-source", json={"beat_source": "midiclock", "midi_clock_port": ""})
    assert capture_settings.load_midi_clock_port() is None
    assert len(FakeInput.instances) == 1  # nothing to open


def test_a_new_port_reopens_the_input(tmp_path, monkeypatch, fake_mido):
    _, client = _client(tmp_path, monkeypatch)
    client.post("/api/audio/beat-source", json={"beat_source": "midiclock", "midi_clock_port": "A 0"})
    client.post("/api/audio/beat-source", json={"beat_source": "midiclock", "midi_clock_port": "B 1"})
    assert [i.port for i in FakeInput.instances] == ["A 0", "B 1"]
    assert not FakeInput.instances[0].running and FakeInput.instances[1].running


def test_auto_without_a_port_opens_no_midi_input(tmp_path, monkeypatch, fake_mido):
    _, client = _client(tmp_path, monkeypatch)
    body = client.post("/api/audio/beat-source", json={"beat_source": "auto"}).json()
    assert body["beat_source"] == "auto"
    assert FakeInput.instances == [] and fake_mido.opened == []


def test_api_reports_mido_missing_cleanly(tmp_path, monkeypatch):
    monkeypatch.setattr(midi_clock, "mido", None)
    _, client = _client(tmp_path, monkeypatch)
    body = client.get("/api/audio/beat-source").json()
    midi = body["midi_clock"]
    assert midi["available"] is False and midi["ports"] == []
    assert "mido" in midi["error"]
    res = client.post(
        "/api/audio/beat-source", json={"beat_source": "midiclock", "midi_clock_port": "X 0"}
    )
    assert res.status_code == 200
    assert res.json()["midi_clock"]["available"] is False


def test_unknown_modes_are_still_refused(tmp_path, monkeypatch, fake_mido):
    _, client = _client(tmp_path, monkeypatch)
    for bad in ("midi", "clock", "ableton"):
        assert client.post("/api/audio/beat-source", json={"beat_source": bad}).status_code == 422
    assert FakeInput.instances == []
