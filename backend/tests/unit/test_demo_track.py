"""
The built-in demo track: what it is, and what the live analysis hears in it.

The demo track has to stand in for a DJ feed at a venue where none is plugged
in yet, so it is judged by the same analyser the capture device feeds, at the
sample rate and chunk size the box is configured for.
"""

import threading
import time

import numpy as np
import pytest

from app.core.config import settings
from app.services.audio.audio_analyzer import AudioAnalyzer
from app.services.audio.demo_track import (
    DEMO_ARRANGEMENT,
    DEMO_BPM,
    DemoTrackSource,
    render_demo_track,
)

SR = settings.AUDIO_SAMPLE_RATE
CHUNK = settings.AUDIO_CHUNK_SIZE


@pytest.fixture(scope="module")
def track():
    return render_demo_track(SR)


# ---------------------------------------------------------------------------
# The render
# ---------------------------------------------------------------------------

def test_the_render_is_deterministic(track):
    again = render_demo_track(SR)
    assert np.array_equal(track.samples, again.samples)
    assert not np.array_equal(track.samples, render_demo_track(SR, seed=7).samples)


def test_the_render_is_the_arrangement_at_128_bpm(track):
    bars = sum(b for _, b in DEMO_ARRANGEMENT)
    assert track.bpm == DEMO_BPM == 128.0
    assert track.duration_s == pytest.approx(bars * 4 * 60.0 / 128.0, abs=0.01)
    assert [name for name, _ in track.sections] == [name for name, _ in DEMO_ARRANGEMENT]
    # Every section starts on a bar line.
    bar_n = 4 * 60.0 / 128.0 * SR
    for _, start in track.sections:
        assert (start / bar_n) == pytest.approx(round(start / bar_n), abs=1e-3)


def test_the_render_is_mastered_and_finite(track):
    assert track.samples.dtype == np.float32
    assert np.all(np.isfinite(track.samples))
    assert float(np.max(np.abs(track.samples))) == pytest.approx(0.35, abs=1e-3)


def test_the_drop_is_louder_than_the_intro(track):
    starts = dict((name, start) for name, start in reversed(track.sections))  # first of each
    intro = track.samples[starts["intro"]: starts["build"]]
    drop_start = starts["drop"]
    drop = track.samples[drop_start: drop_start + len(intro)]
    rms = lambda x: float(np.sqrt(np.mean(np.square(x))))  # noqa: E731
    assert rms(drop) > 1.5 * rms(intro)


def test_section_at_follows_the_arrangement_and_wraps(track):
    assert track.section_at(0) == "intro"
    build = dict((n, s) for n, s in reversed(track.sections))["build"]
    assert track.section_at(build + 10) == "build"
    assert track.section_at(len(track.samples) + 5) == "intro"


# ---------------------------------------------------------------------------
# What the live analysis hears
# ---------------------------------------------------------------------------

async def _analyse(samples, seconds):
    # The analyser reads wall clocks for beat spacing; offline it runs many
    # times faster than real time, so run it on the musical suite's virtual
    # clock, advanced one chunk period per chunk, as the live device would.
    from tests.musical.metrics import _Clock, virtual_clock

    clock = _Clock()
    clock.t = 0.0
    analyzer = AudioAnalyzer()
    analyzer.set_sample_rate(SR)
    bpms, beats = [], 0
    n = int(seconds * SR)
    with virtual_clock(clock):
        for start in range(0, n - CHUNK + 1, CHUNK):
            clock.t += CHUNK / SR
            result = await analyzer.process_chunk(samples[start:start + CHUNK])
            bpms.append(float(result["beat"]["bpm"]))
            beats += bool(result["beat"]["is_beat"])
    return analyzer, bpms, beats


async def test_the_live_analysis_counts_128_bpm(track):
    seconds = 40.0
    analyzer, bpms, beats = await _analyse(track.samples, seconds)

    settled = np.median(bpms[len(bpms) // 2:])
    assert settled == pytest.approx(128.0, rel=0.03), f"read {settled:.1f} BPM"
    assert analyzer.tempo_bpm == pytest.approx(128.0, rel=0.03)
    # Beats reported at roughly the tempo: 128 BPM is 2.13 a second.
    expected = seconds * 128.0 / 60.0
    assert 0.6 * expected <= beats <= 1.4 * expected, f"{beats} beats in {seconds:.0f} s"


# ---------------------------------------------------------------------------
# The real-time source
# ---------------------------------------------------------------------------

class _Recorder:
    def __init__(self):
        self.calls = []
        self.lock = threading.Lock()

    def __call__(self, chunk, sample_rate=None, source=None):
        with self.lock:
            self.calls.append((chunk, sample_rate, source))


def test_next_chunk_walks_the_track_and_wraps(track):
    source = DemoTrackSource(_Recorder(), sample_rate=SR, chunk_size=CHUNK)
    source._track = track
    first = source.next_chunk()
    assert np.array_equal(first, track.samples[:CHUNK])
    source._position = len(track.samples) - 10
    wrapped = source.next_chunk()
    assert len(wrapped) == CHUNK
    assert np.array_equal(wrapped[:10], track.samples[-10:])
    assert np.array_equal(wrapped[10:], track.samples[: CHUNK - 10])


def test_the_source_plays_tagged_chunks_in_real_time_and_stops_cleanly(track):
    recorder = _Recorder()
    source = DemoTrackSource(recorder, sample_rate=SR, chunk_size=CHUNK)
    source._track = track

    assert source.start() is True
    assert source.start() is False  # already playing
    time.sleep(0.5)
    assert source.get_status()["playing"] is True
    assert source.stop() is True
    count = len(recorder.calls)
    time.sleep(0.15)

    assert source.is_running is False
    assert source.stop() is False  # already stopped
    assert len(recorder.calls) == count, "a chunk arrived after stop() returned"
    # About 0.5 s of audio, paced, not a burst: 2048 / 44100 is 46 ms a chunk.
    period = CHUNK / SR
    assert 0.5 / period * 0.5 <= count <= 0.5 / period * 1.6 + 1
    chunk, rate, tag = recorder.calls[0]
    assert rate == SR and tag == "demo" and len(chunk) == CHUNK
    assert source.get_status()["playing"] is False


def test_the_gate_sets_live_aside_only_while_the_demo_plays(track):
    source = DemoTrackSource(_Recorder(), sample_rate=SR, chunk_size=CHUNK)
    source._track = track
    assert source.admits("live") is True
    assert source.admits("demo") is False  # a stray demo chunk after stop
    source.start()
    try:
        assert source.admits("live") is False
        assert source.admits("demo") is True
    finally:
        source.stop()
    assert source.admits("live") is True  # back to the live device
    assert source.admits("demo") is False


# ---------------------------------------------------------------------------
# The API
# ---------------------------------------------------------------------------

class _FakeCapture:
    is_running = True
    device_name = "Line In (USB Audio CODEC)"


class _FakeEngine:
    def __init__(self):
        self.stopped_on_purpose = 0
        self.config = type("C", (), {"accessibility_mode": ""})()

    def audio_input_stopped(self):
        self.stopped_on_purpose += 1

    def set_strobe_layer_enabled(self, on):
        pass

    def enable_pro_lighting(self, on):
        pass

    def set_section(self, *a, **k):
        pass


@pytest.fixture
def demo_box(track, monkeypatch):
    from app.main import app

    recorder = _Recorder()
    source = DemoTrackSource(recorder, sample_rate=SR, chunk_size=CHUNK)
    source._track = track
    source.recorder = recorder
    engine = _FakeEngine()
    monkeypatch.setattr(app.state, "demo_track", source, raising=False)
    monkeypatch.setattr(app.state, "audio_capture", _FakeCapture(), raising=False)
    monkeypatch.setattr(app.state, "effects_engine", engine, raising=False)
    source.engine = engine
    yield source
    source.stop()


async def test_the_demo_endpoint_starts_and_stops_and_hands_back_to_live(client, demo_box):
    status = (await client.get("/api/audio/demo/status")).json()
    assert status["playing"] is False and status["feeding"] == "live"

    started = await client.post("/api/audio/demo/start")
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["status"] == "started" and body["playing"] is True
    assert body["feeding"] == "demo" and body["bpm"] == 128.0
    assert demo_box.engine.config.auto_mode is True  # armed as for live audio
    assert (await client.post("/api/audio/demo/start")).json()["status"] == "already_playing"

    time.sleep(0.2)
    assert demo_box.recorder.calls, "no demo chunk reached the handler"

    stopped = (await client.post("/api/audio/demo/stop")).json()
    assert stopped["status"] == "stopped" and stopped["playing"] is False
    assert stopped["feeding"] == "live"
    assert stopped["live_device"] == _FakeCapture.device_name
    # A live device is there to hand back to: not an input stop.
    assert demo_box.engine.stopped_on_purpose == 0
    assert demo_box.admits("live") is True
    assert (await client.post("/api/audio/demo/stop")).json()["status"] == "not_playing"


async def test_stopping_the_demo_with_no_live_feed_is_an_input_stop(client, demo_box, monkeypatch):
    from app.main import app

    monkeypatch.setattr(app.state, "audio_capture", None, raising=False)
    await client.post("/api/audio/demo/start")
    stopped = (await client.post("/api/audio/demo/stop")).json()
    assert stopped["feeding"] is None
    assert demo_box.engine.stopped_on_purpose == 1


def test_the_demo_controls_need_an_operator(monkeypatch):
    from app import main

    monkeypatch.setattr(main.settings, "AUTH_ENABLED", True)
    assert main.route_requires_auth("POST", "/api/audio/demo/start") is True
    assert main.route_requires_auth("POST", "/api/audio/demo/stop") is True
