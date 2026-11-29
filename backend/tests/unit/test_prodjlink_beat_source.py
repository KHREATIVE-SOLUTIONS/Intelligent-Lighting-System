"""
Pro DJ Link beat source: parser, deck selection, Auto fallback, persistence.

Every packet is built here from the documented layout. Nothing touches a real
network: the one socket test binds 127.0.0.1 on a free port and sends only to
itself.
"""

import asyncio
import socket
import struct
import time

import pytest

from app.services.audio import capture_settings
from app.services.audio.beat_source import AUDIO, AUTO, PRODJLINK, BeatSelector, normalise_mode
from app.services.audio.prodjlink import (
    MAGIC,
    PITCH_NORMAL,
    ProDJLinkListener,
    ProDJLinkSource,
    parse_beat_packet,
    parse_status_packet,
)


def beat_packet(device=2, bpm=128.0, pitch=1.0, beat=1, name="CDJ-3000", next_beat_ms=469):
    data = bytearray(0x60)
    data[0:10] = MAGIC
    data[0x0A] = 0x28
    data[0x0B:0x0B + len(name)] = name.encode("ascii")
    data[0x1F] = 0x01
    data[0x21] = device
    struct.pack_into(">H", data, 0x22, 0x3C)
    for off in range(0x24, 0x3C, 4):
        struct.pack_into(">I", data, off, next_beat_ms)
    data[0x3C:0x54] = b"\xff" * 24
    struct.pack_into(">I", data, 0x54, int(round(pitch * PITCH_NORMAL)))
    struct.pack_into(">H", data, 0x5A, int(round(bpm * 100)))
    data[0x5C] = beat
    data[0x5F] = device
    return bytes(data)


def cdj_status(device=2, master=True, name="CDJ-3000"):
    data = bytearray(0xD4)
    data[0:10] = MAGIC
    data[0x0A] = 0x0A
    data[0x0B:0x0B + len(name)] = name.encode("ascii")
    data[0x21] = device
    data[0x89] = 0x40 | (0x20 if master else 0)  # playing (+ master)
    return bytes(data)


AUDIO_BEAT = {"is_beat": True, "beat_count": 7, "bpm": 125.0, "tempo_confidence": 0.4}


# --- parser ---------------------------------------------------------------


def test_parses_a_good_beat_packet():
    p = parse_beat_packet(beat_packet(device=3, bpm=128.0, beat=2, name="XDJ-1000"))
    assert p is not None
    assert (p.device, p.name, p.beat_in_bar, p.next_beat_ms) == (3, "XDJ-1000", 2, 469)
    assert p.bpm == pytest.approx(128.0)


def test_bpm_is_track_tempo_times_pitch():
    p = parse_beat_packet(beat_packet(bpm=125.0, pitch=1.04))
    assert p.track_bpm == pytest.approx(125.0)
    assert p.pitch == pytest.approx(1.04, abs=1e-6)
    assert p.bpm == pytest.approx(130.0, abs=1e-3)


def test_wrong_magic_is_rejected():
    data = bytearray(beat_packet())
    data[0:10] = b"Qspt1WmJOX"
    assert parse_beat_packet(bytes(data)) is None
    assert ProDJLinkSource().ingest(bytes(data), 0.0) is False


def test_short_packet_is_rejected():
    assert parse_beat_packet(beat_packet()[:0x5C]) is None
    assert parse_beat_packet(b"") is None
    assert parse_status_packet(MAGIC + b"\x0a") is None


def test_other_packet_types_are_not_beats():
    data = bytearray(beat_packet())
    data[0x0A] = 0x0B  # a precise position packet, not a beat
    src = ProDJLinkSource()
    assert src.ingest(bytes(data), 0.0) is False
    assert not src.snapshot(0.0).active


def test_master_flag_from_status_packets():
    assert parse_status_packet(cdj_status(device=4, master=True)).is_master
    assert not parse_status_packet(cdj_status(device=4, master=False)).is_master


# --- source ---------------------------------------------------------------


def test_beat_count_follows_the_bar_position():
    src = ProDJLinkSource()
    t = 0.0
    counts = []
    for beat in (3, 4, 1, 2, 4, 1):  # beat 3 of bar two is missed
        src.ingest(beat_packet(beat=beat), t)
        counts.append(src.snapshot(t).beat_count)
        t += 0.47
    assert [c % 4 for c in counts] == [2, 3, 0, 1, 3, 0]
    assert counts == sorted(set(counts))  # never repeats, never goes back


def test_follows_the_master_over_the_most_recent_deck():
    src = ProDJLinkSource()
    src.ingest(cdj_status(device=2, master=True), 0.0)
    src.ingest(beat_packet(device=2, bpm=128.0), 0.0)
    src.ingest(beat_packet(device=3, bpm=140.0), 0.2)  # newer, not master
    snap = src.snapshot(0.3)
    assert snap.device == 2
    assert snap.bpm == pytest.approx(128.0)
    assert src.status(0.3)["master"] == 2


def test_master_handoff_moves_the_follow():
    src = ProDJLinkSource()
    src.ingest(cdj_status(device=2, master=True), 0.0)
    src.ingest(beat_packet(device=2, bpm=128.0), 0.0)
    src.ingest(cdj_status(device=3, master=True), 0.4)
    src.ingest(beat_packet(device=3, bpm=124.0), 0.5)
    assert src.snapshot(0.5).device == 3


def test_without_a_master_holds_the_first_deck_while_it_beats():
    src = ProDJLinkSource()
    t = 0.0
    for _ in range(4):
        src.ingest(beat_packet(device=2, bpm=128.0), t)
        src.ingest(beat_packet(device=3, bpm=140.0), t + 0.1)
        t += 0.47
    assert src.snapshot(t).device == 2


def test_most_recent_deck_takes_over_when_the_followed_one_goes_quiet():
    src = ProDJLinkSource()
    src.ingest(beat_packet(device=2), 0.0)
    for i in range(6):
        src.ingest(beat_packet(device=3, bpm=140.0), 0.5 + i * 0.43)
    snap = src.snapshot(0.5 + 5 * 0.43)
    assert snap.device == 3
    assert snap.bpm == pytest.approx(140.0)


def test_a_stopped_deck_hands_over_well_before_two_seconds():
    src = ProDJLinkSource()
    t = 0.0
    for _ in range(3):  # both decks play, deck 2 is followed
        src.ingest(beat_packet(device=2, bpm=128.0), t)
        src.ingest(beat_packet(device=3, bpm=128.0, beat=2), t + 0.2)
        t += 0.469
    last_a = t - 0.469
    assert src.snapshot(last_a + 0.3).device == 2
    handed_over_at = None
    for _ in range(4):  # deck 2 stops, deck 3 carries on
        beat_t = t + 0.2
        src.ingest(beat_packet(device=3, bpm=128.0, beat=2), beat_t)
        if handed_over_at is None and src.snapshot(beat_t).device == 3:
            handed_over_at = beat_t
            still_listed = [d["device"] for d in src.status(beat_t)["devices"]]
        t += 0.469
    assert handed_over_at is not None
    # About two missed beats, not the 2 s stale drop: deck 2 is still listed.
    assert handed_over_at - last_a < 1.5
    assert 2 in still_listed


def test_players_come_before_the_mixer_without_a_master():
    src = ProDJLinkSource()
    src.ingest(beat_packet(device=33, name="DJM-900NXS2", beat=3), 0.0)
    assert src.snapshot(0.0).device == 33  # only the mixer is heard
    src.ingest(beat_packet(device=2, beat=1), 0.1)
    assert src.snapshot(0.1).device == 2  # a player takes over at once
    src.ingest(beat_packet(device=33, name="DJM-900NXS2", beat=4), 0.5)
    assert src.snapshot(0.5).device == 2


def test_stale_source_is_dropped_after_two_seconds():
    src = ProDJLinkSource()
    src.ingest(beat_packet(device=2), 10.0)
    assert src.snapshot(11.9).active
    assert not src.snapshot(12.1).active
    assert src.status(12.1)["devices"] == []


def test_small_tempo_wobble_is_smoothed_and_a_real_change_snaps():
    src = ProDJLinkSource()
    src.ingest(beat_packet(bpm=128.0), 0.0)
    src.ingest(beat_packet(bpm=128.6), 0.47)
    wobble = src.snapshot(0.5).bpm
    assert 128.0 < wobble < 128.6
    src.ingest(beat_packet(bpm=140.0), 0.94)
    assert src.snapshot(1.0).bpm == pytest.approx(140.0)


def test_a_duplicate_delivery_is_one_beat():
    src = ProDJLinkSource()
    src.ingest(beat_packet(beat=1), 0.0)
    src.ingest(beat_packet(beat=1), 0.01)
    assert src.snapshot(0.02).beat_count == 0


# --- selector -------------------------------------------------------------


def test_audio_mode_passes_the_analyser_through():
    sel = BeatSelector(mode=AUDIO)
    sel.source.ingest(beat_packet(), 0.0)
    out = sel.select(AUDIO_BEAT, 0.0)
    assert (out.is_beat, out.beat_number, out.bpm, out.tempo_confidence, out.source) == (
        True, 7, 125.0, 0.4, AUDIO,
    )


def test_prodjlink_mode_reports_each_beat_once_between_blocks():
    sel = BeatSelector(mode=PRODJLINK)
    sel.source.ingest(beat_packet(beat=1, bpm=128.0), 0.0)
    first = sel.select({"is_beat": False}, 0.01)
    second = sel.select({"is_beat": True, "beat_count": 99}, 0.06)
    assert first.is_beat and first.beat_number % 4 == 0
    assert first.bpm == pytest.approx(128.0) and first.tempo_confidence == 1.0
    assert not second.is_beat  # the audio's beat is not used, and no new link beat
    sel.source.ingest(beat_packet(beat=2), 0.47)
    third = sel.select({}, 0.48)
    assert third.is_beat and third.beat_number % 4 == 1


def test_prodjlink_mode_with_nothing_heard_sends_no_beats():
    out = BeatSelector(mode=PRODJLINK).select(AUDIO_BEAT, 0.0)
    assert not out.is_beat and out.bpm == 0.0  # engine holds its last tempo


def test_auto_uses_the_booth_and_falls_back_to_audio():
    sel = BeatSelector(mode=AUTO)
    assert sel.select(AUDIO_BEAT, 0.0).source == AUDIO
    sel.source.ingest(beat_packet(bpm=126.0), 1.0)
    on_link = sel.select(AUDIO_BEAT, 1.01)
    assert on_link.source == PRODJLINK and on_link.bpm == pytest.approx(126.0)
    back = sel.select(AUDIO_BEAT, 3.2)  # 2.2 s since the last booth beat
    assert back.source == AUDIO and back.bpm == 125.0 and back.beat_number == 7


def test_mode_names_are_forgiving():
    assert normalise_mode("Pro DJ Link") == PRODJLINK
    assert normalise_mode("AUTO") == AUTO
    assert normalise_mode("nonsense") == AUDIO
    assert normalise_mode(None) == AUDIO


# --- persistence ----------------------------------------------------------


def test_beat_source_is_saved_with_the_capture_choice(tmp_path):
    assert capture_settings.load_beat_source(tmp_path) == {
        "beat_source": "audio", "prodjlink_bind": "0.0.0.0",
    }
    capture_settings.save("Focusrite USB", running=True, data_dir=tmp_path)
    capture_settings.save_beat_source("auto", "192.168.1.50", data_dir=tmp_path)
    capture_settings.set_running(False, data_dir=tmp_path)  # rewrites the file

    assert capture_settings.load(tmp_path) == {"device_name": "Focusrite USB", "running": False}
    assert capture_settings.load_beat_source(tmp_path) == {
        "beat_source": "auto", "prodjlink_bind": "192.168.1.50",
    }


# --- loopback socket ------------------------------------------------------


def _free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_listener_receives_beats_on_loopback_only():
    async def run():
        src = ProDJLinkSource()
        port = _free_udp_port()
        listener = ProDJLinkListener(src, bind="127.0.0.1", beat_port=port, status_port=None)
        assert await listener.start(), listener.error
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tx:
                tx.sendto(b"not a link packet", ("127.0.0.1", port))
                tx.sendto(beat_packet(device=5, bpm=130.0, beat=3), ("127.0.0.1", port))
            deadline = time.monotonic() + 2.0
            while not src.snapshot(time.monotonic()).active and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            return src.status(time.monotonic())
        finally:
            listener.stop()

    status = asyncio.run(run())
    assert status["active"] and status["following"] == 5
    assert status["bpm"] == pytest.approx(130.0) and status["beat_in_bar"] == 3
    assert status["ignored"] == 1


def test_a_bind_failure_is_reported_not_raised():
    async def run():
        listener = ProDJLinkListener(
            ProDJLinkSource(), bind="not-an-address", beat_port=_free_udp_port(), status_port=None
        )
        ok = await listener.start()
        return ok, listener.error

    ok, error = asyncio.run(run())
    assert not ok and error
