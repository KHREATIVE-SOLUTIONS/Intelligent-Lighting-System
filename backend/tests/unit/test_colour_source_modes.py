"""#73: colour and energy source modes (colour_source.py).

* The settings: the modes, the manual palette, #72's role mapping to them, saved
  in palettes.json (a file from before #73 loads the same).
* follow_external and manual on the full #71 track at N = 2 and 3: never more
  than N hues on any frame, changes only where the #71 rule allows.
* follow_source energy from the video; local ignores it.
* The adapters: disabled with a reason when their dependency is missing, the
  Resolume OSC listener on a real localhost socket, receive only.
* The show-state message's new fields.
"""

from __future__ import annotations

import json
import socket
import struct
import sys
import time
import types

import numpy as np
import pytest

from app.services.effects import colour_source as CS
from app.services.effects import palette_cap as C
from app.services.effects import palettes as P
from app.services.effects import showstate as S
from app.services.demo.venue_presets import create_venue_rig
from app.services.effects.effects_engine import EffectsEngine

from .test_busking_parity import BAR_S, DT, FPS
from .test_palette_cap import TRACK, TrackShow, _frame_check
from .test_showstate_link import steady_wall_clock  # noqa: F401  (a fixture)

RED, GREEN, BLUE, WHITE = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)
ORANGE, CYAN, MAGENTA, YELLOW = (255, 128, 0), (0, 200, 255), (255, 0, 200), (255, 230, 0)


def split(*colours, h=36, w=64):
    frame = np.zeros((h, w, 3), dtype=np.uint8)
    edges = np.linspace(0, w, len(colours) + 1).astype(int)
    for c, a, b in zip(colours, edges, edges[1:]):
        frame[:, a:b] = c
    return frame


# --- the settings ---------------------------------------------------------------------------


def test_the_defaults_are_lead_and_local_and_the_71_settings_keep_their_shape():
    s = P.PaletteSettings()
    assert s.colour_source == "lead" and s.energy_source == "local" and s.role == "lead"
    assert s.manual_colours == CS.DEFAULT_MANUAL
    assert s.as_dict() == {"colour": "designed", "gobo": "off", "position": "looks", "cap": "3"}


def test_the_role_maps_to_the_sources_and_the_sources_give_the_role():
    s = P.PaletteSettings()
    s.set(role="follow")
    assert (s.colour_source, s.energy_source, s.role) == ("follow_vj", "follow_source", "follow")
    s.set(role="lead")
    assert (s.colour_source, s.energy_source, s.role) == ("lead", "local", "lead")
    s.set(colour_source="follow_vj")
    assert s.role == "follow" and s.energy_source == "local"     # the energy is its own selector
    for mode in ("follow_external", "manual", "lead"):
        s.set(colour_source=mode)
        assert s.role == "lead"
    # An explicit energy source wins over the role's.
    s.set(role="follow", energy_source="local")
    assert (s.colour_source, s.energy_source) == ("follow_vj", "local")
    # A role and a colour source that disagree: refused, nothing changes.
    before = (s.colour_source, s.energy_source, s.cap)
    for bad in ({"role": "follow", "colour_source": "manual"}, {"role": "lead", "colour_source": "follow_vj"},
                {"colour_source": "vj"}, {"colour_source": 1}, {"energy_source": "audio"},
                {"colour_source": "manual", "cap": 5}, {"manual_colours": ["#ff0000"]},
                {"manual_colours": ["#ff0000", "#00ff00", "#0000ff", "#ffff00"]},
                {"manual_colours": ["#ffffff", "#000000"]}, {"manual_colours": ["red", "#00ff00"]},
                {"manual_colours": [[0, 300, 0], "#00ff00"]}, {"manual_colours": [[0, True, 0], "#00ff00"]},
                {"manual_colours": "#ff0000"}):
        with pytest.raises(ValueError):
            s.set(**bad)
        assert (s.colour_source, s.energy_source, s.cap) == before, bad
    s.set(role="follow", colour_source="follow_vj")            # agreeing is fine


def test_manual_colours_take_hex_and_bytes():
    assert CS.parse_manual_colours(["#FF0000", [0, 255, 0], "#00f"]) == ("#ff0000", "#00ff00", "#0000ff")
    assert CS.parse_manual_colours(["ffffff", "#ff8000"]) == ("#ffffff", "#ff8000")   # one white is allowed


def test_the_modes_are_saved_with_the_palette_settings_and_an_old_file_loads(tmp_path):
    s = P.PaletteSettings()
    s.load(tmp_path)
    s.set(colour_source="manual", energy_source="follow_source", manual_colours=["#ff0000", "#00ff00", "#0000ff"])
    raw = json.loads((tmp_path / P.FILENAME).read_text())
    assert raw["colour_source"] == "manual" and raw["energy_source"] == "follow_source"
    assert raw["manual_colours"] == ["#ff0000", "#00ff00", "#0000ff"] and raw["role"] == "lead"
    again = P.PaletteSettings()
    again.load(tmp_path)
    assert again.source_dict() == s.source_dict()
    # A #72 file (role only): follow is the VJ's colours and energy.
    (tmp_path / P.FILENAME).write_text(json.dumps({"role": "follow", "cap": "2"}))
    old = P.PaletteSettings()
    old.load(tmp_path)
    assert (old.colour_source, old.energy_source, old.role, old.cap) == ("follow_vj", "follow_source", "follow", "2")
    # Bad values in the file are the defaults.
    (tmp_path / P.FILENAME).write_text(json.dumps({"colour_source": "x", "energy_source": 3,
                                                    "manual_colours": ["#ff0000"]}))
    bad = P.PaletteSettings()
    bad.load(tmp_path)
    assert (bad.colour_source, bad.energy_source, bad.manual_colours) == ("lead", "local", CS.DEFAULT_MANUAL)


# --- the full track: the cap and the change rule hold -------------------------------------------


# Each section's video: three colours and white, so more colours than a cap of 2.
SECTION_FRAMES = [split(RED, GREEN, BLUE, WHITE), split(ORANGE, CYAN, MAGENTA, WHITE),
                  split(YELLOW, BLUE, RED, WHITE), split(GREEN, MAGENTA, ORANGE, WHITE)]


def play(probe=None, cap="3", before_frame=None, after_section=None, **settings):
    manager, _ = create_venue_rig("club_night")
    show = TrackShow(manager)
    engine = show.engine
    engine.external_source = CS.ExternalSource(clock=lambda: float(engine.time), adapters=[])
    engine.set_strobe_safety(enabled=True)
    engine.set_smart_hits(enabled=True)
    engine.set_palettes(colour="library", gobo="auto", position="focus", cap=cap, **settings)
    for k, (section, energy, bass, bars) in enumerate(TRACK):
        drop = section == "drop"
        for _ in range(int(bars * BAR_S * FPS)):
            if before_frame is not None:
                before_frame(show, k)
            show.step(section, energy=energy, bass=bass, high=0.65 if drop else 0.3, flux=0.1 if drop else 0.05)
            if probe is not None:
                probe(show)
        if after_section is not None:
            after_section(show, k)
    return show


@pytest.mark.parametrize("n", [2, 3])
def test_follow_external_never_exceeds_the_cap_and_changes_only_on_section_and_drop_downbeats(n, steady_wall_clock):
    worst, faded, agree = [], [], []

    def video(show, k):
        engine = show.engine
        engine.external_source.feed_frame(SECTION_FRAMES[k % len(SECTION_FRAMES)], now=float(engine.time))

    show = play(_frame_check(n, worst, faded, agree), cap=str(n), before_frame=video,
                colour_source="follow_external")
    lead = play(cap=str(n))
    assert max(worst) <= n and max(worst) >= 2 and any(faded)
    got, want = show.engine.palette_cap.history, lead.engine.palette_cap.history
    # The video never makes or moves a change: the same kinds, sections and times as lead.
    assert [(c.kind, c.section, round(c.time, 4)) for c in got] == \
        [(c.kind, c.section, round(c.time, 4)) for c in want]
    externals = [c for c in got if c.palette == "external"]
    assert len(externals) >= 4
    for c in externals:
        assert len(c.keys) <= n and all(C.is_chromatic(k) for k in c.keys)   # never the white
    status = show.engine.colour_source_status()
    assert status["colour_source"] == "follow_external" and status["following"] is True
    assert show.engine.showstate_message()["following"] is True


@pytest.mark.parametrize("n", [2, 3])
def test_manual_never_exceeds_the_cap_holds_through_sections_and_a_new_pick_lands_on_a_downbeat(n, steady_wall_clock):
    worst, faded, agree = [], [], []
    first = ["#ff0000", "#00ff00", "#0000ff"]
    second = ["#ff8000", "#00c8ff", "#ff00c8"]

    def repick(show, k):
        if k == 3:                                        # after the buildup, mid-track
            show.engine.set_palettes(manual_colours=second)

    show = play(_frame_check(n, worst, faded, agree), cap=str(n), after_section=repick,
                colour_source="manual", manual_colours=first)
    assert max(worst) <= n and max(worst) >= 2
    history = show.engine.palette_cap.history
    want_first = C.CapPalette("x", "", tuple(CS.manual_keys(first))[:n])
    want_second = C.CapPalette("x", "", tuple(CS.manual_keys(second))[:n])
    picks = [c for c in history if c.kind == "manual"]
    assert len(picks) == 1
    pick = picks[0]
    assert pick.bars is not None and (pick.bars % 1.0) < C.DOWNBEAT_WINDOW       # on a downbeat
    for c in history:
        if c.kind == "turn":
            continue
        pal = C.CapPalette("x", "", c.keys)
        assert c.palette == "manual", c
        # Held through section changes (not swapped for a library scheme).
        assert pal.same_as(want_second if c.time >= pick.time else want_first), c


def test_switching_to_manual_mid_song_lands_on_the_next_downbeat():
    manager, _ = create_venue_rig("club_night")
    show = TrackShow(manager)
    engine = show.engine
    engine.set_palettes(colour="library", cap="2")
    for _ in range(int(2 * BAR_S * FPS)):
        show.step("verse", energy=0.45)
    engine.set_palettes(colour_source="manual", manual_colours=["#ff0000", "#00ff00"])
    for _ in range(int(2 * BAR_S * FPS)):
        show.step("verse", energy=0.45)
    last = engine.palette_cap.history[-1]
    assert last.kind == "manual" and (last.bars % 1.0) < C.DOWNBEAT_WINDOW
    assert sorted(round(h) for h in C.CapPalette("x", "", last.keys).hues()) == [0, 120]


# --- energy ------------------------------------------------------------------------------------


def _engine(**settings):
    engine = EffectsEngine()
    manager, _ = create_venue_rig("club_night")
    engine.set_fixture_manager(manager)
    engine.external_source = CS.ExternalSource(clock=lambda: float(engine.time), adapters=[])
    engine.set_palettes(**settings)
    return engine


def _run(engine, frames, energy, feed=None):
    for i in range(frames):
        if feed is not None:
            feed(engine, i)
        if i % 3 == 0:
            engine.update_audio(energy=energy, bass=0.4, mid=0.4, high=0.3, spectral_flux=0.05, bpm=128,
                                programme_level=0.6)
        engine.update(DT)


def flashing(engine, i):
    engine.external_source.feed_frame(split(WHITE) if i % 2 else split(RED, BLUE), now=float(engine.time))


def test_follow_source_energy_leans_toward_the_video_and_local_ignores_it():
    frames = int(8 * 2.0 * FPS)
    local = _engine(colour_source="follow_external")
    _run(local, frames, 0.30, feed=flashing)
    follow = _engine(colour_source="follow_external", energy_source="follow_source")
    _run(follow, frames, 0.30, feed=flashing)
    level = follow.external_source.follow_level(follow.time)
    assert level is not None and level > 0.8
    assert local.tier_input_energy() == pytest.approx(local.show_energy())
    assert local.busk_energy.name == "calm"
    assert follow.tier_input_energy() == pytest.approx(S.bias_energy(follow.show_energy(), level))
    assert follow.busk_energy.name == "mid"
    assert follow.colour_source_status()["energy_following"] is True
    # The published level stays the local one.
    assert follow.showstate_message()["energy"]["level"] == pytest.approx(follow.show_energy(), abs=1e-4)
    # Lead and manual have no source energy: follow_source is local there.
    for mode in ("lead", "manual"):
        e = _engine(colour_source=mode, energy_source="follow_source")
        _run(e, 60, 0.3, feed=flashing)
        assert e.source_level(e.time) is None
        assert e.tier_input_energy() == pytest.approx(e.show_energy())


def test_a_stale_external_source_is_no_longer_followed():
    engine = _engine(colour_source="follow_external", energy_source="follow_source")
    _run(engine, 30, 0.3, feed=flashing)
    assert engine.external_source.follow_keys(engine.time) is not None
    _run(engine, int((CS.STALE_S + 0.2) * FPS), 0.3)
    assert engine.external_source.follow_keys(engine.time) is None
    assert engine.palette_cap.follow_keys is None
    assert engine.tier_input_energy() == pytest.approx(engine.show_energy())
    assert engine.colour_source_status()["following"] is False


# --- the show-state message ----------------------------------------------------------------------


def test_the_message_carries_the_sources_and_the_minor_version():
    engine = _engine(colour_source="manual", energy_source="follow_source")
    _run(engine, 30, 0.3)
    msg = engine.showstate_message()
    assert msg["version"] == 1 and msg["version_minor"] == S.SCHEMA_VERSION_MINOR == 2    # 2 since #75
    assert msg["colour_source"] == "manual" and msg["energy_source"] == "follow_source"
    assert msg["role"] == "lead" and msg["following"] is False
    assert msg["palette"]["name"] == "manual"
    engine.set_palettes(role="follow")
    msg = engine.showstate_message()
    assert (msg["role"], msg["colour_source"], msg["energy_source"]) == ("follow", "follow_vj", "follow_source")
    assert json.loads(json.dumps(msg, allow_nan=False)) == msg


# --- the adapters --------------------------------------------------------------------------------


def test_spout_is_disabled_with_a_reason_when_spoutgl_is_missing(monkeypatch):
    monkeypatch.setitem(sys.modules, "SpoutGL", None)          # import SpoutGL raises ImportError
    monkeypatch.setattr(sys, "platform", "win32")
    a = CS.SpoutAdapter()
    status = a.status(0.0)
    assert status["enabled"] is False and status["running"] is False
    assert "SpoutGL" in status["reason"] and "not installed" in status["reason"]
    a.start(CS.ExternalSource(clock=lambda: 0.0, adapters=[]))
    assert a.running is False and a._thread is None
    monkeypatch.setattr(sys, "platform", "linux")
    assert "Windows only" in CS.SpoutAdapter().check()


def test_ndi_is_disabled_with_a_reason_when_the_binding_or_the_runtime_is_missing(monkeypatch):
    monkeypatch.setitem(sys.modules, "NDIlib", None)
    reason = CS.NdiAdapter().check()
    assert "NDIlib" in reason and "not installed" in reason
    no_runtime = types.ModuleType("NDIlib")
    no_runtime.initialize = lambda: False
    monkeypatch.setitem(sys.modules, "NDIlib", no_runtime)
    assert "NDI runtime was not found" in CS.NdiAdapter().check()
    broken = types.ModuleType("NDIlib")

    def boom():
        raise OSError("Processing.NDI.Lib.x64.dll not found")
    broken.initialize = boom
    monkeypatch.setitem(sys.modules, "NDIlib", broken)
    assert "failed to start" in CS.NdiAdapter().check()


def test_a_binding_that_fails_to_load_is_a_reason_not_a_crash(monkeypatch):
    import importlib

    real = importlib.import_module

    def failing(name, *a, **k):
        if name == "SpoutGL":
            raise RuntimeError("DLL load failed")
        return real(name, *a, **k)
    monkeypatch.setattr(CS.importlib, "import_module", failing)
    monkeypatch.setattr(sys, "platform", "win32")
    assert "failed to load" in CS.SpoutAdapter().check()


def test_with_every_optional_dependency_missing_follow_external_still_runs_on_osc(monkeypatch):
    monkeypatch.setitem(sys.modules, "SpoutGL", None)
    monkeypatch.setitem(sys.modules, "NDIlib", None)
    src = CS.ExternalSource(clock=lambda: 5.0,
                            adapters=[CS.SpoutAdapter(), CS.NdiAdapter(), CS.ResolumeOscAdapter(port=0)])
    try:
        src.ensure(True)
        by = {a["name"]: a for a in src.status(5.0)["adapters"]}
        assert by["spout"]["enabled"] is False and by["spout"]["reason"]
        assert by["ndi"]["enabled"] is False and by["ndi"]["reason"]
        assert by["resolume_osc"]["enabled"] is True and by["resolume_osc"]["running"] is True
        assert by["resolume_osc"]["detail"].startswith("UDP 127.0.0.1:")
    finally:
        src.ensure(False)
    assert all(not a.running for a in src.adapters)


# --- OSC -------------------------------------------------------------------------------------------


def _pad(b):
    return b + b"\0" * (4 - len(b) % 4)


def osc(address, *args):
    tags, data = ",", b""
    for a in args:
        if isinstance(a, float):
            tags += "f"
            data += struct.pack(">f", a)
        elif isinstance(a, int):
            tags += "i"
            data += struct.pack(">i", a)
        elif isinstance(a, tuple):
            tags += "r"
            data += bytes(a)
    return _pad(address.encode()) + _pad(tags.encode()) + data


def bundle(*messages):
    out = b"#bundle\0" + b"\0" * 8
    for m in messages:
        out += struct.pack(">i", len(m)) + m
    return out


def test_osc_packets_parse_and_bad_ones_are_refused():
    assert CS.parse_osc(osc("/a/b", 1, 0.5)) == [("/a/b", (1, 0.5))]
    assert CS.parse_osc(osc("/c", (255, 0, 0, 255))) == [("/c", ((255, 0, 0, 255),))]
    assert [m[0] for m in CS.parse_osc(bundle(osc("/x", 1.0), osc("/y", 2)))] == ["/x", "/y"]
    for bad in (b"", b"nope\0\0\0\0", osc("/a", 1)[:-2], b"#bundle\0" + b"\0" * 8 + struct.pack(">i", 99)):
        with pytest.raises(ValueError):
            CS.parse_osc(bad)


def test_resolume_colours_and_opacities_make_the_palette():
    st = CS.ResolumeOscState()
    take = lambda a, *args: st.take(a, args, 1.0)          # noqa: E731
    assert take("/composition/layers/1/video/effects/colorize/effect/color", (255, 0, 0, 255))
    assert take("/composition/layers/2/clips/1/video/source/solidcolor/color/red", 0.0)
    assert take("/composition/layers/2/clips/1/video/source/solidcolor/color/green", 1.0)
    assert take("/composition/layers/2/clips/1/video/source/solidcolor/color/blue", 0.0)
    assert take("/composition/layers/3/video/effects/hue/effect/hue", 2.0 / 3.0)     # blue
    assert take("/composition/layers/4/video/effects/tint/effect/color", 1.0, 1.0, 1.0)  # white: no hue
    assert not take("/composition/layers/1/clips/3/connect", 1)
    assert take("/composition/layers/1/video/opacity", 1.0)
    assert take("/composition/layers/2/video/opacity", 0.6)
    assert take("/composition/layers/3/video/opacity", 0.3)
    keys = st.keys(3)
    assert [round(C._hsv(k)[0]) for k in keys] == [0, 120, 240]               # most opaque first
    assert [round(C._hsv(k)[0]) for k in st.keys(2)] == [0, 120]
    take("/composition/layers/1/video/opacity", 0.0)                          # layer 1 faded out
    assert [round(C._hsv(k)[0]) for k in st.keys(3)] == [120, 240]
    take("/composition/video/opacity", 0.0)                                   # the master out: nothing
    assert st.keys(3) == ()


def test_the_resolume_listener_receives_on_localhost_and_never_sends():
    clock = {"t": 10.0}
    adapter = CS.ResolumeOscAdapter(port=0)
    src = CS.ExternalSource(clock=lambda: clock["t"], adapters=[adapter])
    try:
        src.ensure(True)
        assert adapter.running and adapter.bound_port
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tx:
            tx.sendto(b"junk", ("127.0.0.1", adapter.bound_port))
            tx.sendto(bundle(osc("/composition/layers/1/video/effects/colorize/effect/color", (0, 0, 255, 255)),
                             osc("/composition/layers/2/video/effects/colorize/effect/color", 1.0, 0.5, 0.0)),
                      ("127.0.0.1", adapter.bound_port))
            deadline = time.monotonic() + 5.0
            while src.follow_keys(clock["t"]) is None and time.monotonic() < deadline:
                time.sleep(0.01)
        keys = src.follow_keys(clock["t"])
        assert keys is not None and sorted(round(C._hsv(k)[0]) for k in keys) == [30, 240]
        assert adapter.refused == 1
        assert src.follow_level(clock["t"]) is None                         # OSC colours carry no energy
        assert src.status(clock["t"])["via"] == "resolume_osc"
        clock["t"] += CS.STALE_S + 0.5
        assert src.follow_keys(clock["t"]) is None                          # stale
    finally:
        src.ensure(False)
    assert not adapter.running and adapter._sock is None


def test_leaving_follow_external_does_not_stall_the_frame_and_it_restarts_at_once():
    """ensure(False) runs on the engine's frame thread: it must not wait out the listener's timeout."""
    clock = {"t": 1.0}
    adapter = CS.ResolumeOscAdapter(port=0)
    src = CS.ExternalSource(clock=lambda: clock["t"], adapters=[adapter])
    try:
        src.ensure(True)
        old = adapter._thread
        assert old is not None and old.is_alive()
        time.sleep(0.05)                                   # the listener is blocked in recvfrom
        t0 = time.perf_counter()
        src.ensure(False)
        assert time.perf_counter() - t0 < CS.Adapter.STOP_WAIT_S + 0.03
        old.join(timeout=0.2)
        assert not old.is_alive(), "closing the socket did not wake the listener"
        # Straight back on: a new listener, and an old thread can never clear its flag.
        src.ensure(True)
        assert adapter.running and adapter.bound_port
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tx:
            tx.sendto(osc("/composition/layers/1/video/effects/colorize/effect/color", (255, 0, 0, 255)),
                      ("127.0.0.1", adapter.bound_port))
            deadline = time.monotonic() + 5.0
            while src.follow_keys(clock["t"]) is None and time.monotonic() < deadline:
                time.sleep(0.01)
        assert src.follow_keys(clock["t"]) is not None and adapter.running and adapter.error is None
    finally:
        src.ensure(False)


def test_a_port_in_use_is_a_reason_not_a_crash():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as held:
        held.bind(("127.0.0.1", 0))
        port = held.getsockname()[1]
        adapter = CS.ResolumeOscAdapter(port=port)
        src = CS.ExternalSource(clock=lambda: 0.0, adapters=[adapter])
        src.ensure(True)
        try:
            status = adapter.status(0.0)
            assert status["running"] is False and "cannot listen" in status["error"]
        finally:
            src.ensure(False)


def test_frames_win_over_osc_while_both_are_fresh():
    src = CS.ExternalSource(clock=lambda: 0.0, adapters=[])
    src.feed_osc([("/composition/layers/1/video/effects/colorize/effect/color", (0, 0, 255, 255))], now=1.0)
    assert [round(C._hsv(k)[0]) for k in src.follow_keys(1.0)] == [240]
    src.feed_frame(split(RED, GREEN), now=1.5)
    assert sorted(round(C._hsv(k)[0]) for k in src.follow_keys(1.5)) == [0, 120]
    assert src.status(1.5)["via"] == "frames"
