"""
Pro DJ Link phase lock: the booth's beat grid steers the engine's clock.

Packets are built here from the documented layout and fed with explicit
arrival times; nothing touches a network. The engine is driven frame by frame
with the same block / frame cadence as the live app (about 21.5 analysis
blocks and 60 frames a second).
"""

import math
import struct
import types

import pytest

from app.services.audio.beat_source import AUDIO, AUTO, PRODJLINK, BeatSelector, PhaseRef, beat_source_status
from app.services.audio.prodjlink import MAGIC, PITCH_NORMAL, ProDJLinkSource
from app.services.effects.effects_engine import EffectsConfig, EffectsEngine

P128 = 60.0 / 128.0


def beat_packet(device=2, bpm=128.0, beat=1, next_beat_ms=None, name="CDJ-3000", pitch=1.0):
    """`bpm` is the track's tempo; it plays at `bpm * pitch`."""
    if next_beat_ms is None:
        next_beat_ms = int(round(60000.0 / (bpm * pitch)))
    data = bytearray(0x60)
    data[0:10] = MAGIC
    data[0x0A] = 0x28
    data[0x0B:0x0B + len(name)] = name.encode("ascii")
    data[0x21] = device
    for off in range(0x24, 0x3C, 4):
        struct.pack_into(">I", data, off, next_beat_ms)
    data[0x3C:0x54] = b"\xff" * 24
    struct.pack_into(">I", data, 0x54, int(round(pitch * PITCH_NORMAL)))
    struct.pack_into(">H", data, 0x5A, int(round(bpm * 100)))
    data[0x5C] = beat
    return bytes(data)


def cdj_status(device, master=True):
    data = bytearray(0xD4)
    data[0:10] = MAGIC
    data[0x0A] = 0x0A
    data[0x21] = device
    data[0x89] = 0x40 | (0x20 if master else 0)
    return bytes(data)


def play(src, start, beats, period=P128, device=2, bpm=128.0, first_beat=1, jitter=None, skip=()):
    """Feed `beats` beats from one deck on an exact grid (plus jitter)."""
    times = []
    for k in range(beats):
        t = start + k * period
        times.append(t)
        if k in skip:
            continue
        arrive = t + (jitter[k % len(jitter)] if jitter else 0.0)
        bar = (first_beat - 1 + k) % 4 + 1
        src.ingest(beat_packet(device=device, bpm=bpm, beat=bar), arrive)
    return times


# --- the source's beat grid ------------------------------------------------


def test_grid_locks_to_the_beat_arrivals():
    src = ProDJLinkSource()
    times = play(src, 10.0, 8)
    snap = src.snapshot(times[-1] + P128 / 2)
    assert snap.phase_locked
    assert snap.phase_period == pytest.approx(P128, rel=2e-3)
    # Half way to the next beat, and on the deck's own bar count.
    assert snap.phase_position == pytest.approx(snap.beat_count + 0.5, abs=0.01)
    assert snap.beat_count % 4 == 3  # the 8th beat was beat 4


def test_next_beat_timing_sets_the_period_when_it_agrees():
    src = ProDJLinkSource()
    for k in range(4):  # a track whose beat grid runs 2% slower than its BPM tag
        src.ingest(beat_packet(bpm=128.0, beat=k + 1, next_beat_ms=478), 1.0 + k * 0.478)
    assert src.snapshot(2.5).phase_period == pytest.approx(0.478, rel=1e-3)

    odd = ProDJLinkSource()
    for k in range(4):  # a field that disagrees with BPM x pitch is not used
        odd.ingest(beat_packet(bpm=128.0, beat=k + 1, next_beat_ms=900), 1.0 + k * P128)
    assert odd.snapshot(2.5).phase_period == pytest.approx(P128, rel=1e-3)


@pytest.mark.parametrize("next_beat_ms", [469, 455], ids=["at-normal-speed", "at-playing-speed"])
def test_a_pitched_deck_holds_its_grid_whichever_way_next_beat_is_counted(next_beat_ms):
    # 128 BPM track at +3 %: 131.84 BPM. The next-beat field may be counted at
    # normal speed (469 ms) or at the playing speed (455 ms); the hardware
    # reading is unconfirmed, so both must give the true grid.
    pitch = 1.03
    period = 60.0 / (128.0 * pitch)
    src = ProDJLinkSource()
    for k in range(24):
        src.ingest(
            beat_packet(bpm=128.0, pitch=pitch, beat=k % 4 + 1, next_beat_ms=next_beat_ms),
            3.0 + k * period,
        )
    now = 3.0 + 23 * period + 0.1
    snap = src.snapshot(now)
    assert snap.phase_locked and snap.phase_epoch == 0  # never re-anchored
    assert snap.phase_period == pytest.approx(period, rel=1.5e-3)
    assert snap.phase_position == pytest.approx(23 + 0.1 / period, abs=0.01)


def test_network_jitter_is_smoothed_not_followed():
    jitter = [0.004, -0.003, 0.002, -0.004, 0.003, -0.002, 0.001, -0.001, 0.004, -0.004]
    src = ProDJLinkSource()
    errors = []
    t0 = 5.0
    for k in range(40):
        t = t0 + k * P128
        src.ingest(beat_packet(beat=k % 4 + 1), t + jitter[k % len(jitter)])
        if k >= 8:
            # Where the grid puts the true beat, in seconds.
            pos = src.snapshot(t + 0.05).phase_position - 0.05 / P128
            errors.append((pos - round(pos)) * P128)
    raw = math.sqrt(sum(j * j for j in jitter) / len(jitter))
    smoothed = math.sqrt(sum(e * e for e in errors) / len(errors))
    assert src.snapshot(t0 + 40 * P128).phase_epoch == 0  # never re-anchored
    assert smoothed < 0.6 * raw
    assert max(abs(e) for e in errors) < 0.004


def test_a_dropped_packet_is_not_a_jump():
    src = ProDJLinkSource()
    times = play(src, 0.0, 10, skip=(5,))
    snap = src.snapshot(times[-1] + 0.1)
    assert snap.phase_locked and snap.phase_epoch == 0
    assert snap.phase_position == pytest.approx(9 + 0.1 / P128, abs=0.01)


def test_a_real_tempo_change_is_taken_at_once():
    src = ProDJLinkSource()
    times = play(src, 0.0, 8)
    p140 = 60.0 / 140.0
    t = times[-1] + P128
    src.ingest(beat_packet(bpm=140.0, beat=1), t)
    snap = src.snapshot(t + 0.1)
    assert snap.phase_epoch == 1
    assert snap.phase_period == pytest.approx(p140, rel=2e-3)
    assert snap.phase_position == pytest.approx(snap.beat_count + 0.1 / p140, abs=0.01)


def test_a_jog_nudge_re_anchors_on_the_beat():
    src = ProDJLinkSource()
    times = play(src, 0.0, 8)
    # The DJ pulls the record back 120 ms: every beat from here lands later.
    later = play(src, times[-1] + P128 + 0.12, 4, first_beat=1)
    snap = src.snapshot(later[-1] + 0.05)
    assert snap.phase_epoch == 1
    assert snap.phase_position == pytest.approx(snap.beat_count + 0.05 / P128, abs=0.01)


def test_a_new_master_deck_is_taken_at_once():
    src = ProDJLinkSource()
    src.ingest(cdj_status(2), 0.0)
    times = play(src, 0.0, 8, device=2)
    # Deck 3 is playing a different phase (0.2 s later) and takes master.
    src.ingest(cdj_status(3), times[-1] + 0.1)
    on3 = play(src, times[-1] + 0.2, 4, period=60.0 / 126.0, device=3, bpm=126.0, first_beat=3)
    snap = src.snapshot(on3[-1] + 0.05)
    assert snap.device == 3 and snap.phase_locked
    assert snap.phase_epoch == 1
    assert snap.beat_count % 4 == 1  # deck 3's beat 2
    assert snap.phase_period == pytest.approx(60.0 / 126.0, rel=2e-3)
    assert snap.phase_position == pytest.approx(snap.beat_count + 0.05 / (60.0 / 126.0), abs=0.01)


def test_a_stopped_deck_loses_the_lock_before_it_goes_stale():
    src = ProDJLinkSource()
    times = play(src, 0.0, 8)
    last = times[-1]
    assert src.snapshot(last + 1.5 * P128).phase_locked  # one late beat is fine
    snap = src.snapshot(last + 1.2)
    assert snap.active and not snap.phase_locked  # still listed, phase is audio's
    assert snap.phase_position is None
    # It starts again later: a fresh grid, not the old one.
    play(src, last + 1.6, 3, first_beat=1)
    assert src.snapshot(last + 1.6 + 2 * P128 + 0.01).phase_locked


# --- the selector ----------------------------------------------------------


def test_audio_mode_never_hands_over_a_phase():
    sel = BeatSelector(mode=AUDIO)
    play(sel.source, 0.0, 8)
    out = sel.select({"is_beat": True, "beat_count": 3, "bpm": 125.0}, 7 * P128 + 0.01)
    assert out.phase_ref is None and out.source == AUDIO
    assert not sel.phase_locked(7 * P128 + 0.01)


def test_prodjlink_hands_over_a_phase_and_the_status_says_so():
    sel = BeatSelector(mode=PRODJLINK)
    times = play(sel.source, 0.0, 8)
    now = times[-1] + 0.1
    out = sel.select({}, now)
    assert isinstance(out.phase_ref, PhaseRef)
    assert out.phase_ref.position == pytest.approx(7 + 0.1 / P128, abs=0.01)
    state = types.SimpleNamespace(beat_selector=sel, prodjlink_listener=None)
    status = beat_source_status(state, now=now)
    assert status["phase_locked"] is True and status["link"]["phase_locked"] is True
    # No block for a while (capture stopped): nothing is steering any more.
    assert beat_source_status(state, now=now + 1.0)["phase_locked"] is False
    # An engine that did not take the grid (outside its tempo range) is not
    # locked, whatever the network says.
    state.effects_engine = types.SimpleNamespace(clock_following_link=False)
    assert beat_source_status(state, now=now)["phase_locked"] is False
    state.effects_engine = types.SimpleNamespace(clock_following_link=True)
    assert beat_source_status(state, now=now)["phase_locked"] is True
    # Back to audio: never locked.
    sel.set_mode(AUDIO)
    assert beat_source_status(state, now=now)["phase_locked"] is False


def test_auto_hands_the_phase_back_when_the_deck_stops():
    sel = BeatSelector(mode=AUTO)
    times = play(sel.source, 0.0, 8)
    assert sel.select({}, times[-1] + 0.05).phase_ref is not None
    out = sel.select({"is_beat": False}, times[-1] + 1.2)
    assert out.phase_ref is None and not sel.phase_locked(times[-1] + 1.2)


# --- the engine's clock ----------------------------------------------------

BLOCK = 1.0 / 21.5
FRAME = 1.0 / 60.0


class Rig:
    """An engine driven at live cadence, with audio onsets on a grid."""

    def __init__(self, audio_offset=0.0, period=P128):
        self.engine = EffectsEngine(EffectsConfig())
        self.audio_offset = audio_offset
        self.audio_period = period
        self._next_block = 0.0
        self.steps = []  # per-frame clock advance, in beats

    def energy(self, t):
        # A kick on every audio beat: loud for one block, quiet otherwise.
        phase = ((t - self.audio_offset) / self.audio_period) % 1.0
        return 0.8 if phase < BLOCK / self.audio_period else 0.05

    def run(self, seconds, ref_at=None):
        """`ref_at(t)` gives the booth's PhaseRef at engine time t, or None."""
        e = self.engine
        end = e.time + seconds
        while e.time < end - 1e-9:
            before = e._clock_beats
            e.update(delta_time=FRAME)
            self.steps.append(e._clock_beats - before)
            if e.time >= self._next_block:
                self._next_block += BLOCK
                ref = ref_at(e.time) if ref_at else None
                if ref is not None:
                    # Stamped like the live selector: the monotonic reading
                    # that goes with e.time is the frame's last_update.
                    ref = PhaseRef(ref.position, ref.period, at=e.last_update)
                e.update_audio(
                    energy=self.energy(e.time), bpm=128.0, is_beat=False,
                    beat_number=0, beat_phase_ref=ref,
                )

    def booth_error(self, ref_at):
        """Engine beat position minus the booth's, wrapped to +-0.5 beat."""
        e = self.engine
        d = e._clock_beats - ref_at(e.time).position
        return (d + 0.5) % 1.0 - 0.5


def grid(offset, period=P128, bar_shift=0):
    """A booth grid: beat count 0 (beat one) at `offset` seconds."""
    return lambda t: PhaseRef(position=(t - offset) / period + bar_shift, period=period)


def test_engine_clock_takes_the_booth_phase_and_downbeat():
    rig = Rig()
    booth = grid(offset=0.137, bar_shift=2)  # beat three at 0.137 s
    rig.run(4.0, booth)
    e = rig.engine
    assert e.clock_following_link and e._clock_locked
    assert abs(rig.booth_error(booth)) < 0.01
    assert e._clock_period == pytest.approx(P128)
    # bar_phase is 0 on the booth's beat one.
    want = (booth(e.time).position % 4.0) / 4.0
    assert abs(((e.bar_phase - want) + 0.5) % 1.0 - 0.5) < 0.01


def test_engine_moves_onto_the_booth_from_an_audio_lock_without_a_jump():
    # Audio onsets 0.1 beat away from the booth (detector latency, say).
    rig = Rig(audio_offset=0.0)
    rig.run(10.0)  # locked to the audio first
    e = rig.engine
    assert e._clock_locked and not e.clock_following_link
    booth = grid(offset=0.1 * P128)
    rig.steps.clear()
    rig.run(4.0, booth)
    assert abs(rig.booth_error(booth)) < 0.01
    nominal = FRAME / P128
    assert min(rig.steps) > 0.0  # never backwards: no beat played twice
    assert max(rig.steps) < nominal * 1.6  # slewed, never a jump


@pytest.mark.parametrize("audio_lag_beats", [0.0, 0.15], ids=["audio-agrees", "audio-lags"])
def test_engine_hands_back_to_audio_smoothly(audio_lag_beats):
    # With the audio's onsets behind the booth, the audio loop has to pull
    # the phase back after the handover: still slewed, never backwards.
    rig = Rig(audio_offset=audio_lag_beats * P128)
    booth = grid(offset=0.0)
    rig.run(6.0, booth)
    e = rig.engine
    offset_before = e._clock_bar_offset
    rig.steps.clear()
    rig.run(6.0)  # the deck stopped: no more phase references
    assert not e.clock_following_link and e._clock_locked
    nominal = FRAME / P128
    assert min(rig.steps) > 0.0
    assert max(rig.steps) < nominal * 1.6
    # Beats counted over the handback match the tempo: none doubled, none lost.
    crossings = sum(rig.steps)
    assert crossings == pytest.approx(6.0 / P128, abs=0.6)
    assert e._clock_bar_offset == offset_before


def test_engine_realigns_to_a_new_master_on_the_next_downbeat():
    rig = Rig()
    old = grid(offset=0.0)
    rig.run(5.0, old)
    e = rig.engine
    # New master: 0.3 beat off the old phase, a different bar line and a
    # different tempo. The source's count only ever moves forward.
    p_new = 60.0 / 124.0
    switch = e.time
    old_pos = old(switch).position
    new = lambda t: PhaseRef(position=old_pos + 2.7 + (t - switch) / p_new, period=p_new)
    offsets = []
    rig.steps.clear()
    t_end = switch + 6 * p_new
    while e.time < t_end:
        rig.run(FRAME, new)
        offsets.append((new(e.time).position, e._clock_bar_offset))
    assert e._clock_period == pytest.approx(p_new)  # tempo at once
    assert abs(rig.booth_error(new)) < 0.01  # phase within a few beats
    assert min(rig.steps) > 0.0
    # The bar line moved once, and only as the new grid crossed its beat one.
    moves = [i for i in range(1, len(offsets)) if offsets[i][1] != offsets[i - 1][1]]
    assert len(moves) == 1
    pos_at_move = offsets[moves[0]][0]
    assert pos_at_move % 4.0 < 0.15
    want = (new(e.time).position % 4.0) / 4.0
    assert abs(((e.bar_phase - want) + 0.5) % 1.0 - 0.5) < 0.01


class _FrozenMonotonic:
    """The engine module's `time`, with a monotonic clock that stands still,
    so the clock reads only engine time and two runs are bit-identical."""

    def __init__(self, real):
        self._real = real

    def monotonic(self):
        return 1000.0

    def __getattr__(self, name):
        return getattr(self._real, name)


def test_no_phase_reference_is_the_audio_clock_exactly(monkeypatch):
    from app.services.effects import effects_engine as engine_mod

    monkeypatch.setattr(engine_mod, "time", _FrozenMonotonic(engine_mod.time))
    a, b = Rig(audio_offset=0.05), Rig(audio_offset=0.05)
    a.run(8.0)
    b.run(8.0, lambda t: None)
    assert a.engine._clock_locked and b.engine._clock_locked
    assert a.engine._clock_beats == b.engine._clock_beats
    assert a.engine._clock_period == b.engine._clock_period
    assert a.engine._clock_bar_offset == b.engine._clock_bar_offset
    assert not b.engine.clock_following_link
