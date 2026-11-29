# MIDI controller busking

Put a cheap USB pad controller (Akai APC mini, Novation Launchpad, Korg
nanoKONTROL, anything that sends notes or CCs) on the live busking controls,
so you can busk hands-on in a club booth. It drives the same overrides as the
busking panel (see [BUSKING.md](BUSKING.md)), with the same safety rules.

**Receive only.** The app opens a MIDI *input* and never an output: nothing is
sent to the controller, so its pads do not light up to show state. Look at
the panel for that.

## Setup

1. Install MIDI support in the backend venv, if it is not there:
   `pip install mido python-rtmidi`. Without it the app runs as normal and the
   MIDI section says MIDI is not installed.
2. Plug the controller in. On the dashboard's **Live busking** panel, open
   **MIDI setup** at the bottom and pick it under **Controller input**.
3. Switch **On**. The status line shows the input name once it is open. The
   dot next to **MIDI** lights green whenever a message arrives, and its
   tooltip shows the last control (channel, note or CC, number, value).
4. **Learn**: choose a group on the panel first if you want a pad for one
   group, then click a control in MIDI setup (it changes to *Waiting for
   MIDI…*), then press the pad or move the fader. Click it again to cancel.
   A learn stops waiting after 30 s.
   - The grand master waits for a fader or knob; pads are ignored.
   - Flash, strobe and colour pads bind to the group chosen at the time.
   - Learning a control that already does something replaces it.
   - The press you learn with does not act, so learning Blackout does not
     black the room out.
5. Mappings are listed under the Learn buttons. The bin icon removes one.

Port choice, the on switch and every mapping are saved in
`data/midi_busking.json` and come back after a restart. If the controller is
unplugged, the app keeps retrying every 3 s and picks it up again, even under
a new Windows port number.

If the controller is the same device the **MIDI clock** beat source listens
to, the two share one port. Windows lets a MIDI input be opened only once.
The status line then says *(shared with MIDI clock)*.

## What each action does

| Action       | Control      | Behaviour |
|--------------|--------------|-----------|
| Grand master | fader / knob | 0-127 to 0-100 %. Follows the fader through a slew (full travel in 0.25 s), so a slammed fader fades instead of jumping. Saved like the panel's grand master. |
| Blackout     | pad / button | Toggles on each press, with the panel's 0.2 s fade and latch. |
| Freeze       | pad / button | Toggles on each press. |
| Flash        | pad / button | Held: full while the pad is down, off when it is released. |
| Strobe       | pad / button | Held. Same rate cap as the panel (3 Hz at most, lower if the venue says so); does nothing while the venue has strobing switched off. |
| Colour       | pad / button | Each pad is one palette colour (picked under *Colour pads*). |
| Clear colour | pad / button | Hands colour back to the show. |
| Reset all    | pad / button | Freeze, colour, flash and strobe off. Never turns light on. |

Buttons can be notes or CCs. A CC at 64 or above counts as pressed, which
suits the nanoKONTROL (127 down, 0 up). A note on with velocity 0 counts as a
release, which is how the APC mini and Launchpad send it.

## Safety

- **Dead-man.** Held flash and strobe follow the panel's two-second rule.
  While a pad is held, the MIDI thread checks every 0.5 s that the controller
  is still plugged in before it refreshes the hold. Pull the USB cable
  mid-flash and the flash lets go within 2 s, even though no note off ever
  arrives. If the MIDI thread itself stops, the engine drops the hold on its
  own after 2 s.
- **Switching off**, picking another input, removing a mapping or shutting
  down lets go of anything the controller was holding.
- **Debounce.** A pad that bounces (on-off-on inside 20 ms) counts as one
  press. A very quick tap still releases: the last state of a pad always
  lands.
- The blackout latch, the grand master, the venue strobe switch and the
  output stage's flash limiter all apply, as for the panel.

## Example: Akai APC mini

A layout that suits the APC mini's grid and faders. Learn each control on the
device itself. The numbers below are the ones the APC mini (first model)
usually sends on channel 1. **Check each one with the activity dot's tooltip
before you rely on it**, because firmware and the mk2 differ.

| Where on the controller            | Action                         | Typical message |
|------------------------------------|--------------------------------|-----------------|
| Master fader (far right)           | Grand master                   | CC 56 |
| Bottom row of the grid, pads 1-8   | Colour: red, orange, yellow, green, cyan, blue, UV, magenta | notes 0-7 |
| Second row, pads 1-2               | Colour: pink, white            | notes 8-9 |
| Second row, pad 8                  | Clear colour                   | note 15 |
| Top row, pads 1-4                  | Flash: all, left, right, ...    | notes 56-59 |
| Top row, pads 5-8                  | Strobe: all, left, right, ...   | notes 60-63 |
| Round buttons under the grid, 1    | Blackout                       | note 64 |
| Round buttons under the grid, 2    | Freeze                         | note 65 |
| Round button under the grid, 8     | Reset all                      | note 71 |

To learn a flash for one group, pick the group on the panel, then click
**Flash** in MIDI setup and press the pad. Repeat for each group.

The layout can also be posted in one go, for example to copy it to another
machine:

```
POST /api/busking/midi
{"mappings": [
  {"channel": 1, "type": "cc",   "number": 56, "action": "grandmaster"},
  {"channel": 1, "type": "note", "number": 64, "action": "blackout"},
  {"channel": 1, "type": "note", "number": 65, "action": "freeze"},
  {"channel": 1, "type": "note", "number": 56, "action": "flash"},
  {"channel": 1, "type": "note", "number": 60, "action": "strobe"},
  {"channel": 1, "type": "note", "number": 0,  "action": "colour", "params": {"name": "red"}},
  {"channel": 1, "type": "note", "number": 71, "action": "reset_all"}
]}
```

## API

All under `/api/busking/midi`. Every call answers with the whole MIDI state
and works with no mido and no device.

| Call | What it does |
|------|--------------|
| `GET /midi` | Inputs, chosen port, on switch, listening and connected, mappings, learn state, activity. |
| `POST /midi` | Any of `port` (null for none), `enabled`, `mappings` (replaces all). Only what is sent changes. |
| `GET /midi/learn` | Whether a learn is waiting, for what, and the last control learned. |
| `POST /midi/learn` | `{"action": ..., "params": {"group": ..., "name": ...}}` starts a learn. |
| `POST /midi/learn/cancel` | Stops waiting. |
| `POST /midi/mappings/delete` | `{"channel": 1-16, "type": "note" or "cc", "number": 0-127}` removes one. |

Channels are 1-16, as printed on controllers and in their editors.
