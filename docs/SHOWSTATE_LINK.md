# Show-state link with the VJ app (#72)

The Lighting app and the VJ app share one small message, so the two keep the same colours and energy and
one is not flashing at high energy while the other is calm.

- **Publish:** the Lighting app publishes its show-state on the local WebSocket `/ws/showstate`, about 30
  times a second.
- **Follow:** set to follow, it also reads the VJ app's show-state from the same socket and leans toward
  it.

Code:

- `backend/app/services/effects/showstate.py`: the message, validation, rate and energy bias.
- `palette_cap.follow_palette`, used in `PaletteCap._land`.
- `EffectsEngine.tier_input_energy`, `showstate_message` and `showstate_receive`.
- The `/ws/showstate` handler in `backend/app/api/endpoints/websocket.py`.

The VJ repo's own spec (KHREATIVE-SOLUTIONS/khreatives-vj, section "Show-state link") could not be read
when this was written. The schema below is defined here from the #72 brief. Check the VJ app's field
names against it; the `version` field exists so either side can change it safely.

## The channel

- `ws://<host>:<port>/ws/showstate`, the same server and port as the app's other `/ws` channels.
- **Auth:** the same rules as `/ws/audio`, `/ws/dmx` and `/ws/show`.
  - With `AUTH_ENABLED` (the default), the socket needs the operator token as `?token=...`. Without it,
    the socket is closed with 1008.
  - With `AUTH_ENABLED=false`, every socket is open, as for the other channels.
- **Rate:** 30 messages a second per client (`RATE_HZ`), paced on a monotonic deadline.
  - A sender that falls behind skips frames. It never bursts to catch up.
  - A client that cannot take a message within 0.25 s is dropped, like the other channels.
- **Nothing is answered.** Messages the client sends are taken or refused silently. The counts and the
  last refusal reason are in `GET /api/effects/showstate`. The socket stays open.

## The message the Lighting app sends (version 1, minor 1)

```json
{
  "type": "showstate",
  "version": 1,
  "version_minor": 1,
  "source": "lighting",
  "seq": 1234,
  "t": 812.4167,
  "role": "lead",
  "colour_source": "lead",
  "energy_source": "local",
  "following": false,
  "palette": {"keys": [[156, 97, 125], [156, 108, 97]], "name": "designed_verse", "turn": 0,
              "cap": 3, "crossfading": false, "source": "cap"},
  "energy": {"tier": "mid", "tier_index": 1, "level": 0.6, "relative": 1.08},
  "section": "verse",
  "drop": false,
  "drop_anticipation": {"coming": true, "confidence": 0.62, "seconds_to_drop": 3.75},
  "clock": {"bpm": 128.0, "beat_phase": 0.27, "bar_phase": 0.07, "beat_count": 1733, "bar_count": 432,
            "locked": true}
}
```

### Top-level fields

| Field | Type | Meaning |
|---|---|---|
| `type` | string | Always `"showstate"`. |
| `version` | integer | The schema version, `1`. A change that breaks a reader raises it. |
| `version_minor` | integer | #73: `1`. Counts added fields a version 1 reader may ignore. Absent before #73 (read as 0). |
| `source` | string | Always `"lighting"`. A message with this source is never followed, so an echo is harmless. |
| `seq` | integer | Counts up by one per message sent, from 0 on each connection. |
| `t` | seconds | The engine's clock: seconds since the engine started. Use it only for differences. |
| `role` | `"lead"` \| `"follow"` | The Lighting app's role: `follow` while `colour_source` is `follow_vj`, else `lead`. |
| `colour_source` | `"lead"` \| `"follow_vj"` \| `"follow_external"` \| `"manual"` | #73: where the palette's colours come from ([COLOUR_SOURCE_MODES.md](COLOUR_SOURCE_MODES.md)). |
| `energy_source` | `"local"` \| `"follow_source"` | #73: whether the tiers lean toward the colour source's energy. |
| `following` | bool | True when the colour source is `follow_vj` or `follow_external` and that source is fresh (before #73: the role is follow and a fresh VJ show-state is being followed). |

**Versioning.** `version` stays `1`: #73 only added fields, so a version 1 reader keeps working and the
Lighting app still accepts only `version: 1` from the VJ app. A reader that wants the #73 fields checks
`version_minor >= 1`.

`palette.name` is `follow` for the VJ app's colours, `external` for a human VJ's (#73) and `manual` for the
operator's palette (#73).

### `palette`: the #71 rig palette

| Field | Type | Meaning |
|---|---|---|
| `keys` | list of `[r, g, b]` | The palette's key colours, each 0–255, in the order the palette holds them. Up to the cap, so 2 or 3. White and black can appear (the ice/white pair). |
| `name` | string \| null | The palette, e.g. `designed_verse`, `neon`, `follow` (the VJ's colours) or `idle`. |
| `turn` | integer | Which key the beams take: slot `s` shows key `(s + turn) % len(keys)` (slot 0 beams, 1 bed, 2 bars). |
| `cap` | 2 \| 3 \| null | The #71 cap setting; null when it is off. |
| `crossfading` | bool | True during the one-beat crossfade after a change. `keys` is already the new palette. |
| `source` | `"cap"` \| `"frame"` | `cap`: the #71 palette. `frame`: the cap is off, so `keys` are the frame's own 3 most used hues, fully saturated, and `name` is null. |

### `energy`

`level` and `relative` are always the local reading, even when following. `tier` is the tier the show
actually runs on, so in follow it has the VJ's bias in it.

To keep the two apps from feeding each other, the VJ app should follow `level` (or its own analysis),
not `tier`.

| Field | Type | Meaning |
|---|---|---|
| `tier` | `"calm"` \| `"mid"` \| `"high"` \| null | The energy tier the show runs on: the mean energy of each whole bar, with hysteresis. It goes up at 0.45 and 0.70 and down at 0.35 and 0.58. In follow, this is the biased tier (see below). Null until the automatic look engine's first frame, and the last tier stays while the automatic look engine is off (the legacy renderer has no tiers). |
| `tier_index` | 0 \| 1 \| 2 \| null | The same tier as a number. |
| `level` | 0–1 | The local energy the tiers start from, unbiased. It is gain free (measured against the track, so the input gain does not move it) when the analyser publishes that, else the raw level. |
| `relative` | number \| null | The analyser's level as an amplitude ratio to its reference level for the track (1.0 = the reference), unclipped. Null when the analyser publishes none (no reference yet, or no analyser). |

### Section and drop

| Field | Type | Meaning |
|---|---|---|
| `section` | string \| null | One of `intro`, `verse`, `buildup`, `chorus`, `drop`, `breakdown`, `bridge`, `outro`. |
| `drop` | bool | In a drop: the section is `drop`, or the drop hit is still on the rig. |
| `drop_anticipation.coming` | bool | The drop predictor has a candidate. Always false during a drop. |
| `drop_anticipation.confidence` | 0–1 | How far the lights commit to it. 0 when nothing is coming. |
| `drop_anticipation.seconds_to_drop` | seconds \| null | Seconds to the projected drop, negative once it has passed unconfirmed. Null when nothing is coming. |

### `clock`: the Lighting app's beat clock

| Field | Type | Meaning |
|---|---|---|
| `bpm` | number | The clock's tempo, the one that advances the beats. |
| `beat_phase` | 0–1 | 0 on the beat. |
| `bar_phase` | 0–1 | 0 on the downbeat. |
| `beat_count` | integer | Beats since the clock started. |
| `bar_count` | integer | Whole bars on the downbeat-aligned grid. |
| `locked` | bool | The clock is phase-locked to the music. When false, phases free-run at the last tempo. |

## The message the VJ app sends (follow)

The VJ app sends its own show-state as a JSON text message on the same socket, at any rate up to 30 Hz.
Only the fields below are read; any others (its clock, its clip name) are allowed and ignored.

```json
{"type": "showstate", "version": 1, "source": "vj",
 "palette": {"keys": [[0, 255, 0], [255, 128, 0]]},
 "energy": {"level": 0.8, "tier": "high"}}
```

| Field | Rule |
|---|---|
| `type` | Must be `"showstate"`. |
| `version` | Must be the integer `1`. |
| `source` | A non-empty string of at most 64 characters, other than `"lighting"`. |
| `palette.keys` | 1 to 8 colours, each `[r, g, b]` of numbers 0–255: the playing clip's key colours, most important first. |
| `energy.level` | 0–1. |
| `energy.tier` | `calm`, `mid` or `high`. With no `level`, the tier is taken at 0.20, 0.575 or 0.85. |

A message must carry `palette.keys`, `energy`, or both. Anything else is refused whole, and the last good
message stays in use:

- not a JSON object, or over 8 KB;
- a wrong type or version, a bool where a number belongs, NaN or infinity;
- a value out of range.

## Lead and follow

The role is a setting, `lead` by default. It is saved with the palette settings in `palettes.json`; a
missing or bad value there means lead.

Since #73 the role is shorthand for two settings ([COLOUR_SOURCE_MODES.md](COLOUR_SOURCE_MODES.md)):

- `follow` is `colour_source` `follow_vj` with `energy_source` `follow_source`;
- `lead` is `lead` with `local`.

The two can also be set apart, e.g. the VJ's colours with the local energy. Below, "follow" means the colour
source `follow_vj`; the energy bias applies when the energy source is `follow_source`.

- **API:** `POST /api/effects/palettes {"role": "lead" | "follow"}`.
  - A bad value is a 422 and changes nothing, not even the valid half of the request.
  - `GET /api/effects/palettes` reports it in the `showstate` block, beside `settings`.
- **Lead:** the Lighting app picks its own palette and energy, as before #72. Every message it receives
  is ignored (counted as `ignored_lead`), and the show is byte for byte the show without the link.
- **Follow:** while the last accepted VJ message is fresh (it arrived within 2 s, `STALE_S`, by the
  Lighting app's own clock):
  - **Colours.** When a palette change is due anyway (a section change or a drop, on its downbeat, as
    #71 rules), the new palette is the VJ's key colours: at most N, one per hue, the first first.
    - The #71 rules still hold. No frame shows more than N hues, a change lands only on a section or
      drop downbeat, and a new palette never repeats the last.
    - If the VJ's colours are the palette already on stage, the change takes the library scheme whose
      hues sit nearest the VJ's instead. Schemes made for the section and tier win a tie.
    - The beams take the VJ's first colour.
    - A colour change point inside a section still only turns the palette.
    - The idle look keeps its own colour.
  - **Energy.** The energy the tiers read moves half way (`FOLLOW_ENERGY_WEIGHT` 0.5) toward the VJ's
    energy. The tier keeps its hysteresis and changes on bar lines, as before.
    - Both tiered layers read it: the look engine's governor and restraint budget, and the automatic
      dimmer (D5).
    - Not touched: the rig's levels, the drop detector, D11 hits and the published `energy.level`.
    - In silence there is no bias, so the VJ cannot bring the lights up when no music is playing.
  - **The beat clock stays local.** Nothing received moves the tempo, the phase, the beat count or the
    lock. There is no setting yet that hands the clock over.
  - A stale VJ message is no longer followed. The show goes back to its own palette choice and energy at
    once, with no message needed.

## OSC (optional, off by default)

The app itself sends no OSC. One test guards that a single place in `backend/app` sends UDP packets
(the Art-Net output), so a second sender would have to loosen that guard. Instead, the print script
relays the stream when asked:

```
python scripts/showstate_print.py 127.0.0.1 <port> --osc
```

It sends every message to `127.0.0.1:9010` only (`--osc-port` changes the port) as OSC 1.0. The address
is `/showstate`, with one string argument: the message's JSON, as above.

## Limits

- **The lights can trail the VJ for a section.** A new VJ clip changes the lights' colours only at the
  next section change or drop. This is the #71 musical change rule, kept on purpose. A clip change
  mid-phrase does not recolour the rig.
- **Alternating palettes.** If the VJ shows the same colours through two section changes, the second
  takes the nearest library scheme, because the no-repeat rule wins. The third goes back to the VJ's
  colours.
- **Cap off means no colour follow.** With the #71 cap off there is no rig palette to bias: follow then
  biases only the energy. The message's `palette.keys` are the frame's main hues.
- **Hue only.** Each fixture keeps its own brightness and saturation, as #71 rules. A pale VJ colour
  shows as its hue at the look's saturation, unless the key is whitish (saturation under 0.25), which
  whitens it.
- **One VJ.** The last accepted message wins, whichever connection sent it.
- **Times.** The message's `t` is the engine's clock. Freshness is measured on the Lighting app's clock
  when the message arrived, so the two machines' clocks never need to agree.
- **Not yet:**
  - a hand-over of the beat clock;
  - a UI control named "role": since #73 the Group Dimmer card's Colour source and Energy selects set it
    (see [COLOUR_SOURCE_MODES.md](COLOUR_SOURCE_MODES.md)).

## Tests

- `backend/tests/unit/test_showstate_link.py`:
  - **The message:** every field (with #73's three), the version, plain JSON.
  - #73's fields and their values: `backend/tests/unit/test_colour_source_modes.py`.
  - **Rate:** 30 a second on an injected clock, with no catch-up burst.
  - **Palette:** equals the #71 palette on every frame of the track at a cap of 2. With the cap off, the
    frame's hues.
  - **Follow, colours:**
    - The full #71 track at N = 2 and 3: at most N hues on every frame.
    - The same change kinds, sections and times as the lead show.
    - Never a repeat, and nearer the VJ's colours than lead.
    - `follow_palette` on its own; the idle look keeps its colour.
  - **Follow, energy:** a calm track with a high VJ is mid; a loud track with a calm VJ is mid; lead
    ignores both. The published level stays local.
  - **Ignored:** 27 malformed messages (the last good one stands), an oversized one, everything in lead,
    and a stale one, which stops the bias in both palette and energy.
  - **Beat clock:** a twin engine locked to a 128 BPM kick and fed a conflicting 90 BPM clock keeps the
    same clock fields, and the link's code writes none.
  - The two twin-run tests hold the wall clock still, which the beat clock otherwise mixes into stepped
    frames, so they compare exactly under any load.
- `backend/tests/integration/test_api_showstate.py`:
  - The role round-trips through the API and `palettes.json`; a 422 changes nothing.
  - `GET /api/effects/showstate`.
  - The socket streams and takes a VJ message after three refused ones without closing.
- `backend/tests/integration/test_authentication.py`: `/ws/showstate` closes with 1008 without a token,
  with a forged one, and with only a header.

## How to try it

1. Start the app as usual, play music, and keep the #71 cap at 2 or 3.
2. Watch the stream. Add `--token <operator token>` unless the app runs with `AUTH_ENABLED=false`:

   ```
   python scripts/showstate_print.py 127.0.0.1 <port>
   ```

   One line per message: seq, version, role, section, the palette's colours, the tier and level, BPM,
   beat and phases, and DROP or "drop in ... s" when they apply. Add `--json` for the raw messages.
3. Try follow without the VJ app:

   ```
   curl -X POST localhost:<port>/api/effects/palettes -H "Content-Type: application/json" -d '{"role": "follow"}'
   python scripts/showstate_print.py 127.0.0.1 <port> --as-vj "0,255,0 255,128,0" --energy 0.9
   ```

   - The lines say "following".
   - The tier leans toward high at once.
   - At the next section change or drop, the palette becomes green and orange.
   - `GET /api/effects/showstate` shows what was received.
4. Set `{"role": "lead"}` to go back.
