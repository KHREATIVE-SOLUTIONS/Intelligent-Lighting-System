# Tap tempo, nudge and resync

Use these when the beat from the audio drifts and there is no booth link
([PRO_DJ_LINK.md](PRO_DJ_LINK.md)) or MIDI clock ([MIDI_CLOCK.md](MIDI_CLOCK.md)).
Lighting consoles have the same controls.

## Tapping the tempo

1. On the dashboard, set **Beat source** to **Tap**. Until you tap, the
   beat still comes from the audio.
2. Press **T** on the keyboard (or press the **TAP** button) on every beat,
   starting on beat 1 of a bar. Four to eight taps are enough.
3. The control shows **Following tap tempo**, the BPM, the 1-2-3-4 dots and
   **Phase locked**.
4. Stop tapping. The lights keep that tempo and phase until you tap again,
   press **Clear** or choose another beat source.

The T key does nothing while you type in a text box or have a menu open.
Holding T down does not repeat taps.

- **BPM:** the median interval over the last 8 taps. It is measured across
  every pair of taps, so being a few ms early or late does not change the BPM.
  The range is 60 to 200 BPM.
- **New series:** wait 2 seconds and tap again to start a new tempo. The
  first tap of the new series is beat 1. Three taps in a row at a clearly
  different tempo also start a new series, without the wait.
- **A wrong tap** (far from the beat) is ignored. Missing one or two beats
  is fine: the next tap on the beat still counts.
- **Above 190 BPM** the BPM and beats still come from the taps, but the
  lights' clock cannot follow the phase (the same limit as MIDI clock), so
  **Phase locked** is not shown.
- **Restart:** the tapped BPM is saved. After a restart in Tap mode, the
  lights resume at that tempo, with beat 1 at start-up. Tap a few beats to
  set the phase again.
- **Clear** forgets the tapped tempo (and the saved one). The beat comes
  from the audio until you tap again.

## Halve or double

**÷2** and **×2** (Tap only) halve or double the tapped tempo and keep the
last beat where it was. This is useful when you tapped every other beat. A
result outside 60 to 190 BPM is refused.

## Nudge and resync

**◀ Earlier** and **Later ▶** move the beat by 10 ms per press. **Resync 1**
makes the next beat beat 1 of the bar. The lights slide over to the change
smoothly. They never jump and never play a beat twice.

| Action | Tap | Audio | Pro DJ Link | MIDI clock |
|---|---|---|---|---|
| Tap, ÷2, ×2, Clear | yes | no | no | no |
| Nudge earlier or later | moves the tapped beat | offsets the lights' clock | offsets the lights' clock | offsets the lights' clock |
| Resync 1 | moves the tapped bar | moves the bar line | moves the bar line | moves the bar line |

- On **Tap**, the nudge and resync change the tapped beat itself. The next
  tap series replaces them.
- On the **other sources**, the nudge is an offset on the lights' beat
  clock. This is useful when the lights land a little late or early against
  the music. The control shows it (for example **Beat +20 ms**; positive
  means earlier). Click it to go back to 0. The offset is limited to 150 ms
  either way and is reset when you change the beat source. It is not saved:
  after a restart it is back to 0.
- **Resync on Audio:** the analyser can move the bar line back, but only if
  it disagrees for many bars. **On Pro DJ Link and MIDI clock**, the
  players' own bar count is usually right. A resync there holds until that
  source drops out or you change the source.

## API

`GET /api/audio/beat-source` adds:

- `tap`: `running`, `bpm` (one decimal), `taps` (in the current series) and
  `beat_in_bar`.
- `nudge_ms`: the offset on the lights' clock (positive is earlier).

All of these return the same status as GET:

| Request | Body | Where |
|---|---|---|
| `POST /api/audio/beat-source/tap` | `{"tapped_at_ms", "sent_at_ms", "client_id"}`, all optional | Tap only (409 otherwise) |
| `POST /api/audio/beat-source/nudge` | `{"direction": "earlier" or "later", "ms": 10}`, or `{"reset": true}` | any source |
| `POST /api/audio/beat-source/resync` | none | any source |
| `POST /api/audio/beat-source/tempo` | `{"action": "half" or "double"}` | Tap only |
| `POST /api/audio/beat-source/clear` | none | any source |

`POST /api/audio/beat-source` accepts `"beat_source": "tap"`. **Auto never
picks Tap.**

**Timestamps:** the browser stamps each tap with `performance.now()` at the
key or button press (`tapped_at_ms`) and again as it sends (`sent_at_ms`).
The backend finds the smallest (receive time - send time) from that page.
That is the clock difference plus the fastest network trip. The backend
uses it to place the taps on its own clock. Tap intervals come from the
browser's stamps only, so network delay does not affect the tempo. The
phase is late by at most the fastest trip (about 1 ms on a wired LAN). A
tap with no stamp uses the time it arrived.

## For developers

- `backend/app/services/audio/tap_tempo.py`: `TapTempo` (the pure source,
  fed tap times) and `ClientClock`.
- `backend/app/services/audio/beat_grid.py`: the grid shared with Pro DJ Link
  and MIDI clock (`anchor()` sets it directly).
- `backend/app/services/effects/effects_engine.py`: `beat_nudge`,
  `beat_nudge_reset`, `beat_resync`, `beat_adjust_reset`.
- Tests: `backend/tests/unit/test_tap_tempo.py`,
  `backend/tests/unit/test_tap_tempo_api.py`,
  `frontend/src/__tests__/BeatSourceControl.test.tsx`.
