"""
#71: the palette cap - 2 or 3 colours at a time, no more
========================================================

A full synthetic track (intro, verse, build, drop, breakdown, verse, chorus,
a second drop, outro) through the engine with every colour source on: the
look engine (designed or the scheme library), the gobo and position palettes,
D11 hits and the strobe. Checked on the wire after the output stage, every
universe, every pixel cell, and against the previs snapshot.

Hue clustering tolerance: hues within HUE_TOL_DEG (10 degrees) of a cluster's
first hue are one colour. Ignored: white and black and anything too faint to
have a hue, which on the wire is a colour whose max - min byte is under
MIN_CHROMA (30 of 255: at that chroma one byte of rounding moves the hue by
up to 2 degrees), and every fixture whose dimmer byte is 0.
docs/PALETTE_CAP.md.
"""

import colorsys
import math

import pytest

from app.services.demo.venue_presets import create_venue_rig
from app.services.effects import palette_cap as C
from app.services.effects import palettes as P

from .test_busking_parity import BAR_S, DT, FPS, Show

HUE_TOL_DEG = 10.0
MIN_CHROMA = 30

# (section, energy, bass, bars)
TRACK = (
    ("intro", 0.30, 0.30, 4),
    ("verse", 0.45, 0.45, 8),
    ("buildup", 0.62, 0.50, 4),
    ("drop", 0.90, 0.85, 8),
    ("breakdown", 0.25, 0.20, 8),
    ("verse", 0.45, 0.45, 4),
    ("chorus", 0.70, 0.60, 8),
    ("drop", 0.92, 0.88, 8),
    ("outro", 0.30, 0.30, 4),
)
COLOUR_CHANNELS = ("red", "green", "blue")


def _canon(name):
    base, _, suffix = name.rpartition("_")
    return (base, suffix) if base and suffix.isdigit() else (name, "")


def count_hues(hues, tol=HUE_TOL_DEG):
    """Distinct hues: sorted round the wheel from the widest gap, a new cluster
    whenever a hue is more than `tol` past the current cluster's first."""
    if not hues:
        return 0
    hs = sorted(h % 360.0 for h in hues)
    gap, at = max(((hs[(i + 1) % len(hs)] - hs[i]) % 360.0, i) for i in range(len(hs)))
    order = hs[at + 1:] + hs[:at + 1]
    n, start = 1, order[0]
    for h in order[1:]:
        if (h - start) % 360.0 > tol:
            n, start = n + 1, h
    return n


def _hue(r, g, b):
    return colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)[0] * 360.0


def wire_hues(engine, wire):
    """Per fixture id, the hues its lit cells show on the wire."""
    out = {}
    for f in engine.fixtures.fixtures.values():
        frame = wire.get(int(f.universe or 0))
        if frame is None:
            continue
        base = f.dmx_address - 1
        if "dimmer" in f.channels and frame[base + f.channels["dimmer"]] == 0:
            continue
        cells = {}
        for name, offset in f.channels.items():
            c, suffix = _canon(name)
            if c in COLOUR_CHANNELS:
                cells.setdefault(suffix, {})[c] = frame[base + offset]
        for cell in cells.values():
            if len(cell) < 3:
                continue
            r, g, b = cell["red"], cell["green"], cell["blue"]
            if max(r, g, b) - min(r, g, b) < MIN_CHROMA:
                continue
            out.setdefault(str(f.id), []).append(_hue(r, g, b))
    return out


def non_colour_bytes(engine, wire):
    """Every byte that is not a colour: dimmers, position, wheels, shutters."""
    out = []
    for f in engine.fixtures.fixtures.values():
        frame = wire.get(int(f.universe or 0))
        if frame is None:
            continue
        for name, offset in sorted(f.channels.items()):
            c, _ = _canon(name)
            if c in COLOUR_CHANNELS or c in ("white", "amber", "uv", "lime", "indigo", "cyan", "magenta",
                                              "yellow"):
                continue
            out.append(frame[f.dmx_address - 1 + offset])
    return bytes(out)


class TrackShow(Show):
    """The D12 harness, every universe through the output stage."""

    def __init__(self, manager, **config):
        super().__init__(manager, strobe_enabled=True, **config)
        self.wires = {}

    def step(self, section, energy=0.5, bass=0.45, high=0.3, flux=0.05, programme=0.6,
             valence=0.5, arousal=0.5):
        engine = self.engine
        engine._force_section(section, 1e9)
        engine._clock_locked = self.locked
        engine._clock_period = self.beat_s
        if self.i % 3 == 0:
            engine.update_audio(energy=energy, bass=bass, mid=0.4, high=high, spectral_flux=flux,
                                bpm=self.bpm, programme_level=programme, valence=valence, arousal=arousal)
        engine.update(DT)
        if self.sent:
            self.wires = self.stage.process(dict(self.sent), now=self.i * DT)
        self.i += 1


def play_track(rig, colour, cap, probe):
    manager, _ = create_venue_rig(rig)
    show = TrackShow(manager)
    engine = show.engine
    engine.set_strobe_safety(enabled=True)
    engine.set_smart_hits(enabled=True)
    engine.set_palettes(colour=colour, gobo="auto", position="focus", cap=cap)
    for section, energy, bass, bars in TRACK:
        drop = section == "drop"
        for _ in range(int(bars * BAR_S * FPS)):
            show.step(section, energy=energy, bass=bass, high=0.65 if drop else 0.3, flux=0.1 if drop else 0.05)
            probe(show)
    return show


def _frame_check(n, worst, faded, agree):
    def probe(show):
        engine = show.engine
        hues = wire_hues(engine, show.wires)
        flat = [h for hs in hues.values() for h in hs]
        k = count_hues(flat)
        worst.append(k)
        if n is not None:
            assert k <= n, (show.i, k, sorted(round(h) for h in flat), engine.palette_cap_status())
            faded.append(engine.palette_cap.crossfading(engine.time))
        # The previs reads the same colours the console sends.
        for row in engine.get_fixture_state_snapshot():
            got = hues.get(str(row["id"]))
            if not got:
                continue
            r, g, b = (max(0.0, min(1.0, float(row[c]))) for c in ("r", "g", "b"))
            if max(r, g, b) - min(r, g, b) < 0.2:
                continue
            shown = _hue(r * 255, g * 255, b * 255)
            agree.append(min(abs(((shown - h + 180.0) % 360.0) - 180.0) for h in got))
    return probe


@pytest.mark.parametrize("n", [2, 3])
@pytest.mark.parametrize("colour", ["designed", "library"])
def test_a_full_track_with_every_colour_source_on_never_shows_more_than_n_hues(n, colour):
    worst, faded, agree = [], [], []
    show = play_track("club_night", colour, str(n), _frame_check(n, worst, faded, agree))
    assert max(worst) <= n
    assert max(worst) >= 2, "the rig was never coloured: the check would pass on a white show"
    # The track crossed palettes: crossfades happened, and every frame of them was checked.
    assert any(faded), "no crossfade in the track"
    changes = [c for c in show.engine.palette_cap.history if c.kind in ("section", "drop")]
    assert len(changes) >= 6, changes
    # Console and previs agree (the previs rows are rewritten with the fixtures).
    assert agree and max(agree) < 3.0, max(agree)


def test_pixel_cells_and_the_widest_rig_stay_inside_the_cap():
    # liv_miami_approx: the dome's pixel rings and spokes, several universes.
    worst, faded, agree = [], [], []
    play_track("liv_miami_approx", "library", "2", _frame_check(2, worst, faded, agree))
    assert max(worst) == 2
    assert any(faded)


def test_the_cap_has_teeth_and_touches_nothing_but_colour():
    """Off, the same track shows more than 3 hues; on, every non-colour byte
    (dimmers, positions, wheels, shutters) is the same as off, frame by frame:
    the cap moves hues only, so off fixtures stay full black."""
    off_worst, off_bytes = [], []

    def record_off(show):
        off_worst.append(count_hues([h for hs in wire_hues(show.engine, show.wires).values() for h in hs]))
        off_bytes.append(non_colour_bytes(show.engine, show.wires))

    play_track("club_night", "designed", "off", record_off)
    assert max(off_worst) > 3, max(off_worst)

    on_bytes = []
    play_track("club_night", "designed", "3",
               lambda show: on_bytes.append(non_colour_bytes(show.engine, show.wires)))
    assert len(on_bytes) == len(off_bytes)
    same = sum(a == b for a, b in zip(on_bytes, off_bytes))
    assert same == len(off_bytes), f"{len(off_bytes) - same} frames differ outside colour"


# --- when the palette changes --------------------------------------------------------


def _section_starts():
    """(frame, section) for each section of TRACK after the first."""
    out, frame = [], 0
    for section, _e, _b, bars in TRACK:
        out.append((frame, section))
        frame += int(bars * BAR_S * FPS)
    return out


@pytest.mark.parametrize("colour", ["designed", "library"])
def test_palette_changes_land_only_on_a_section_or_drop_downbeat_and_never_repeat(colour):
    frames = []        # (frame, section, bars, palette name, keys)

    def probe(show):
        e = show.engine
        cap = e.palette_cap
        frames.append((show.i - 1, e._rebuild_section, e._beat_clock_bars(),
                       cap.palette.name if cap.palette else None, cap.palette))

    show = play_track("club_night", colour, "3", probe)
    history = show.engine.palette_cap.history
    starts = _section_starts()
    bar_frames = BAR_S * FPS
    palettes_seen = []
    landed_for = set()
    first = [c for c in history if c.kind == "first"]
    assert len(first) == 1 and first[0].time <= 2 * DT       # the show opens with its palette
    for change in history:
        if change.kind == "first":
            palettes_seen.append(change)
            continue
        # On the downbeat: the first half beat of a bar of the locked clock.
        assert change.bars is not None and (change.bars % 1.0) < C.DOWNBEAT_WINDOW, change
        frame = int(round(change.time / DT)) - 1
        if change.kind == "turn":
            # A turn inside a section keeps the palette: the same key colours.
            assert change.keys == palettes_seen[-1].keys, change
            continue
        assert change.kind in ("section", "drop"), change
        # It answers a section boundary of the track: the latest one at or before it,
        # within 3 bars (a section change waits out the governor's 2-bar hold).
        start, section = max((s for s in starts if s[0] <= frame + 1), key=lambda s: s[0])
        assert start > 0, change
        assert frame - start <= 3 * bar_frames + 2, (change, start)
        assert change.section == section, (change, section)
        assert (change.kind == "drop") == (section == "drop"), change
        assert start not in landed_for, ("two palettes for one boundary", change)
        landed_for.add(start)
        # Never the previous palette: some key hue moved by more than the same-hue tolerance.
        prev = palettes_seen[-1]
        assert not C.CapPalette("new", "", change.keys).same_as(C.CapPalette("old", "", prev.keys)), \
            (prev, change)
        palettes_seen.append(change)
    # Every section boundary of the track brought its palette.
    assert landed_for == {s for s, _ in starts if s > 0}
    # Between changes the palette held, frame by frame.
    names = [(f[0], f[4]) for f in frames]
    change_frames = {int(round(c.time / DT)) - 1 for c in history}
    for (fa, pa), (fb, pb) in zip(names, names[1:]):
        if pa is not pb and pa is not None:
            assert fb in change_frames, (fa, fb)


# --- the rule on its own -------------------------------------------------------------


def test_a_crossfade_moves_each_slot_as_one_so_a_frame_never_shows_both_palettes():
    class Fx:
        def __init__(self, fid, rgb):
            self.id = fid
            self.red, self.green, self.blue = rgb

    cap = C.PaletteCap(n=3)
    old = (P._hsv(0), P._hsv(120), P._hsv(240))
    new = (P._hsv(60), P._hsv(180), P._hsv(300))
    cap.request_palette("verse", 1, old, drop=False, now=0.0)
    cap.step(0.0, 0.0, 0.5)
    assert cap.palette.keys == old
    cap.request_palette("drop", 2, new, drop=True, now=1.0)
    cap.step(1.0, 4.5, 0.5)                    # mid bar: waits for the downbeat
    assert cap.pending is not None and cap.palette.keys == old
    cap.step(1.2, 5.02, 0.5)                   # the downbeat
    assert cap.pending is None and cap.palette.keys == new and cap.crossfading(1.2)
    slots = {f"f{i}": i % 3 for i in range(30)}
    for t in [1.2 + k * 0.05 for k in range(12)]:
        fixtures = [Fx(fid, (0.9, 0.3 + 0.02 * i, 0.1)) for i, fid in enumerate(slots)]
        cap.apply(fixtures, slots, t)
        hues = [colorsys.rgb_to_hsv(f.red, f.green, f.blue)[0] * 360.0 for f in fixtures]
        assert count_hues(hues, tol=1.0) <= 3, (t, sorted(set(round(h) for h in hues)))
        # Every fixture of a slot shows the same hue, mid fade too.
        for s in range(3):
            mine = {round(h, 3) for h, (fid, slot) in zip(hues, slots.items()) if slot == s}
            assert len(mine) == 1, (t, s, mine)
    assert not cap.crossfading(1.2 + 1.0)


def test_a_repeat_is_refused_white_and_black_pass_and_brightness_is_kept():
    cap = C.PaletteCap(n=2)
    keys = (P._hsv(0), P._hsv(240))
    cap.request_palette("verse", 1, keys, drop=False, now=0.0)
    cap.step(0.0, 0.0, 0.5)
    # The same hues asked again (a recalled section): the library gives another.
    cap.request_palette("chorus", 1, (P._hsv(4), P._hsv(236)), drop=False, now=2.0)
    cap.step(2.0, 2.0, 0.5)
    assert not C.CapPalette("a", "", cap.palette.keys).same_as(C.CapPalette("b", "", keys))
    assert len(cap.palette.keys) <= 2

    class Fx:
        def __init__(self, fid, rgb):
            self.id = fid
            self.red, self.green, self.blue = rgb

    black, white, dim = Fx("k", (0.0, 0.0, 0.0)), Fx("w", (1.0, 1.0, 1.0)), Fx("d", (0.4, 0.1, 0.1))
    cap.apply([black, white, dim], {"d": 0}, 10.0)
    assert (black.red, black.green, black.blue) == (0.0, 0.0, 0.0)
    assert (white.red, white.green, white.blue) == (1.0, 1.0, 1.0)
    assert max(dim.red, dim.green, dim.blue) == pytest.approx(0.4)          # its level kept
    h, s, _v = colorsys.rgb_to_hsv(dim.red, dim.green, dim.blue)
    assert s == pytest.approx(0.75)                                          # its saturation kept
    assert min(C.hue_distance(h * 360.0, C._hsv(k)[0]) for k in cap.palette.keys) < 0.5


def test_the_idle_look_brings_its_own_colour_at_once_and_the_music_palette_returns_on_a_downbeat():
    cap = C.PaletteCap(n=3)
    music = (P._hsv(280, 0.9), P._hsv(45))
    cap.request_palette("verse", 1, music, drop=False, now=0.0)
    cap.step(0.0, 0.0, 0.5)
    warm = ((1.0, 0.55, 0.2),)
    cap.request_palette("idle", 0, warm, drop=False, now=70.0, kind="idle")
    cap.step(70.0, 3.6, 0.5)                    # mid bar: silence has no downbeat to wait for
    assert cap.palette.keys == warm and cap.history[-1].kind == "idle"
    cap.request_palette("verse", 1, music, drop=False, now=80.0, kind="resume")
    cap.step(80.0, 9.5, 0.5)
    assert cap.palette.keys == warm             # waits for the downbeat
    cap.step(80.3, 10.01, 0.5)
    assert cap.palette.keys == music and cap.history[-1].kind == "resume"   # not refused as a repeat


def _state_hue_count(engine):
    """Distinct hues on the fixtures' own state (what the DMX frame and previs are built
    from): lit fixtures only, chroma of at least MIN_CHROMA in bytes."""
    hues = []
    for f in engine.fixtures.fixtures.values():
        if f.dimmer <= 0.0:
            continue
        r, g, b = (max(0.0, min(1.0, float(c))) * 255.0 for c in (f.red, f.green, f.blue))
        if max(r, g, b) - min(r, g, b) >= MIN_CHROMA:
            hues.append(_hue(r, g, b))
    return count_hues(hues)


def test_music_returning_after_the_idle_look_takes_the_new_sections_palette():
    """A section the music asks for while the idle look has the rig (fading in or
    out) is the palette it comes back to, not the one from before the silence;
    and the cap holds on every frame of the way."""
    from tests.musical import metrics as M

    engine = M.build_engine()
    engine.set_palettes(cap="3")

    def run(seconds, energy, section, check=True):
        counts = []
        for i in range(int(seconds * FPS)):
            engine._force_section(section, 1e9)
            if i % 3 == 0:
                engine.update_audio(energy=energy, bass=energy, mid=energy, high=energy * 0.6,
                                    is_beat=energy > 0 and (i // 3) % 10 == 0, beat_number=i // 30,
                                    bpm=128.0, programme_level=0.5 if energy > 0 else 0.0)
            engine.update(DT)
            if check:
                counts.append(_state_hue_count(engine))
        return counts

    run(6.0, 0.5, "verse")
    before = engine.palette_cap.palette
    assert before is not None and before.name == "designed_verse"
    run(62.0, 0.0, "verse", check=False)
    assert engine.idle_look_active and engine.palette_cap.palette.name == "idle"
    counts = run(10.0, 0.9, "drop")
    assert max(counts) <= 3, max(counts)
    landed = engine.palette_cap.history[-1]
    assert landed.kind == "resume" and landed.section == "drop", landed
    assert engine.palette_cap.palette.name == "designed_drop"
    assert not engine.idle_look_active


def test_the_legacy_renderer_is_capped_too():
    manager, _ = create_venue_rig("club_night")
    show = TrackShow(manager)
    engine = show.engine
    engine._rebuild_busker_enabled = False
    engine.set_palettes(cap="2")
    worst = []
    for section, energy, bass, bars in TRACK[:5]:
        for _ in range(int(bars * BAR_S * FPS)):
            show.step(section, energy=energy, bass=bass)
            worst.append(count_hues([h for hs in wire_hues(engine, show.wires).values() for h in hs]))
    assert max(worst) <= 2, max(worst)
    assert engine.palette_cap.palette is not None
    assert not engine._palette_slots                      # no slots: nearest key


def test_the_cap_itself_costs_well_under_50_ms_on_200_heads():
    import time

    from .test_palette_libraries import _mover_rig

    show = Show(_mover_rig(200))
    show.engine.set_palettes(colour="library", cap="3")
    for _ in range(int(2 * BAR_S * FPS)):
        show.step("chorus", energy=0.7)
    took = []
    for _ in range(200):
        t0 = time.perf_counter()
        show.engine._apply_palette_cap()
        took.append(time.perf_counter() - t0)
    took.sort()
    assert took[len(took) // 2] < 0.010, took[len(took) // 2]   # about 1 ms here
    assert took[int(0.95 * len(took))] < 0.050                  # the added-latency rule


def test_off_is_the_show_before_the_cap():
    manager, _ = create_venue_rig("club_night")
    a, b = Show(manager), Show(create_venue_rig("club_night")[0])
    b.engine.set_palettes(cap="off")
    a.engine.set_palettes(cap="off")
    a.engine.set_palettes(cap="3")
    a.engine.set_palettes(cap="off")                # on and off again: no trace
    for k in range(int(8 * BAR_S * FPS)):
        section = "verse" if k < 4 * BAR_S * FPS else "chorus"
        a.step(section)
        b.step(section)
        assert a.wire == b.wire
    assert a.engine.palette_cap.palette is None and not a.engine.palette_cap.history
    assert math.isfinite(a.engine.time)
