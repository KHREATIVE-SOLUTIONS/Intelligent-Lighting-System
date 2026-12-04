# Palette cap (#71): 2 or 3 colours at a time

The rig shows at most N colours at once, where N is 2 or 3 (default 3). White and black do not count.
Before #71 the default show reached 7 or 8 distinct hues on one frame (measured on `club_night` and
`liv_miami_approx` over the test track below). The scheme library reached 4.

Code: `backend/app/services/effects/palette_cap.py`, wired in `EffectsEngine._emit_dmx`,
`_palette_cap_request` and `_apply_palette_cap`.

## The rule

- **One active rig palette of up to N key colours.**
  - On a section change, the palette is the section's own colours:
    - colour = `library`: the scheme;
    - designed look: the beams' colour and its bed.
  - The legacy renderer takes the frame's own N most used hues.
- **Every fixture keeps its brightness and saturation; only its hue is replaced** by the hue of its slot's
  key:
  - slot 0, the beams;
  - slot 1, the bed (washes and pars);
  - slot 2, the LED bars.

  A slot shows key `(slot + turn) % keys`. With 2 keys the bars share the beams' key.
- **Fixtures without a slot.** The legacy renderer gives no slots, so each fixture takes the slot whose
  key is nearest its own hue.
- **Whites.** A key whiter than saturation 0.25 (the ice / white pair's white) whitens what it is put on.
- **What is left alone:**
  - white (saturation under 0.04);
  - black;
  - every dimmer, position, wheel and shutter byte. A test checks these bytes are identical with the cap
    on and off on every frame, so off fixtures stay full black.
- **Every source goes through it:**
  - the look engine, its narrative and white accents;
  - the scheme library and the colour mapper;
  - the live looks, the ambient hold and the idle look;
  - move in black;
  - D11 hits and the busking layers (these move only levels);
  - pixel and LED cells, whose repeated colour channels copy the fixture's colour.

## When the palette changes

- **New palette:** only on the governor's section change point, which includes a drop (a section change
  into `drop`).
  - It lands on the **downbeat**: the first frame in the first eighth of a bar (half a beat) of the locked
    clock.
  - A section change that arrives mid-bar waits for the next bar line, so it is never mid-phrase.
- **Colour change point inside a section:** it only **turns** the palette. The slots swap keys, landed on
  the downbeat the same way, and no new hue comes in.
- **Never the last palette.** If the section asks for the same key hues as the palette on stage (each
  within 12°, as when a recalled section returns to the colours just shown), the first library scheme made
  for the section and energy tier whose hues differ is taken instead.
- **No locked clock means no bar grid.** A change then lands on the analyser's next beat one, or after 2 s.
- **First palette:** the show's first frame (or the cap switched on mid-song) takes the section's palette
  at once.
- **The idle look.** After a minute of silence the idle look's one colour (warm by default) becomes the
  palette at once, since silence has no downbeat. When it fades out, the music's palette comes back on the
  next downbeat. A section the music asks for while the idle look still has the rig (fading in or out) is
  the palette it comes back to, not the one from before the silence. Neither change is musical, so
  neither is held to the no-repeat rule.

## The crossfade rule

- **Length:** one beat, clamped to 0.15–1.0 s.
- **Each slot crosses as one.** Every fixture of a slot moves at the same weight from the colour that slot
  showed to its new key, the shorter way round the colour wheel.
- **No overlap.** The old and new palettes never show side by side: a frame mid-crossfade shows one hue per
  slot in use, so no more than N.
- **Trade-off:** a crossfade passes through the hues between old and new key (red to blue passes
  magenta) for under a second. This was chosen over an overlap so the cap holds on every frame without
  an exception. Tested: every crossfade frame of the track, and the rule on its own.

## The setting

- `cap` in `PaletteSettings`: `"2"`, `"3"` (default) or `"off"` (the show as it was before #71).
  - Saved in `palettes.json` next to the database, with the other palette settings. It is not in the
    database, so there is no migration.
  - A missing or bad value means 3.
- **API:**
  - `POST /api/effects/palettes {"cap": 2 | 3 | "2" | "3" | "off"}`. A bad value is a 422 and nothing
    changes.
  - `GET /api/effects/palettes` returns `settings.cap` and a `cap` block: setting, colours, palette,
    label, keys, turn, crossfading, waiting, changes and the last change.
- **UI:** Dashboard, Group Dimmer Effect card. A "Colours at once" select (2 colours, 3 colours, Off),
  the palette's swatches and a line such as "Colour cap: 3 at a time · purple / gold · crossfading".
- **Changing the setting:** a new N, or switching back on, starts afresh with the section's palette at
  once. Switching off leaves no trace.

- **#72 role:** `lead` (default) or `follow`, saved in the same `palettes.json`. In follow, a change lands on
  the VJ app's colours under the same rules: see [SHOWSTATE_LINK.md](SHOWSTATE_LINK.md).
- **#73 colour source:**
  - `lead`, `follow_vj`, `follow_external` (a human VJ's video or Resolume OSC) or `manual`, plus an energy
    source.
  - Every mode goes through the same cap and change rule. A manual palette is held through sections. See
    [COLOUR_SOURCE_MODES.md](COLOUR_SOURCE_MODES.md).

## Limits

- **The designed look shows 2 colours** (beams and bed), even with a cap of 3. A cap of 3 lets the scheme
  library's triads show all three.
- **Designed colour change points.** Inside a section, the designed look's colour change point becomes a
  turn of the section's two colours. The new mood colour it would have picked is not shown until the next
  section.
- **Move in black (D10).** A head held in black keeps its *position* until it is dark, but its colour
  crossfades with its slot. Holding the old colour would put a second palette on stage.
- **Colour wheels are not driven by the engine** (they sit at their profile home). A wheel-only fixture
  is not capped, and none of the rigs have one.
- **Extra emitters.** The cap rewrites red, green and blue only.
  - UV, lime and indigo are not driven by the show.
  - Amber and white are set only by the idle and ambient looks (`_IDLE_LOOKS`), and the warm looks pair
    amber with a warm palette.
  - An amber emitter under a cool palette would still add warmth. No test counts emitter hues.
- **Without a locked clock** a change lands on the analyser's beat one, which can be off the true bar
  line.
- **Cost:** the cap itself takes 0.8 ms median and 1.8 ms at the 95th percentile on 200 moving heads
  (measured on a loaded machine), well under the 50 ms budget.

## Tests

- `backend/tests/unit/test_palette_cap.py`:
  - the full track at N = 2 and 3, designed and library;
  - pixel cells on `liv_miami_approx`;
  - the previs agreeing with the wire;
  - the teeth check (off shows more than 3 hues; on changes no byte but colour);
  - changes only on section and drop downbeats, never repeating;
  - the crossfade rule on its own;
  - the idle look's own colour, and music returning in a new section taking that section's palette with
    the cap held on every frame (a mutant that kept the pre-silence palette was caught);
  - the legacy renderer capped at 2;
  - the choke point timed alone on 200 heads.
- `backend/tests/integration/test_api_palettes.py`: the round trip of 2, 3 and off, its persistence, and
  a 422 that changes nothing.
- `frontend/src/__tests__/PaletteCapControl.test.tsx`: the wording, the three choices, and that the
  control is absent on an older backend.

## How to try it

1. Start the app as usual and play music.
2. On the Dashboard, open the Group Dimmer Effect card and set **Colours at once** to 2 or 3. The line
   next to it names the palette on stage.
3. Watch the previs. Between section changes the rig keeps to those 2 or 3 colours. On the next section
   or drop, the palette crossfades on the downbeat.
4. Set it to **Off** to compare with the show before #71.
5. From a shell instead:

   ```
   curl -X POST localhost:<port>/api/effects/palettes -H "Content-Type: application/json" -d '{"cap": 2}'
   ```
