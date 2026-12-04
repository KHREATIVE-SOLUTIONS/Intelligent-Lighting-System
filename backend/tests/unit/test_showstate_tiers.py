"""
#75: the show-state energy tiers are the approved v1 tiers
=========================================================

The published tier is calm under 0.30, mid from 0.30, high from 0.55 and peak
from 0.80 or whenever a drop is active, read from the published level, with a
0.03 band going down so it does not flicker. A followed VJ may send `peak`.
dimmer_auto's own three tiers (`busk_energy`) are not touched.
docs/SHOWSTATE_LINK.md.
"""

import importlib.util
import json
from pathlib import Path

import pytest

from app.services.effects import busking
from app.services.effects import showstate as S

from .test_showstate_link import _energy_engine, _run, play, vj_message
from .test_busking_parity import FPS

REPO = Path(__file__).resolve().parents[3]


# --- the classifier ------------------------------------------------------------------------


def test_the_tiers_and_lines_are_the_approved_ones():
    assert S.TIERS == ("calm", "mid", "high", "peak")
    assert S.TIER_LINES == (0.30, 0.55, 0.80)
    assert S.TIER_HYSTERESIS == pytest.approx(0.03)


@pytest.mark.parametrize("level, want", [
    (0.0, "calm"), (0.29, "calm"), (0.2999, "calm"),
    (0.30, "mid"), (0.54, "mid"), (0.5499, "mid"),
    (0.55, "high"), (0.79, "high"), (0.7999, "high"),
    (0.80, "peak"), (1.0, "peak"),
])
def test_each_boundary_from_a_fresh_start(level, want):
    assert S.TIERS[S.classify_tier(level)] == want
    tier = S.ShowTier()
    assert tier.tier is None and tier.name is None
    assert S.TIERS[tier.observe(level)] == want and tier.name == want


@pytest.mark.parametrize("level", [0.0, 0.05, 0.29, 0.30, 0.54, 0.55, 0.79])
def test_a_drop_is_peak_whatever_the_level(level):
    assert S.TIERS[S.classify_tier(level, drop=True)] == "peak"
    assert S.ShowTier().observe(level, drop=True) == 3


def test_after_a_drop_the_tier_is_the_levels_again_at_once():
    tier = S.ShowTier()
    assert tier.observe(0.40) == 1
    for _ in range(30):
        assert tier.observe(0.40, drop=True) == 3
    assert tier.level_tier == 1                       # tracked underneath the drop
    assert tier.observe(0.40) == 1                    # not a held peak
    # A drop from nothing, then quiet: calm, with no walk down through high and mid.
    tier = S.ShowTier()
    assert tier.observe(0.05, drop=True) == 3
    assert tier.observe(0.05) == 0


@pytest.mark.parametrize("line, start", [(0.30, 1), (0.55, 2), (0.80, 3)])
def test_going_down_a_tier_is_left_only_003_under_its_line(line, start):
    tier = S.ShowTier()
    assert tier.observe(line + 0.01) == start
    assert tier.observe(line - 0.001) == start         # just under the line: held
    assert tier.observe(line - 0.02) == start          # inside the band: held
    assert tier.observe(line - 0.04) == start - 1      # under the band: down one
    # Going up there is no band: the line itself brings it back.
    assert tier.observe(line - 0.001) == start - 1
    assert tier.observe(line) == start


def test_hysteresis_going_down_at_the_named_values():
    tier = S.ShowTier()
    assert tier.observe(0.56) == 2
    assert tier.observe(0.53) == 2                     # a fresh 0.53 is mid
    assert S.classify_tier(0.53) == 1
    assert tier.observe(0.51) == 1
    assert tier.observe(0.28) == 1 and S.classify_tier(0.28) == 0
    assert tier.observe(0.26) == 0
    assert tier.observe(0.85) == 3
    assert tier.observe(0.78) == 3 and S.classify_tier(0.78) == 2
    assert tier.observe(0.76) == 2


def test_a_level_sitting_on_a_line_does_not_flicker():
    tier = S.ShowTier()
    seen = [tier.observe(0.56 if i % 2 else 0.54) for i in range(200)]
    assert seen[0] == 1 and set(seen[1:]) == {2}       # one change, up, then held
    plain = [S.classify_tier(0.56 if i % 2 else 0.54) for i in range(200)]
    assert sum(a != b for a, b in zip(plain, plain[1:])) == 199   # what the band prevents


def test_a_big_fall_lands_in_one_step_and_the_same_level_answers_the_same():
    tier = S.ShowTier()
    assert tier.observe(0.95) == 3
    assert tier.observe(0.10) == 0
    assert tier.observe(0.95) == 3
    assert tier.observe(0.40) == 1
    assert [tier.observe(0.53) for _ in range(5)] == [1] * 5      # asked twice: the same
    tier.reset()
    assert tier.tier is None and tier.level_tier is None


@pytest.mark.parametrize("level, want", [(float("nan"), 0), (None, 0), ("x", 0), (-1.0, 0),
                                         (float("inf"), 0), (7.0, 3)])
def test_a_bad_level_is_never_an_error(level, want):
    assert S.classify_tier(level) == want
    assert S.classify_tier(level, False, 3) in (0, 3)


# --- the published message -------------------------------------------------------------------


def test_a_new_engine_publishes_a_tier_before_its_first_frame():
    engine = _energy_engine("lead")
    energy = engine.showstate_message()["energy"]
    assert energy["tier"] == "calm" and energy["tier_index"] == 0
    assert engine.showstate_message()["version_minor"] == S.SCHEMA_VERSION_MINOR == 2
    assert engine.showstate_message()["version"] == 1


@pytest.mark.parametrize("energy, want", [(0.10, "calm"), (0.40, "mid"), (0.60, "high"), (0.90, "peak")])
def test_the_message_carries_the_approved_tier_of_its_own_level(energy, want):
    engine = _energy_engine("lead")
    _run(engine, int(4 * 2.0 * FPS), energy)
    msg = engine.showstate_message()
    assert msg["energy"]["level"] == pytest.approx(energy, abs=1e-4)
    assert msg["energy"]["tier"] == want
    assert msg["energy"]["tier_index"] == S.TIERS.index(want)
    assert msg["drop"] is False
    assert json.loads(json.dumps(msg, allow_nan=False)) == msg


def test_the_dimmers_own_tiers_are_not_the_published_ones_and_are_not_touched():
    assert tuple(busking.TIERS) == ("calm", "mid", "high")           # the dimmer's three, as before
    quiet = _energy_engine("lead")
    asked = _energy_engine("lead")
    frames = int(8 * 2.0 * FPS)
    _run(quiet, frames, 0.60)
    _run(asked, frames, 0.60, feed=lambda e: e.showstate_message())
    # 0.60 is high on the approved lines and mid on the dimmer's (its high starts at 0.70).
    assert asked.showstate_message()["energy"]["tier"] == "high"
    assert asked.busk_energy.name == "mid"
    # Publishing every frame changed nothing the dimmer reads.
    assert asked.busk_energy.name == quiet.busk_energy.name
    assert asked.busk_energy.tier == quiet.busk_energy.tier
    assert asked.busk_energy.bar_energy == quiet.busk_energy.bar_energy
    assert asked.tier_input_energy() == quiet.tier_input_energy()


def test_in_follow_the_published_tier_is_still_the_local_levels():
    follow = _energy_engine("follow")
    _run(follow, int(8 * 2.0 * FPS), 0.20, feed=lambda e: e.showstate_receive(vj_message(keys=None, tier="peak")))
    # The dimmer's tier leans toward the VJ; the published tier and level do not (no echo).
    assert follow.tier_input_energy() == pytest.approx(S.bias_energy(follow.show_energy(), S.TIER_LEVELS["peak"]))
    assert follow.busk_energy.name == "mid"
    energy = follow.showstate_message()["energy"]
    assert energy["level"] == pytest.approx(0.20, abs=1e-4) and energy["tier"] == "calm"


def test_on_a_whole_track_a_drop_is_always_peak_and_the_tier_matches_the_level():
    seen = {"frames": 0, "drop": 0, "tiers": set(), "changes": 0, "last": None}

    def probe(show):
        engine = show.engine
        msg = engine.showstate_message()
        energy = msg["energy"]
        assert energy["tier"] in S.TIERS and energy["tier_index"] == S.TIERS.index(energy["tier"])
        if msg["drop"]:
            assert energy["tier"] == "peak"
            seen["drop"] += 1
        else:
            # Within the band of the plain reading: the same tier, or one held from above.
            plain = S.classify_tier(energy["level"])
            held = S.classify_tier(min(1.0, energy["level"] + S.TIER_HYSTERESIS + 1e-3))
            assert energy["tier_index"] in (plain, held), (energy, plain, held)
        seen["changes"] += seen["last"] not in (None, energy["tier"])
        seen["last"] = energy["tier"]
        seen["tiers"].add(energy["tier"])
        seen["frames"] += 1

    play(probe=probe)
    assert seen["drop"] > 0 and "peak" in seen["tiers"] and len(seen["tiers"]) >= 3
    # A handful of changes over the track's sections, not a flicker.
    assert seen["changes"] <= 20, seen["changes"]


# --- what a followed VJ may send ----------------------------------------------------------------


def test_the_levels_a_tier_alone_is_taken_at_sit_inside_their_own_bands():
    assert S.TIER_LEVELS == {"calm": 0.15, "mid": 0.425, "high": 0.675, "peak": 0.90}
    assert set(S.TIER_LEVELS) == set(S.TIERS)
    for name, level in S.TIER_LEVELS.items():
        assert S.TIERS[S.classify_tier(level)] == name


def test_a_followed_vj_may_send_peak():
    got = S.parse_incoming(vj_message(keys=None, tier="peak"), 3.0)
    assert got.tier == "peak" and got.level == pytest.approx(0.90) and got.keys == ()
    got = S.parse_incoming(vj_message(keys=None, tier=" PEAK "), 3.0)
    assert got.tier == "peak"
    # A level sent with it wins, as for the other tiers.
    got = S.parse_incoming(vj_message(tier="peak", level=0.83), 3.0)
    assert got.tier == "peak" and got.level == 0.83

    link = S.ShowStateLink()
    assert link.receive(vj_message(keys=None, tier="peak"), 10.0, S.ROLE_FOLLOW)
    assert link.follow_level(10.5) == pytest.approx(0.90)
    assert link.status(10.5, S.ROLE_FOLLOW)["last"]["tier"] == "peak"
    for name in S.TIERS:
        assert S.parse_incoming(vj_message(keys=None, tier=name), 0.0).level == S.TIER_LEVELS[name]


def test_a_bad_tier_is_refused_with_every_valid_tier_named():
    for bad in ("loud", "", "max", 3, True):
        with pytest.raises(ValueError) as e:
            S.parse_incoming(vj_message(keys=None, tier=bad), 0.0)
        for name in S.TIERS:
            assert name in str(e.value), (bad, str(e.value))
    link = S.ShowStateLink()
    assert not link.receive(vj_message(tier="loud"), 0.0, S.ROLE_FOLLOW)
    assert link.last_error == "energy.tier must be calm, mid, high or peak"


# --- the OSC relay ---------------------------------------------------------------------------------


def _osc_strings(packet: bytes):
    out, i = [], 0
    while i < len(packet):
        end = packet.index(b"\x00", i)
        out.append(packet[i:end].decode("utf-8"))
        i = end + 1
        i += -i % 4
    return out


def test_the_osc_relay_carries_the_same_tier():
    spec = importlib.util.spec_from_file_location("showstate_print", REPO / "scripts" / "showstate_print.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    engine = _energy_engine("lead")
    _run(engine, 60, 0.90)
    msg = engine.showstate_message(5)
    assert msg["energy"]["tier"] == "peak"
    address, tags, text = _osc_strings(script.osc_message("/showstate", json.dumps(msg)))
    assert address == "/showstate" and tags == ",s"
    assert json.loads(text) == msg and json.loads(text)["energy"] == msg["energy"]
    assert "tier peak" in script.line(msg)
