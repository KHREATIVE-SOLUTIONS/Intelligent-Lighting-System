# MIDI clock beat source

Many DJ mixers (Pioneer DJM, Allen & Heath Xone, Rane), DJ software
(rekordbox, Serato, Traktor) and drum machines can send **MIDI clock** over
USB MIDI. The lights can follow that tempo and beat when there is no Pro DJ
Link network (see [PRO_DJ_LINK.md](PRO_DJ_LINK.md)).

No MIDI clock and no booth link? Tap the tempo, or nudge and resync the beat: see [TAP_TEMPO.md](TAP_TEMPO.md).

## It only listens

- It opens one MIDI **input** port and reads clock messages from it.
- It never opens a MIDI output and never sends a MIDI message.
- Notes, controllers and everything else on the port are ignored.

## Setting it up

1. **Turn on MIDI clock out at the source.** Menu names vary between
   models and software versions (these were not checked against current
   firmware); look for "MIDI clock", "clock out" or "send MIDI clock".
   - *rekordbox (Performance mode):* Preferences > Advanced > MIDI clock (or
     the MIDI clock out option on the mixer panel), choose the MIDI port to
     send to and turn it on. The DJM's USB port or a USB MIDI interface works.
   - *Pioneer DJM (900NXS2, A9, V10 and similar):* in the mixer's utility
     settings, set MIDI out to send clock (beat FX tempo). Connect the mixer
     to the lighting computer with USB. The mixer appears as a MIDI input.
   - *Serato / Traktor:* enable MIDI clock send in the sync or MIDI settings
     and pick the output (a virtual MIDI cable such as loopMIDI if the lighting
     system runs on the same computer).
   - *Drum machines, Xone, Rane:* switch MIDI clock out on in the unit's
     settings and connect its USB or a USB MIDI interface on its MIDI out.
2. On the dashboard, set **Beat source** to **MIDI clock** (or **Auto**).
3. Pick the port in **MIDI clock input**. Ports appear a few seconds after a
   device is plugged in. The choice is saved with the audio capture choice
   and comes back after a reboot.
4. Press play: the control shows **Following MIDI clock**, the BPM, a dot
   stepping 1-2-3-4 and **Phase locked**.

Audio capture still has to run. MIDI clock carries the tempo, not the
sound: energy, bands, mood and drops still come from the audio input.

## What it reads

| Message | Meaning |
|---|---|
| 0xF8 clock | 24 per beat. The tempo comes from these. |
| 0xFA start | The next tick is beat 1 of the bar (4/4 assumed). |
| 0xFB continue | Play on from the song position. |
| 0xFC stop | Hold. Tempo stays on screen, beats stop, phase goes back to audio. |
| 0xF2 song position | Where continue resumes (in 16th notes). |

Many mixers send ticks and never a start. Ticks alone count as running, with
beat 1 wherever the first tick fell. Press play or start on the source to
put beat 1 in the right place.

- **Tempo:** a least-squares fit of the last four beats of ticks, with
  outlier rejection for USB timing jitter. A tempo change of more than 3 %
  starts a fresh fit and is followed within about a beat. 60 to 200 BPM.
  Shown to one decimal.
- **Phase:** every 24th tick is a beat. It is folded into the same beat grid
  and engine phase lock as Pro DJ Link, so the clock slews onto it without a
  jump and never runs backwards. The engine clock's own range is 60-190 BPM:
  above 190 the beats and BPM still come from MIDI clock, but the phase stays
  with the audio and **Phase locked** is not shown.
- **Hand back:** a stop message, or no ticks for about a second (cable
  pulled, software closed), drops MIDI clock. The engine keeps its tempo and
  phase and the audio carries on, as with Pro DJ Link.

## Auto

Auto picks, in order: Pro DJ Link while a deck is beating, then MIDI clock
while ticks are flowing (and not stopped), then the audio. Auto only opens a
MIDI port if one is chosen in the picker.

## Unplugged or missing ports

A port that is missing or unplugged does not stop anything. The control
says so, and the system tries to open it again every 3 seconds. On Windows a
port name ends in a number that can change when the device is plugged back
in. The same device under a new number is matched by its name.

If the control says MIDI is not installed, install the two packages in the
backend's Python: `pip install mido python-rtmidi`.

## API

`GET /api/audio/beat-source` adds `midi_clock_port` and a `midi_clock`
object: `available`, `ports`, `port`, `listening`, `connected`, `error`,
`ticking`, `running`, `transport` (`playing`, `stopped` or `free`),
`active`, `bpm`, `beat_in_bar` and `phase_locked` (the clock side; the
top-level `phase_locked` says the engine took it).

`POST /api/audio/beat-source` takes
`{"beat_source": "midiclock", "midi_clock_port": "DJM-900NXS2 0"}`.
Leave `midi_clock_port` out to keep the saved port, send `""` to clear it.
Older clients that send only `beat_source` and `prodjlink_bind` work as
before.

## For developers

- `backend/app/services/audio/midi_clock.py`: `MidiClockSource` (the pure
  parser, fed `(status byte, timestamp)`), `MidiClockInput` (the mido input
  thread with retry) and `list_input_ports`.
- `backend/app/services/audio/beat_grid.py`: the beat grid shared with Pro
  DJ Link.
- `backend/app/services/audio/beat_source.py`: the selector and Auto order.
- Tests: `backend/tests/unit/test_midi_clock_*.py` use synthetic tick streams
  and a fake mido. No real port is opened.
