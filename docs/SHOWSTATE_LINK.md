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

## The message the Lighting app sends (version 1, minor 2)

```json
{
  "type": "showstate",
  "version": 1,
  "version_minor": 2,
  "source": "lighting",
  "seq": 1234,
  "t": 812.4167,
  "role": "lead",
  "colour_source": "lead",
  "energy_source": "local",
  "following": false,
  "palette": {"keys": [[156, 97, 125], [156, 108, 97]], "name": "designed_verse", "turn": 0,
              "cap": 3, "crossfading": false, "source": "cap"},
  "energy": {"tier": "mid", "tier_index": 1, "level": 0.42, "relative": 0.74},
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
| `version_minor` | integer | `2`. Counts changes a version 1 reader survives: `1` (#73) added three fields, `2` (#75) made `energy.tier` the approved four tiers. Absent before #73 (read as 0). |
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

`version_minor` 2 (#75) adds no field. It marks that `energy.tier` is the approved show-state tier (see
`energy` below):

- `tier` can now be `"peak"` and `tier_index` can be `3`;
- the tier is read from the published `level` on the approved lines, where minor 0 and 1 published the
  dimmer's own three tiers (up at 0.45 and 0.70, down at 0.35 and 0.58, per bar, with the VJ's bias in
  follow);
- `tier` and `tier_index` are never null.

A reader that sees `version_minor < 2` should not trust `tier` against the approved lines; it can read
`level` and apply them itself.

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

`level`, `relative` and `tier` are always the local reading, even when following: nothing the VJ app
sends moves them, so the two apps cannot feed each other.

| Field | Type | Meaning |
|---|---|---|
| `tier` | `"calm"` \| `"mid"` \| `"high"` \| `"peak"` | #75: the approved show-state tier of `level` (the table below), and `peak` whenever `drop` is true. Never null. |
| `tier_index` | 0 \| 1 \| 2 \| 3 | The same tier as a number. |
| `level` | 0–1 | The local energy, unbiased. It is gain free (measured against the track, so the input gain does not move it) when the analyser publishes that, else the raw level. |
| `relative` | number \| null | The analyser's level as an amplitude ratio to its reference level for the track (1.0 = the reference), unclipped. Null when the analyser publishes none (no reference yet, or no analyser). |

#### The tiers (#75, approved for show-state v1)

| `tier` | `tier_index` | `level` | Going down, left under |
|---|---|---|---|
| `calm` | 0 | under 0.30 | |
| `mid` | 1 | 0.30 to under 0.55 | 0.27 |
| `high` | 2 | 0.55 to under 0.80 | 0.52 |
| `peak` | 3 | 0.80 and over, or any level while `drop` is true | 0.77 |

- **Going up** the tier changes at its line: 0.30, 0.55, 0.80 (`TIER_LINES`).
- **Going down** it is left only 0.03 under the line (`TIER_HYSTERESIS`), so a level sitting on a line
  does not flicker the tier. A level of 0.53 is `high` if the tier was `high`, and `mid` if it was `mid`
  or `calm`.
- **A drop** is `peak` for as long as `drop` is true. The level's own tier is tracked underneath, so when
  the drop ends the tier is the level's at once.
- The tier follows `level` frame by frame. It is not averaged over a bar.
- A big change crosses several tiers in one frame.
- **The tier's memory moves on the engine's frames (#76), not on reads.** Every engine frame
  (`EffectsEngine.update`) moves it from the level, whether or not anyone is reading.
  - The socket, `GET /api/effects/showstate` and the OSC relay only read it. Building a message never
    changes it.
  - Readers at any rate see the same tier for the same moment. A first read after a long gap reports the
    tier the level is in, not one held from the last read.
  - Each message's tier is read from that message's own `level` against the memory, so the two always
    agree: outside a band the tier is the level's own, inside a band it is the tier the frames last held.
  - If the engine loop is stopped, the memory stops with it. The tier is then still right for any level
    outside a band.

These are the published tiers only. The automatic dimmer and the look engine keep their own three tiers
(`busking.EnergyTier`: the mean of each bar, up at 0.45 and 0.70, down at 0.35 and 0.58). Those are what
follow biases (see "Lead and follow"), and they show as the governor's `energy_tier` in
`GET /api/effects/group-dimmer/busking`, not here. So in
follow the lights can run a tier up while the published `tier` stays the local one.

Code: `showstate.classify_tier` and `showstate.ShowTier` (held by the engine as `showstate_tier`):
`ShowTier.advance` is the frame's step, called once in `EffectsEngine.update`, and `ShowTier.read` is
what `build_message` asks.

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
 "energy": {"level": 0.7, "tier": "high"}}
```

| Field | Rule |
|---|---|
| `type` | Must be `"showstate"`. |
| `version` | Must be the integer `1`. |
| `source` | A non-empty string of at most 64 characters, other than `"lighting"`. |
| `palette.keys` | 1 to 8 colours, each `[r, g, b]` of numbers 0–255: the playing clip's key colours, most important first. |
| `energy.level` | 0–1. |
| `energy.tier` | `calm`, `mid`, `high` or `peak` (#75 added `peak`). With no `level`, the tier is taken at 0.15, 0.425, 0.675 or 0.90 (`TIER_LEVELS`). With a `level`, the level is used. |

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
  - **Energy.** The energy the lights' own tiers read (the dimmer's and the look engine's three, not
    the published `energy.tier`) moves half way (`FOLLOW_ENERGY_WEIGHT` 0.5) toward the VJ's energy.
    That tier keeps its hysteresis and changes on bar lines, as before.
    - Both tiered layers read it: the look engine's governor and restraint budget, and the automatic
      dimmer (D5).
    - Not touched: the rig's levels, the drop detector, D11 hits and the published `energy.level` and
      `energy.tier`.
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
is `/showstate`, with one string argument: the message's JSON, as above, so it carries the same
`energy.tier` (#75) and `version_minor`.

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
- `backend/tests/unit/test_showstate_tiers.py` (#75):
  - **The classifier:** each line from a fresh start (0.29, 0.30, 0.54, 0.55, 0.79, 0.80); a drop is
    peak at any level and the tier is the level's again when it ends; going down, each tier is left only
    0.03 under its line; a level on a line changes the tier once; a big fall lands in one step; a bad
    level is calm, never an error.
  - **The message:** the tier of its own level; a drop is always peak on the whole #71 track, with at
    most 20 tier changes; a tier before the first frame; `version_minor` 2.
  - **The dimmer's tiers** are not the published ones, and publishing every frame changes nothing they
    read. In follow the published tier stays local.
  - **Follow input:** `peak` is taken at 0.90; each tier's level sits in its own band; a bad tier is
    refused with every valid tier named.
  - **OSC:** the relay's packet carries the same message and tier.
  - **The frame's tick (#76):**
    - `advance` moves the memory exactly as the classifier does, over sweeps, random levels and bad ones.
    - After a stretch with no reader where the level left a tier and came back inside its band, the
      message reports the tier the level is in.
    - Three twin engines (read every frame, every seventh frame, not at all) hold the same memory and
      publish the same tier.
    - Building 40 messages on new audio with no frame leaves the memory as it was; `read` changes
      nothing; a drop is peak on top and the level's tier underneath.
    - 100 000 ticks take under 20 microseconds each (a generous bound) and allocate nothing.
- `backend/tests/integration/test_api_showstate.py`:
  - #76: a GET after a stretch with no reader reports the tier the level is in; a GET never moves the
    memory; a socket that connects late and a GET agree.
  - The role round-trips through the API and `palettes.json`; a 422 changes nothing.
  - `GET /api/effects/showstate`, and (#75) its tier at each level and held going down.
  - The socket streams and takes a VJ message after three refused ones without closing.
  - #75: the socket's tier is the approved one, it takes `peak` from the VJ and refuses `loud`.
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
   - The lights' own tier leans toward high (the governor's `energy_tier` in `GET /api/effects/group-dimmer/busking`). The printed
     tier is the published one, which stays the local level's (#75).
   - At the next section change or drop, the palette becomes green and orange.
   - `GET /api/effects/showstate` shows what was received.
4. Set `{"role": "lead"}` to go back.
