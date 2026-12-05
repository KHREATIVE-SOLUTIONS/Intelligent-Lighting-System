"""
Unit Tests for Track-Change Detection
=====================================

A DJ mix never goes silent, so a new record has to be heard in the music:
its key, or a tempo that moves and stays moved. A breakdown or a same-key
chorus inside one record must not count.
"""

import numpy as np
import pytest

from app.services.audio.audio_analyzer import AudioAnalyzer
from app.services.audio.tempo_tracker import TempoTracker
from app.services.audio.track_change import TrackChangeDetector
from tests.musical import synthetic_audio as SA


def _changes(track, chunk=SA.CHUNK_SIZE):
    detector = TrackChangeDetector(track.sample_rate)
    tempo = TempoTracker(track.sample_rate)
    times = []
    for start in range(0, len(track.samples) - chunk + 1, chunk):
        block = track.samples[start:start + chunk]
        tempo.push(block)
        detector.push(block, tempo.bpm, tempo.confidence)
        if detector.changed:
            times.append((start + chunk) / track.sample_rate)
    return times, detector


def _blend_end_s(track, blend_bars=16, outgoing_bars=40):
    bar_s = 4 * 60.0 / track.bpm
    return SA.LEAD_IN_S + (outgoing_bars + blend_bars) * bar_s


def test_a_blend_into_a_new_key_is_one_new_track():
    track = SA.dj_mix_track()
    times, detector = _changes(track)

    assert len(times) == 1, times
    assert detector.track_id == 1
    # Called by the time the outgoing record has gone, not a phrase later.
    assert track.tempo_change_sample / track.sample_rate < times[0] <= _blend_end_s(track) + 2.0


def test_a_long_blend_is_still_caught_before_it_ends():
    track = SA.dj_mix_track(blend_bars=32)
    times, _ = _changes(track)

    assert len(times) == 1, times
    assert times[0] <= _blend_end_s(track, blend_bars=32)


def test_a_tempo_change_between_records_is_a_new_track():
    track = SA.dj_mix_track(incoming="a_minor_chorus", incoming_bpm=134.0, name="mix_same_key_new_tempo")
    times, _ = _changes(track)

    assert len(times) == 1, times


def test_a_breakdown_and_a_same_key_chorus_are_the_same_track():
    track = SA.song_track(bars=96, breakdown=(40, 56), chorus_bars=(64, 80))
    times, detector = _changes(track)

    assert times == []
    assert detector.track_id == 0


@pytest.mark.parametrize("style", ["house", "hiphop", "dnb"])
def test_drums_with_no_harmony_never_change_track(style):
    times, _ = _changes(SA.drum_pattern_track(style, bars=48))
    assert times == []


def test_quiet_playback_finds_the_same_change():
    track = SA.dj_mix_track().with_gain_db(-12.0)
    times, _ = _changes(track)
    assert len(times) == 1


def test_works_at_48_khz():
    track = SA.dj_mix_track(sample_rate=48000)
    times, _ = _changes(track)
    assert len(times) == 1


def _tempo_only(readings, rate=44100):
    """Feed silence (no harmony) one second at a time with the given (bpm, confidence)
    per second; returns the seconds at which a change was called."""
    detector = TrackChangeDetector(rate)
    block = np.zeros(rate, dtype=np.float32)
    times = []
    for second, (bpm, confidence) in enumerate(readings, start=1):
        detector.push(block, bpm, confidence)
        if detector.changed:
            times.append(second)
    return times


@pytest.mark.parametrize("first, then", [(61.0, 122.0), (126.0, 63.0), (120.0, 80.0), (80.0, 120.0)])
def test_a_tempo_re_read_at_another_metrical_level_is_the_same_record(first, then):
    """#67: real records first locked at half tempo (Raving Energy 60.9 -> 121.9) or
    flipped 3:2 (Electrodoodle 120 -> 80), and each re-read was called a new song."""
    readings = [(first, 1.0)] * 40 + [(then, 1.0)] * 80
    assert _tempo_only(readings) == []


def test_a_new_tempo_found_before_min_track_s_does_not_fire_when_it_passes():
    """#67: a tempo held from 13 s used to fire the instant MIN_TRACK_S allowed (30 s)."""
    readings = [(100.0, 1.0)] * 12 + [(123.0, 1.0)] * 108
    assert _tempo_only(readings) == []


def test_a_new_tempo_after_min_track_s_is_still_a_new_record():
    readings = [(126.0, 1.0)] * 60 + [(134.0, 1.0)] * 60
    times = _tempo_only(readings)
    assert len(times) == 1 and 60 < times[0] <= 60 + TrackChangeDetector.CONFIRM_S + 2, times


_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]) ** 2
_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]) ** 2


def _key_move(between_s, home_s=60, after_s=60):
    """C major; `between_s` of harmony half way to B flat minor (novelty 0.47,
    between NOVELTY_LEARN and NOVELTY_ON); then B flat minor.

    Fed to the decision step one chroma frame a second, as `push` would.
    """
    c_major = _MAJOR / _MAJOR.sum()
    b_flat_minor = np.roll(_MINOR, 10) / _MINOR.sum()
    between = 0.5 * c_major + 0.5 * b_flat_minor
    frames = [c_major] * home_s + [between] * between_s + [b_flat_minor] * after_s
    detector = TrackChangeDetector()
    times = []
    for second, frame in enumerate(frames, start=1):
        before = detector.track_id
        detector._seconds = float(second)
        detector._update(frame, None, 0.0)
        if detector.track_id != before:
            times.append(second)
    return times, detector


def test_a_key_reached_after_a_short_blend_is_a_new_record():
    """A 32-bar synthetic blend spends 18 s between the two keys before reading as new."""
    times, _ = _key_move(between_s=16)
    assert len(times) == 1 and 60 + 16 < times[0] <= 60 + 16 + 8 + 2, times


def test_a_key_the_record_wandered_into_is_the_same_record():
    """#67: Pixelland moves from C major to B flat minor at about 2 minutes. Its
    harmony sat in the middle zone for 38-40 s before it read as a new key, and
    the old detector called a new song."""
    times, detector = _key_move(between_s=36)
    assert times == [] and detector.track_id == 0
    # And the record's new key is now its own: no change pending at the end.
    assert detector.transition == 0.0


def test_transition_rises_before_the_change_is_called():
    track = SA.dj_mix_track()
    detector = TrackChangeDetector(track.sample_rate)
    seen = []
    for start in range(0, len(track.samples) - SA.CHUNK_SIZE + 1, SA.CHUNK_SIZE):
        detector.push(track.samples[start:start + SA.CHUNK_SIZE])
        if detector.changed:
            break
        seen.append(detector.transition)
    assert 0.0 < max(seen) < 1.0


# ---------------------------------------------------------------------------
# #77: beatmatched blends, called from sound and harmony moving together
# ---------------------------------------------------------------------------

def _bright_blend(blend_bars=64, incoming="e_flat"):
    """The same tempo, the incoming record with a sound of its own (no low end,
    16th hats). Over 64 bars the drift rule learns its key, so before #77 it was
    never called."""
    return SA.dj_mix_track(blend_bars=blend_bars, incoming=incoming, incoming_highpass_hz=400.0,
                           name=f"beatmatch_{incoming}_{blend_bars}")


@pytest.mark.parametrize("gain_db", [0.0, -18.0])
def test_a_long_beatmatched_blend_into_a_new_sound_is_one_new_record(gain_db):
    track = _bright_blend().with_gain_db(gain_db)
    times, detector = _changes(track)
    bar_s = 4 * 60.0 / track.bpm
    end = _blend_end_s(track, blend_bars=64)

    assert len(times) == 1, times
    assert detector.cause == "beatmatch"
    # Called once the incoming record carries the mix (measured -13.3 bars of a
    # 64-bar blend: the incoming has about 90% of the power), never in its first
    # three quarters, and no later than two bars after it ends.
    assert end - 16 * bar_s <= times[0] <= end + 2 * bar_s, ((times[0] - end) / bar_s)


def test_the_same_blend_without_the_beatmatch_path_is_missed(monkeypatch):
    """The path is what calls it: switched off, the drift rule learns the new key."""
    monkeypatch.setattr(TrackChangeDetector, "BLEND_HOLD_S", float("inf"))
    times, _ = _changes(_bright_blend())
    assert times == []


def test_a_new_sound_in_the_same_key_is_the_same_record():
    """Sound alone never calls: a record's own sections move it (Electrodoodle's
    9 dB section with its harmony at home)."""
    times, detector = _changes(_bright_blend(blend_bars=16, incoming="a_minor"))
    assert times == [] and detector.track_id == 0


def test_a_short_beatmatched_blend_into_a_new_sound_is_called_by_the_end():
    track = _bright_blend(blend_bars=16)
    times, _ = _changes(track)
    bar_s = 4 * 60.0 / track.bpm
    end = _blend_end_s(track, blend_bars=16)
    assert len(times) == 1, times
    assert end - 4 * bar_s <= times[0] <= end + 2 * bar_s, ((times[0] - end) / bar_s)


def test_the_cause_of_each_change_is_published():
    _, harmony = _changes(SA.dj_mix_track())
    assert harmony.cause == "harmony"
    readings = [(126.0, 1.0)] * 60 + [(134.0, 1.0)] * 60
    detector = TrackChangeDetector(44100)
    block = np.zeros(44100, dtype=np.float32)
    for bpm, confidence in readings:
        detector.push(block, bpm, confidence)
    assert detector.track_id == 1 and detector.cause == "tempo"
    assert TrackChangeDetector().cause is None


def test_without_audio_bands_the_beatmatch_path_has_no_evidence():
    """Frames fed with no band powers (as `_key_move` does) never reach it."""
    times, detector = _key_move(between_s=36)
    assert times == [] and detector.timbre_distance == 0.0


async def test_the_analyzer_publishes_the_track():
    track = SA.dj_mix_track()
    analyzer = AudioAnalyzer()
    ids = set()
    for _, chunk in SA.iter_chunks(track):
        result = await analyzer.process_chunk(np.asarray(chunk, dtype=np.float32))
        ids.add(result["track"]["id"])
    assert ids == {0, 1}
