# Colour and energy source modes (#73)

Where the #71 rig palette's colours come from, and what the energy tiers lean toward. These mirror the VJ
app's show-state source modes (KHREATIVE-SOLUTIONS/khreatives-vj).

Code:

- `backend/app/services/effects/colour_source.py`: the modes, the manual palette, the capture adapters,
  Resolume OSC and `ExternalSource`.
- `backend/app/services/effects/frame_palette.py`: the frame analyser.
- `EffectsEngine.source_keys`, `source_level`, `_palette_cap_source`, `tier_input_energy` and
  `colour_source_status`.

## The two selectors

### Colour source (`colour_source`)

| Mode | The palette's colours |
|---|---|
| `lead` (default) | The Lighting app picks its own palette, as before #72. |
| `follow_vj` | The AI VJ app's colours over the #72 show-state link ([SHOWSTATE_LINK.md](SHOWSTATE_LINK.md)). |
| `follow_external` | A human VJ running Resolume or similar: the key colours of the video output (Spout or NDI), or the colours Resolume sends over OSC. |
| `manual` | An operator-picked palette of 2 or 3 colours. |

### Energy source (`energy_source`)

| Mode | What the tiers read |
|---|---|
| `local` (default) | The local audio analysis, as before. |
| `follow_source` | The tiers' energy moves half way toward the colour source's energy. |

- **What the colour source's energy is:**
  - `follow_vj`: the VJ app's `energy.level`.
  - `follow_external`: the video's motion and brightness change (frames only; OSC carries none).
  - `lead` and `manual` have none, so the tiers read the local energy.
- **What `follow_source` changes and what it does not.** As in #72, the tiers keep their hysteresis and
  bar-line changes. The rig's levels, drops, hits and the published `energy.level` stay local. In silence
  there is no bias.

### #72's role

`role` still works and maps to both selectors:

- `follow` sets `follow_vj` + `follow_source` (exactly the #72 follow);
- `lead` sets `lead` + `local`.

The role reported back is `follow` while the colour source is `follow_vj`, else `lead`.

- An `energy_source` sent with a role wins over the role's.
- A `colour_source` sent with a role must agree with it, or the request is a 422.

## The rules every source keeps

- **The #71 cap.** Every followed or picked palette goes through the cap's one choke point
  (`PaletteCap.follow_keys`):
  - at most N colours (2 or 3), one per hue;
  - white and black are never keys;
  - no frame ever shows more than N hues.
- **The musical change rule.** Followed colours change only where #71 allows: on a section change or a
  drop, on its downbeat.
  - A new clip or a new OSC colour mid-phrase does not recolour the rig.
  - A colour change point inside a section only turns the palette.
  - In `follow_vj` and `follow_external`, a new palette never repeats the last one (the #72 rule).
- **Manual is the operator's own:**
  - it is held through section changes, not swapped for a library scheme by the no-repeat rule;
  - a new pick (or switching to manual) lands on the **next downbeat** (a bar line), not the next section;
  - turns inside a section still swap which slot takes which colour.
- **Stale is not followed.** A follow source not heard from for 2 s (`STALE_S`) is dropped: the show goes
  back to its own palette choice and energy at once.
- **The idle look** keeps its own colour in every mode.
- **Cap off means no colour follow:**
  - there is no rig palette to put followed colours on;
  - `follow_source` energy still works.

## follow_external

### The frame analyser (`frame_palette.py`)

The analyser is pure: numpy frames in, colours and energy out, every call given its time.

- **Key colours:**
  1. The frame is downsampled (at most 96 px on its long side).
  2. Pixels that do not count are dropped:
     - black: value under 0.12;
     - white and near-grey: saturation under 0.25.
  3. The rest are clustered round the colour wheel. Each key takes the pixels within 25° of its hue, so
     red either side of 0° is one key.
  4. A key must cover at least 3% of the frame and 10% of the coloured pixels, so a logo or a stray
     highlight is not a key.
  5. The keys come most used first, each the mean colour of its pixels.
- **Hysteresis:**
  - A new set of keys must hold for 4 frames in a row (the same hues within 12°) before it replaces the
    palette. One odd frame, a cut or a flash never changes it.
  - A frame with no key (black, white, a grey strobe) is neutral: it neither changes the palette nor breaks
    a count.
- **Energy:**
  - The raw reading is 4 × the mean luma frame difference (motion), plus 2 × the change of the mean luma
    (brightness), clipped to 0–1.
  - It is smoothed with a 0.08 s attack and a 0.6 s release.
  - A still picture reads 0; black/white flashing reads about 1.

### Capture adapters

Each adapter is optional and checks its own dependency, so nothing new is required and nothing is
installed. An adapter whose dependency is missing reports `enabled: false` with the reason (shown in the UI)
and never starts.

- No thread opens and no socket binds until the colour source is `follow_external`.
- Everything closes when the source changes or the engine stops.

| Adapter | Needs | Settings (environment) |
|---|---|---|
| `spout` | Windows and the free `SpoutGL` Python binding | `SPOUT_SENDER`: the sender name (empty: the active sender) |
| `ndi` | An NDI Python binding (`NDIlib`, from ndi-python) and the free NDI runtime | `NDI_SOURCE`: part of the source name (empty: the first found) |
| `resolume_osc` | Nothing (the standard library) | `RESOLUME_OSC_PORT`: UDP port on 127.0.0.1 (default 7001) |

- **Frame rate.** Spout and NDI frames are analysed at up to 15 per second.
- **Frames win over OSC.** When both are fresh, the frames' colours are followed (they are what is on
  screen).

### What Resolume OSC is read

The adapter receives only. It listens on 127.0.0.1 and never sends, so the Art-Net output stays the app's
only UDP sender. It reads OSC 1.0 messages and bundles. Addresses are case-insensitive, and any sender may
use them.

- **Colour parameters:**
  - `.../color` (or `/colour`) carrying an OSC colour (`r`), or 3–4 numbers (0–1, or 0–255);
  - `.../color/red`, `/green`, `/blue` (one number each);
  - `.../hue`, `/saturation`, `/brightness` (0–1; a hue alone is fully saturated).
- **Opacity:**
  - `/composition/layers/<n>/.../opacity` (0–1) is that layer's opacity (unset means 1);
  - `/composition/video/opacity` or `/composition/master` is the master.
- **The palette:**
  - each colour parameter belongs to the layer in its address;
  - it is weighted by layer × master opacity, and one under 0.05 does not count;
  - the most opaque comes first, without white, grey or black, one per hue.

In Resolume, turn on OSC output (Preferences > OSC) to 127.0.0.1 on the same port. The colour addresses a
show uses depend on its effects and sources (Colorize, Solid Color, Hue Rotate…). See the open questions at
the end.

## Settings, API and UI

- **Settings.** Saved in `palettes.json` with the other palette settings as `colour_source`,
  `energy_source` and `manual_colours` (`#rrggbb`).
  - `role` is still written, for #72 readers.
  - A file from before #73 (role only) loads as the role maps.
  - A bad value in the file is that setting's default.
- **API.** `POST /api/effects/palettes` takes:

  ```json
  {"colour_source": "lead" | "follow_vj" | "follow_external" | "manual",
   "energy_source": "local" | "follow_source",
   "manual_colours": ["#ff0080", [0, 180, 255]]}
  ```

  - `manual_colours` is 2 or 3 colours, each `#rrggbb`, `#rgb` or `[r, g, b]` 0–255, at least one of them
    not white, grey or black.
  - A bad value is a 422 and nothing changes.
  - `GET /api/effects/palettes` returns a `source` block:
    - the two settings and their choices;
    - `manual_colours`;
    - `following`, the source's `keys` and `source_level`, and `energy_following`;
    - `external`: what the adapters gave, and every adapter with `enabled`, `reason`, `running`, `error`,
      `detail` and `received`.
  - The #71 `settings` block keeps its shape.
- **UI.** On the Dashboard, the Group Dimmer Effect card, under "Colours at once":
  - a **Colour source** select and an **Energy** select;
  - in manual, 2 or 3 colour pickers with **Use these colours**;
  - a status line such as "Colours: following the external VJ via Resolume OSC · energy leaning toward the
    source (0.82)";
  - in follow_external, one line per adapter, e.g. "Spout off: SpoutGL Python binding not installed ·
    NDI off: … · Resolume OSC on (UDP 127.0.0.1:7001)".
- **Show-state.** The #72 message carries `colour_source` and `energy_source`, and `version_minor` has been at
  least 1 since (it is 2 since #75's energy tiers; see [SHOWSTATE_LINK.md](SHOWSTATE_LINK.md)).

## How to try it

1. Start the app as usual, play music, and keep **Colours at once** at 2 or 3.
2. **Manual:**
   1. On the Group Dimmer card, set **Colour source** to *Manual palette*.
   2. Pick 2 or 3 colours and press **Use these colours**.
   3. On the next downbeat the rig crossfades to them and stays on them through section changes.
3. **An external VJ (Resolume):**
   1. Set **Colour source** to *Follow an external VJ*. The adapter line shows which adapters are on, and
      why the others are off.
   2. In Resolume, send OSC output to 127.0.0.1:7001.
   3. Change a layer's colour (e.g. a Colorize effect). At the next section change or drop, the rig takes
      those colours.
   4. Without Resolume, send a test message from Python (a scratch script, not part of the app):

      ```python
      import socket, struct
      def pad(b): return b + b"\0" * (4 - len(b) % 4)
      msg = pad(b"/composition/layers/1/video/effects/colorize/effect/color") + pad(b",r") + bytes([0, 255, 0, 255])
      socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(msg, ("127.0.0.1", 7001))
      ```

      The status line says "following the external VJ via Resolume OSC" for 2 s after each message.
4. **Energy:**
   1. Set **Energy** to *Follow the colour source*.
   2. With Spout or NDI frames coming in, a busy picture pushes the tiers up and a still one pulls them
      down.
   3. With OSC only, or lead or manual, the status line says the energy is local.
5. From a shell instead:

   ```
   curl -X POST localhost:<port>/api/effects/palettes -H "Content-Type: application/json" \
        -d '{"colour_source": "manual", "manual_colours": ["#ff0000", "#00ff00", "#0000ff"]}'
   curl localhost:<port>/api/effects/palettes
   ```

## Limits

- **Spout and NDI are untested against real senders here.**
  - Neither binding is installed on the development machine, so their capture loops are written to the
    bindings' documented APIs but have only been tested for the disabled path.
  - The analyser they feed is fully tested on synthetic frames.
- **OSC carries no energy.** `follow_source` with OSC only reads local energy.
- **A new clip shows on the lights at the next section change or drop**, by the #71 musical change rule.
- **The adapter settings are environment variables, not UI fields.**
- **One external source.** Frames win over OSC when both are fresh.

## Tests

- `backend/tests/unit/test_colour_source_frames.py`:
  - solid colour, two-colour split, three-colour split plus white;
  - black, white, grey, a small logo, red across 0°, and a 1080p frame;
  - hysteresis: a single odd frame, spread-out odd frames, black frames between, drift;
  - energy: still low, flashing high and falling back, a pan in between.
- `backend/tests/unit/test_colour_source_modes.py`:
  - **Settings:** the role mapping, conflicts and 422-style refusals, the saved file and a #72 file.
  - **The full #71 track at N = 2 and 3:**
    - for follow_external (video of three colours plus white) and manual: never more than N hues on any
      frame;
    - follow_external makes the same change kinds, sections and times as lead;
    - manual is held through sections, and a new pick lands on a downbeat.
  - **Energy:** follow_source energy from the video, local ignoring it, and stale dropping.
  - **The message:** its new fields.
  - **Adapters:** disabled with a reason when SpoutGL, NDIlib or the NDI runtime is missing; a binding that
    fails to load; the Resolume listener on a real localhost socket; a port in use.
- `backend/tests/integration/test_api_colour_source.py`: the round trip, the role, and the 422s.
- `frontend/src/__tests__/ColourSourceControl.test.tsx`: the selects, the manual picker, and the status
  and adapter lines.

## Open questions for Alexander

These are also in `.grok-team/QUESTIONS.md` under "#73 colour source modes". Each names the placeholder now
in the code.

1. **Manual and the no-repeat rule.**
   - Placeholder: a manual palette is held through every section change (no library scheme swapped in),
     and a new pick lands on the next bar line rather than the next section.
   - Should a manual pick wait for the next section or drop instead, as followed colours do?
2. **Which Resolume OSC addresses carry the show's colours.**
   - Placeholder: any `.../color`, `.../color/red|green|blue` and `.../hue` parameter, weighted by layer
     opacity.
   - Is there a fixed set (e.g. one Colorize effect per layer, or a dedicated "lighting colour" parameter)
     that should be the only one read?
3. **Adapter settings in the UI.**
   - Placeholder: the Spout sender, the NDI source and the OSC port are environment variables
     (`SPOUT_SENDER`, `NDI_SOURCE`, `RESOLUME_OSC_PORT`, default 7001).
   - Should they be fields on the card?
4. **`following` in the show-state message.**
   - Placeholder: it is true while following a human VJ too, not only the AI VJ app; `colour_source` says
     which.
   - Should the AI VJ app see `following: false` when the lights follow someone else?
5. **The VJ repo's own field names.**
   - The VJ repo's show-state source mode names could not be read from here.
   - Placeholder: `colour_source` / `energy_source` with the values above. Please check them against the
     VJ app's.
