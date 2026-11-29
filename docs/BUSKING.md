# Live busking panel

The panel at the top of the Dashboard is your hands-on fallback when the
automatic show needs help. The music-reactive engine keeps running underneath
everything here. Let go of a control and the show is back where it would have
been.

## The controls

| Control | What it does | Key |
| --- | --- | --- |
| **Grand master** | Scales intensity of the whole rig, 0-100 %. Never moves a head. Remembered across a restart. | |
| **BLACKOUT** | Fades the rig to black in 0.2 s and holds it there. Press again to fade back in over 0.2 s. Heads stay where they are. | **B** |
| **Freeze** | Holds the look on stage right now. The engine carries on underneath; releasing crossfades back to the live show over 0.5 s (gobos and wheels snap). | **F** |
| **Colour** | Pick a swatch to override colour on every colour-mixing fixture (or only the chosen group). Crossfades over 0.3 s. **Clear colour** hands colour back to the show. | |
| **Group** | Which fixtures colour, flash and strobe act on. "All fixtures" is the whole rig. | |
| **Hold flash** | Full intensity on the group for as long as you hold it. A fixture showing black flashes white. | **Space** (hold) |
| **Hold strobe** | Strobes the group while held, at most 3 flashes a second, or slower if the venue's safety limit is lower. | |
| **Reset all** | Freeze, colour, flash and strobe off. It never turns light on: blackout and the grand master stay as they are. | |

Active overrides are listed as chips in the panel header and their buttons
are lit. The 3D view shows exactly what is sent, overrides included.

Keys are ignored while you are typing in a text field. Space on a focused TAP
button still taps the tempo instead of flashing.

A USB MIDI pad controller can drive the same controls: see
[MIDI_BUSKING.md](MIDI_BUSKING.md).

## Safety

* **Blackout always wins.** Flash and strobe cannot light a blacked-out rig.
* The panel's BLACKOUT and the header's blackout button are the same latch.
  Either one releases it. While the Dashboard is open, **B** belongs to the
  panel (the faded blackout); on other pages it is the header's instant one.
* **Dead-man on flash and strobe.** While a button is held the browser sends
  a keepalive every 0.5 s. If the backend hears nothing for 2 s (a dropped
  Wi-Fi link, a closed tab) it lets go by itself. Switching away from the
  window also lets go.
* The strobe chops the dimmer rather than using the fixtures' own strobe
  channel, so the output stage's flash limiter sees and counts every flash. Its
  rate is capped by `STROBE_OFF_MAX_HZ` (3 Hz) and by the venue's current flash
  limit, and run just under it so no flash is softened by the limiter.
* While the venue has strobing switched off (`no_strobe`, camera mode, a
  theatre, broadcast or corporate venue), Hold strobe does nothing and the
  button reads "Strobe off (venue)". Flash still works.
* Freeze never holds a fixture's own strobe on.
* Dedicated strobe fixtures stay held off while the venue's strobe switch is
  off, whatever this panel does.
* After a restart everything is off except the grand master, which comes back
  at the level it was left at.

## API

All under `/api/busking`. Every POST answers with the full state and also
broadcasts it on the `/ws/audio` socket as `{"type": "busking", "busking": ...}`;
the 30 fps `lighting` payload carries it too, as `lighting.busking`.

| Method | Path | Body |
| --- | --- | --- |
| GET | `/api/busking` | Full state, palette and groups |
| POST | `/api/busking/grandmaster` | `{"level": 0-100}` |
| POST | `/api/busking/blackout` | `{"active": true \| false}` |
| POST | `/api/busking/freeze` | `{"active": true \| false}` |
| POST | `/api/busking/colour` | `{"name": "red", "group": "left"}` or `{"rgb": [r, g, b]}` (0-255) |
| POST | `/api/busking/colour/clear` | |
| POST | `/api/busking/flash/press` / `keepalive` / `release` | press: `{"group": "left"}` (optional) |
| POST | `/api/busking/strobe/press` / `keepalive` / `release` | same |
| POST | `/api/busking/reset` (or `/api/busking/reset-all`) | |

Bodies carry the state you want, not a toggle, so a repeated request is harmless.

## Where it sits

`app/services/effects/busking.py` renders the overrides from the engine's
fixture state. Both the DMX emit and the 3D preview frames go through it.
After it come the output stage's grand master, blackout latch, flash limiter
and watchdog, unchanged. The grand master is saved in `busking.json` in the
data folder.

## TODO

* Run `npx vitest run src --reporter=dot BuskingPanel` (and `MasterControl`).
  The suite in `src/__tests__/BuskingPanel.test.tsx` was written and type-checks,
  but vitest was not allowed to run in the session that built it.
