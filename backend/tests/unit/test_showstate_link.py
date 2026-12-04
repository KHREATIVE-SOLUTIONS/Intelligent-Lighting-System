"""
#72: the show-state link with the VJ app
========================================

Publish: the message's shape and version, its rate, and that its palette is
the #71 rig palette on every frame of a track. Follow: the VJ app's colours
bias the palette choice (still at most N hues on every frame, still only on
section and drop downbeats, never repeating), its energy biases the tiers,
stale or malformed messages are ignored, and the beat clock stays local.
docs/SHOWSTATE_LINK.md.
"""

import ast
import inspect
import json
import math

import pytest

from app.services.demo.venue_presets import create_venue_rig
from app.services.effects import palette_cap as C
from app.services.effects import showstate as S
from app.services.effects.effects_engine import EffectsEngine

from .test_busking_parity import BAR_S, DT, FPS
from .test_palette_cap import TRACK, TrackShow, _frame_check

GREEN, ORANGE = [0, 255, 0], [255, 128, 0]          # 120 and 30 degrees: no library scheme has them
VJ_HUES = [120.0, 30.1]


@pytest.fixture
def steady_wall_clock(monkeypatch):
    """The beat clock adds the wall time since the last frame to each analysis
    block (`_beat_clock_observe`), so two runs of one show differ by how busy the
    machine is. Held still, twin runs are exactly comparable."""
    from app.services.effects import effects_engine as EE

    monkeypatch.setattr(EE.time, "monotonic", lambda: 1000.0)


def vj_message(keys=(GREEN, ORANGE), level=None, tier=None, **extra):
    msg = {"type": "showstate", "version": 1, "source": "vj"}
    if keys is not None:
        msg["palette"] = {"keys": [list(k) for k in keys]}
    energy = {}
    if level is not None:
        energy["level"] = level
    if tier is not None:
        energy["tier"] = tier
    if energy:
        msg["energy"] = energy
    msg.update(extra)
    return msg


def play(colour="designed", cap="3", role="lead", probe=None, before_frame=None, rig="club_night"):
    manager, _ = create_venue_rig(rig)
    show = TrackShow(manager)
    engine = show.engine
    engine.set_strobe_safety(enabled=True)
    engine.set_smart_hits(enabled=True)
    engine.set_palettes(colour=colour, gobo="auto", position="focus", cap=cap, role=role)
    for section, energy, bass, bars in TRACK:
        drop = section == "drop"
        for _ in range(int(bars * BAR_S * FPS)):
            if before_frame is not None:
                before_frame(show)
            show.step(section, energy=energy, bass=bass, high=0.65 if drop else 0.3, flux=0.1 if drop else 0.05)
            if probe is not None:
                probe(show)
    return show


# --- publish ---------------------------------------------------------------------------


TOP_KEYS = {"type", "version", "source", "seq", "t", "role", "following", "palette", "energy", "section",
            "drop", "drop_anticipation", "clock",
            "version_minor", "colour_source", "energy_source"}          # #73, minor version 1


def test_the_message_has_the_documented_shape_and_version():
    show = play()
    engine = show.engine
    msg = engine.showstate_message(7)
    assert set(msg) == TOP_KEYS
    assert msg["type"] == "showstate" and msg["version"] == S.SCHEMA_VERSION == 1
    assert msg["source"] == "lighting" and msg["seq"] == 7 and msg["role"] == "lead"
    assert msg["following"] is False
    assert set(msg["palette"]) == {"keys", "name", "turn", "cap", "crossfading", "source"}
    assert set(msg["energy"]) == {"tier", "tier_index", "level", "relative"}
    assert set(msg["drop_anticipation"]) == {"coming", "confidence", "seconds_to_drop"}
    assert set(msg["clock"]) == {"bpm", "beat_phase", "bar_phase", "beat_count", "bar_count", "locked"}
    keys = msg["palette"]["keys"]
    assert 1 <= len(keys) <= 3
    assert all(len(k) == 3 and all(isinstance(c, int) and 0 <= c <= 255 for c in k) for k in keys)
    assert msg["energy"]["tier"] in S.TIERS and msg["energy"]["tier_index"] == S.TIERS.index(msg["energy"]["tier"])
    assert 0.0 <= msg["energy"]["level"] <= 1.0
    assert msg["section"] == "outro" and msg["drop"] is False
    clock = msg["clock"]
    assert clock["bpm"] == pytest.approx(60.0 / engine._clock_period, abs=0.01)
    assert 0.0 <= clock["beat_phase"] < 1.0 and 0.0 <= clock["bar_phase"] < 1.0
    assert clock["beat_count"] == math.floor(engine._clock_beats)
    assert clock["locked"] is True
    # Plain JSON: no NaN, nothing numpy.
    assert json.loads(json.dumps(msg, allow_nan=False)) == msg


def test_the_palette_published_is_the_71_palette_on_every_frame_and_drops_are_flagged():
    seen = {"frames": 0, "drop": 0, "names": set()}

    def probe(show):
        engine = show.engine
        msg = engine.showstate_message()
        cap = engine.palette_cap
        assert msg["palette"]["source"] == "cap"
        assert msg["palette"]["keys"] == [S.rgb8(k) for k in cap.palette.keys]
        assert msg["palette"]["name"] == cap.palette.name and msg["palette"]["turn"] == cap.turn
        assert msg["palette"]["cap"] == 2
        assert msg["palette"]["crossfading"] == cap.crossfading(engine.time)
        assert len(msg["palette"]["keys"]) <= 2
        assert msg["section"] == engine._rebuild_section
        if engine._rebuild_section == "drop":
            assert msg["drop"] is True
            seen["drop"] += 1
        seen["frames"] += 1
        seen["names"].add(cap.palette.name)

    play(colour="library", cap="2", probe=probe)
    assert seen["drop"] > 0 and len(seen["names"]) >= 5


def test_with_the_cap_off_the_frames_own_main_hues_are_published():
    show = play(cap="off")
    msg = show.engine.showstate_message()
    assert msg["palette"]["source"] == "frame" and msg["palette"]["cap"] is None
    assert 1 <= len(msg["palette"]["keys"]) <= 3


class FakeClock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def test_the_rate_is_30_a_second_on_a_monotonic_deadline_and_never_bursts():
    clock = FakeClock()
    pacer = S.Pacer(clock=clock)
    sent = 0
    for _ in range(2000):                  # polled at 1 kHz for 2 s
        if pacer.due():
            sent += 1
        clock.t += 0.001
    assert sent == 60
    # A sender that falls behind by a second sends once, then keeps the rate: no catch-up burst.
    clock.t += 1.0
    burst = sum(pacer.due() for _ in range(10))
    assert burst == 1
    assert 0.0 < pacer.wait_s() <= 1.0 / 30.0 + 1e-9
    assert S.RATE_HZ == 30.0


# --- follow: the palette -----------------------------------------------------------------


def test_follow_palette_takes_the_vj_colours_within_the_cap_and_never_repeats():
    vj = [tuple(c / 255 for c in GREEN), tuple(c / 255 for c in ORANGE), (0.0, 0.0, 1.0)]
    pal = C.follow_palette(vj, "verse", 1, 2, avoid=None)
    assert pal is not None and len(pal.keys) == 2
    assert sorted(round(h) for h in pal.hues()) == [30, 120]
    # The same colours again for a musical change: the nearest library scheme instead.
    again = C.follow_palette(vj, "verse", 1, 2, avoid=pal)
    assert again is not None and not again.same_as(pal)
    assert again.name in {s.name for s in C.palettes.COLOUR_SCHEMES}
    lead = C.library_palette("verse", 1, 2, avoid=pal)
    assert C.hue_match(pal.hues(), again.hues()) <= C.hue_match(pal.hues(), lead.hues())
    # White or black only: no hue to follow, the change takes its own palette.
    assert C.follow_palette([(1.0, 1.0, 1.0), (0.0, 0.0, 0.0)], "verse", 1, 3, avoid=None) is None


def _changes(show):
    return [c for c in show.engine.palette_cap.history]


@pytest.mark.parametrize("n", [2, 3])
def test_follow_biases_the_palette_toward_the_vj_but_the_cap_and_change_rule_hold(n, steady_wall_clock):
    worst, faded, agree = [], [], []
    check = _frame_check(n, worst, faded, agree)

    def feed(show):
        assert show.engine.showstate_receive(vj_message())

    follow = play(colour="library", cap=str(n), role="follow", probe=check, before_frame=feed)
    lead = play(colour="library", cap=str(n))
    assert max(worst) <= n and any(faded)

    got, want = _changes(follow), _changes(lead)
    # An incoming colour never makes or moves a change: the same kinds, sections and times.
    assert [(c.kind, c.section, round(c.time, 4)) for c in got] == \
        [(c.kind, c.section, round(c.time, 4)) for c in want]
    # Never the last palette.
    for a, b in zip(got, got[1:]):
        if b.kind in ("section", "drop"):
            assert not C.CapPalette("b", "", b.keys).same_as(C.CapPalette("a", "", a.keys)), (a, b)
    # Nearer the VJ's colours than the lead show, and the VJ's own colours land.
    def nearness(changes):
        scores = [C.hue_match(VJ_HUES[:n], C.CapPalette("x", "", c.keys).hues())
                  for c in changes if c.kind != "turn"]
        return sum(scores) / len(scores)
    assert nearness(got) < nearness(want) - 20.0, (nearness(got), nearness(want))
    assert any(c.palette == "follow" for c in got)
    assert follow.engine.showstate_message()["following"] is True


def test_the_idle_look_keeps_its_own_colour_in_follow():
    cap = C.PaletteCap()
    cap.follow_keys = (tuple(c / 255 for c in GREEN),)
    cap.request_palette("verse", 1, [(1.0, 0.0, 0.0)], drop=False, now=0.0)
    cap.step(0.0, 0.0, 0.5)
    assert cap.palette.name == "follow"
    cap.request_palette("idle", 0, [(1.0, 0.6, 0.2)], drop=False, now=1.0, name="idle", kind="idle")
    cap.step(1.0, 0.5, 0.5)
    assert cap.palette.name == "idle"


# --- follow: the energy -----------------------------------------------------------------


def _energy_engine(role):
    engine = EffectsEngine()
    manager, _ = create_venue_rig("club_night")
    engine.set_fixture_manager(manager)
    engine.set_palettes(role=role)
    return engine


def _run(engine, frames, energy, feed=None):
    for i in range(frames):
        if feed is not None:
            feed(engine)
        if i % 3 == 0:
            engine.update_audio(energy=energy, bass=0.4, mid=0.4, high=0.3, spectral_flux=0.05, bpm=128,
                                programme_level=0.6)
        engine.update(DT)


def test_bias_energy_moves_part_of_the_way():
    assert S.bias_energy(0.3, None) == 0.3
    assert S.bias_energy(0.3, 0.9) == pytest.approx(0.6)
    assert S.bias_energy(0.3, 0.9, weight=1.0) == pytest.approx(0.9)
    assert S.bias_energy(0.8, 0.0) == pytest.approx(0.4)
    assert S.bias_energy(float("nan"), 0.5) == pytest.approx(0.25)


def test_follow_biases_the_energy_tier_toward_the_vj_and_publishes_its_own():
    frames = int(8 * 2.0 * FPS)                      # 16 s: several bars
    lead = _energy_engine("lead")
    _run(lead, frames, 0.30, feed=lambda e: e.showstate_receive(vj_message(keys=None, level=0.95)))
    follow = _energy_engine("follow")
    _run(follow, frames, 0.30, feed=lambda e: e.showstate_receive(vj_message(keys=None, level=0.95)))
    assert lead.busk_energy.name == "calm"
    assert lead.tier_input_energy() == pytest.approx(lead.show_energy())
    assert follow.tier_input_energy() == pytest.approx(S.bias_energy(follow.show_energy(), 0.95))
    assert follow.busk_energy.name == "mid"
    # The message carries the local, unbiased energy (the two apps must not echo).
    assert follow.showstate_message()["energy"]["level"] == pytest.approx(follow.show_energy(), abs=1e-4)
    assert lead.showstate_link.ignored_lead > 0 and lead.showstate_link.accepted == 0

    # A tier alone is taken at its level.
    calm = _energy_engine("follow")
    _run(calm, frames, 0.80, feed=lambda e: e.showstate_receive(vj_message(keys=None, tier="calm")))
    assert calm.tier_input_energy() == pytest.approx(S.bias_energy(calm.show_energy(), S.TIER_LEVELS["calm"]))
    assert calm.busk_energy.name == "mid"


# --- follow: what is ignored ----------------------------------------------------------------


BAD = [
    None, [], "showstate", 3,
    {**vj_message(), "type": "state"},
    {**vj_message(), "version": 2},
    {**vj_message(), "version": True},
    {**vj_message(), "version": "1"},
    {**vj_message(), "source": "lighting"},          # our own message, echoed back
    {**vj_message(), "source": ""},
    {k: v for k, v in vj_message().items() if k != "source"},
    vj_message(keys=None),                            # nothing to follow
    vj_message(keys=[]),
    vj_message(keys=[[0, 255]]),
    vj_message(keys=[[0, 255, 256]]),
    vj_message(keys=[[0, -1, 0]]),
    vj_message(keys=[[0, True, 0]]),
    vj_message(keys=[[0, "255", 0]]),
    vj_message(keys=[[0, float("nan"), 0]]),
    vj_message(keys=[[0, float("inf"), 0]]),
    vj_message(keys=[GREEN] * 9),
    {**vj_message(), "palette": [GREEN]},
    vj_message(keys=None, level=1.5),
    vj_message(keys=None, level=float("nan")),
    vj_message(keys=None, level=True),
    vj_message(keys=None, tier="loud"),
    {**vj_message(), "energy": 0.5},
]


@pytest.mark.parametrize("bad", BAD, ids=range(len(BAD)))
def test_a_malformed_message_is_refused_and_the_last_good_one_stands(bad):
    link = S.ShowStateLink()
    assert link.receive(vj_message(level=0.5), 10.0, S.ROLE_FOLLOW)
    good = link.last
    assert not link.receive(bad, 10.5, S.ROLE_FOLLOW)
    assert link.last is good and link.refused == 1 and link.last_error
    assert link.follow_keys(10.5) == good.keys


def test_an_oversized_message_is_refused_unread():
    link = S.ShowStateLink()
    assert not link.receive(vj_message(), 0.0, S.ROLE_FOLLOW, size=S.MAX_MESSAGE_BYTES + 1)
    assert link.refused == 1 and link.last is None


def test_lead_ignores_everything_sent():
    link = S.ShowStateLink()
    assert not link.receive(vj_message(), 0.0, S.ROLE_LEAD)
    assert link.last is None and link.ignored_lead == 1 and link.refused == 0


def test_a_stale_show_state_is_no_longer_followed():
    engine = _energy_engine("follow")
    _run(engine, 30, 0.3)
    assert engine.showstate_receive(vj_message(level=0.95))
    t0 = engine.time
    assert engine.showstate_link.follow_keys(t0) is not None
    assert engine.tier_input_energy() != pytest.approx(engine.show_energy())
    _run(engine, int((S.STALE_S + 0.2) * FPS), 0.3)
    assert engine.time - t0 > S.STALE_S
    assert engine.showstate_link.follow_keys(engine.time) is None
    assert engine.palette_cap.follow_keys is None
    assert engine.tier_input_energy() == pytest.approx(engine.show_energy())
    assert engine.showstate_status()["following"] is False
    assert engine.showstate_message()["following"] is False


def test_extra_fields_are_allowed_and_the_parse_keeps_bytes_as_0_to_1():
    got = S.parse_incoming(vj_message(keys=[[255, 0, 51]], level=0.4, clip="x", clock={"bpm": 90}), 5.0)
    assert got.keys == ((1.0, 0.0, 0.2),) and got.level == 0.4 and got.received_at == 5.0


# --- the beat clock stays local --------------------------------------------------------------


def test_a_followed_show_state_never_moves_the_beat_clock(steady_wall_clock):
    clockish = vj_message(level=0.9, clock={"bpm": 90.0, "beat_phase": 0.5, "bar_phase": 0.75,
                                             "beat_count": 999, "locked": True}, bpm=90.0)
    def pulsed(engine, feed=None):
        # A kick at 128 BPM: the clock locks to it, so a moved clock would show.
        beat_s, beat, n = 60.0 / 128.0, 0, 0
        for i in range(1500):
            if feed is not None:
                feed(engine)
            if i % 3 == 0:
                t = i * DT
                on = t - beat * beat_s >= 0.0
                if on:
                    beat += 1
                    n += 1
                engine.update_audio(energy=0.9 if on else 0.25, bass=0.9 if on else 0.2, mid=0.4, high=0.3,
                                    is_beat=on, beat_number=n, spectral_flux=0.4 if on else 0.02, bpm=128,
                                    programme_level=0.6, tempo_confidence=0.9)
            engine.update(DT)

    quiet = _energy_engine("follow")
    fed = _energy_engine("follow")
    pulsed(quiet)
    pulsed(fed, feed=lambda e: e.showstate_receive(clockish))
    assert fed.showstate_link.accepted == 1500
    assert fed._clock_locked, "the clock never locked: the comparison would be of an idle clock"
    assert 60.0 / fed._clock_period == pytest.approx(128.0, abs=3.0)      # the music's tempo, not the 90 sent
    for name in ("_clock_period", "_clock_beats", "_clock_bar_offset", "_clock_locked", "beat_phase", "bar_phase"):
        assert getattr(fed, name) == getattr(quiet, name), name
    # And nothing in the link's code writes one of the engine's clock fields.
    tree = ast.parse(inspect.getsource(S))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for t in targets:
                if isinstance(t, ast.Attribute):
                    assert not t.attr.startswith("_clock") and t.attr not in ("beat_phase", "bar_phase"), t.attr
