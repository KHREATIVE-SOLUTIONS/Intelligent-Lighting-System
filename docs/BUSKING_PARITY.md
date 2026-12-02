# Busking parity audit (D12)

This audit compares the automatic show against how a club lighting operator busks a night. The app is a
fully automated show. Every item below is judged on what happens **during playback with nothing
programmed**. Buttons an operator would press do not count, and none are proposed.

Audited on branch `grok/dimmer-parity` at 038d43d (D1-D11 built). Paths are under
`backend/app/services/` unless they say otherwise. The renderer is `EffectsEngine._update_fixtures_rebuild`
in `effects/effects_engine.py`, called "the renderer" below.

Status: **Have** means it is done as a busker would. **Partial** means part of it is there, or it is there
on one layer and not on another. **Missing** means it is not there.

## (a) Role layers with priorities: Partial

| Role a busker uses | In the app | Where |
|---|---|---|
| Wash | `WASH` (moving washes when the rig has beams) and `BED` (static washes and pars) | `effects/live_roles.py` `role_for`, `WASH_LEVEL`, `bed_shape`, `secondary_colour` |
| Aerial beam | `BEAM`: moving heads carry the movement and the chase | `live_roles.role_for`, the renderer's `chase_order` and `beam_levels` |
| Texture / spot (gobos) | **No role.** Spots and profiles are beams; gobos are never chosen in playback | `effects/gobo_engine.py` exists, but the renderer does not call it |
| Audience / blinders | D11 `pop` fixtures (named blinder or audience, else room-facing washes and pars) | `effects/dimmer_hits.py`, `EffectsEngine._hit_fixture_sets` |
| FX accents | `ACCENT` (strobes) dark outside the drop; D11 accents and impacts | `live_roles.ACCENT`, `dimmer_hits.py` |
| Eye candy | `BAR`: LED bars run their own pattern | `live_roles.bar_shape` |

**Priorities:** the D7 mixer orders the intensity layers base (look), auto (D5), hits (D11), operator,
safety (`effects/dimmer_mix.py`, `EffectsEngine._apply_group_dimmers`). Roles are fixed per fixture
type, with no per-role priority between, say, blinders and washes.

**Gap:** there is no texture/gobo role, and gobo or prism palettes never change in playback.

## (b) Palette libraries the automation recalls: Partial

- **Colour:**
  - `effects/color_mapper.py` `ColorMapper._palette_hues` holds two hue ranges per genre palette, a
    two-colour discipline.
  - The renderer takes only fixture 0's colour (`self.color.get_color(self.audio_features, 0, 0.0)`) and
    blends it with the mood colour (`_rebuild_get_emotional_color`).
  - The bed then gets that colour turned round the wheel (`live_roles.secondary_colour`, 30° in a
    breakdown up to 180° in a drop). So the rig shows a **derived pair**, not a scheme chosen from a
    library.
  - `color_mapper.COLOR_PRESETS` has triads (`neon`, `fire`, `ocean` and others), but nothing in playback
    uses them.
  - Before D12 the colour also blended toward the live mood colour on every frame (0.018 a frame, about a
    second to settle), so it never held still.
- **Position palettes: Have.**
  - `effects/live_looks.py` `POSITIONS` has centre, columns, fan and cross: aim points in the room,
    computed for every head from where it hangs.
  - Each library look names one through its movement (`live_library.MOVEMENT_TO_LOOK`).
  - `focus_presets/` (operator focus points) is separate and not recalled by the automation.
- **Beam / gobo palettes: Missing in playback.** `gobo_engine.py` and the `lighting/beam_pattern_library.py`
  gobo fields are not used by the renderer.

## (c) One primary change at a time, a 2-bar hold, energy hysteresis: Partial

- **The dimmer layer has it.** D5 (`effects/dimmer_auto.py`, `AutoDimmerDirector.update`):
  - changes land on bar lines;
  - an effect holds `MIN_HOLD_BARS = 2`;
  - energy tiers have hysteresis (`tier_for`: up at 0.45 and 0.70, down at 0.35 and 0.58);
  - an energy change inside a section waits for a phrase line.
- **The look layer did not.** On every new `(section, phrase)` key the renderer:
  - took a new library look (position, movement, speed, size and dimmer shape at once);
  - and on the same key a new colour (`recolour`).

  So **every phrase line was two or three primary changes at once**, and the colour drifted between them.
  The look's energy (`live_library.look_energy`) followed the programme level with no hysteresis.
- **Without a locked clock** (no phrase grid), the renderer used `config.major_change_min_bars` (2) for
  looks and a time hold for colour, again together.

## (d) Section changes land on phrase starts: Have

- `lighting/section_manager.py` `StreamingSectionDetector` commits a section on a bar line of the locked
  clock (`EffectsEngine._rebuild_downbeat_event`), holds it at least `_MIN_HOLD_BARS` (2), and waits at
  most `_BOUNDARY_WAIT_BARS` (1.5) for a line.
- The renderer starts its phrase grid on the bar the section changed on (`_rebuild_set_section` sets
  `_phrase_origin_bar`; `_phrase_index` counts 8-bar phrases from it, `_PHRASE_BARS = 8`).
- So a section change (the big look change) lands on a bar line that is phrase 0 of the new section, and
  smaller changes inside it wait for phrase lines.
- D5 does the same for the dimmer layer.

**Limit:** the detector commits on any bar line, not only on a 4- or 8-bar phrase line of the song. Holding
out for one put commits off the grid; see the docstring of `_rebuild_downbeat_event`.

## (e) Repeatability: a returning section gets the same look: Partial

- **D5 recalls** a returning section family's order and energy tier (`dimmer_auto`, "Recall"), so the
  second chorus's dimmer effect matches the first. It is forgotten on a new song.
- **The look did not recall.** `effects/live_library.py` `LibraryChooser.choose` asks the look library's
  `LookSelector`, which deliberately avoids its last four looks. The second chorus therefore got a
  **different** movement, position and colour from the first.

## (f) Restraint: big tools in reserve, a budget that opens with energy and time: Partial

- **Strobes:**
  - off by default (D8, `effects/strobe_safety.py`);
  - when switched on, the accent governor spends a per-song, per-genre strobe budget
    (`lighting/pro_effects.py` `AccentGovernor`, `ProStrobe.spend_accent`, `GENRE_STROBE_BUDGET`);
  - the drop strobe is only in the drop window.
- **The drop** is the only place the whole rig goes full: the D11 drop hit, and the drop bed (`_DROP_SUSTAIN_*`).
- **Looks** are filtered by section and by `energy_min`/`energy_max`, so drop looks are not picked in a
  verse.
- **Missing: a budget.**
  - Nothing keeps the fastest chases from a verse that is merely loud. D5's 1/4-beat build chase and the
    renderer's own 3-steps-a-beat build chase run at any energy.
  - Nothing keeps the snare strobe (when strobes are on) out of low-energy verses.
  - Nothing keeps the blinder pops out of an early verse.
  - Nothing opens up as the night goes on.

## (g) A fixed output tick, planning on musical time: Have

- **Output tick:** frames go out at `DMX_FPS` (40 Hz, `core/config.py`), paced against a running deadline
  (`dmx/dmx_controller.py`). Every byte passes the G2 output stage (`dmx/output_stage.py`), whose flash
  limit counts in wall time.
- **Planning and rendering are separate:**
  - the engine renders at 60 fps (`EffectsConfig.fps`);
  - all planning runs on the phase-locked beat clock (`_beat_clock_*`, `_clock_beats`): look changes on
    bars and phrases, D5 choices on bar lines, D11 hits on the projected downbeat, every speed in beat
    divisions (`live_dimmer.fit_to_tempo`, `live_looks.speed_fit`);
  - D8's strobe cap knows the tick (`StrobeSafety.tick_hz`, half the tick at most).

## (h) Club mode vs stage/camera mode: Partial

- **What existed:**
  - `EffectsConfig.venue_mode` (theatre, broadcast, corporate, concert, club; default concert) and
    `camera_mode`, set through `POST /api/effects/safety/profile`;
  - camera mode and the theatre, broadcast and corporate venue modes block strobes
    (`EffectsEngine._strobe_blocked_by`, `AccentGovernor`);
  - theatre and similar venues cap audience intensity at 0.85.
- **Missing for stage/camera:**
  - **No key-light floor** on the live renderer. `lighting/key_lighting.py` `KeyLightingManager` is only
    read by the legacy renderer `_update_fixtures`.
  - **No fade clamp.** Chases, bumps and hits still snap.
  - **Blackouts remain:** the D11 drain and black before a drop, and D5's zero lows.
- **Missing for club:** a named club mode that guarantees full black is allowed. In practice it already was.

## Ranked: what is missing or partial, by show impact

As audited before D12. Items 1-4 are now built, and items 5-6 in D12b (opt-in palette libraries). See
"What D12 built", "What D12b built" and "What is left" below.

1. **(c) The anti-nervous change governor.** Every phrase line changed position, movement and colour at
   once, and the colour never held. This is what the audience sees most.
2. **(e) Look-identity recall.** The song's structure only reads if a returning chorus looks like the
   first one.
3. **(f) The restraint budget.** Without it, the fastest chase, the snare strobe and the blinders are
   spent before the drop and the show cannot build.
4. **(h) Club vs stage/camera mode.** A camera or theatre booking needs smooth fades, no shutter FX, no
   blackouts and a key-light floor.
5. **(b) Colour schemes as pairs/triads from a library.** The pair is derived, not designed, and the
   triads are unused.
6. **(a) A texture/gobo role, and (b) gobo palettes.** Needs the gobo engine wired into the renderer and
   per-profile gobo slots.
7. **(d) Phrase-line section commits** on 8-bar song phrases rather than any bar. Low impact; the bar-line
   commit was chosen deliberately.

## What D12 built

Items 1-4 of the ranked list, in `backend/app/services/effects/busking.py`, wired into the automatic look
engine. All of it happens during playback with nothing programmed. See `docs/DIMMER_EFFECTS.md` (D12)
for the details and how to try it.

| Item | Status now | Where |
|---|---|---|
| (c) one primary change, 2-bar hold, hysteresis | **Have** | `ChangeGovernor.decide`, `EnergyTier`; the renderer's change block and held colour in `_update_fixtures_rebuild` |
| (e) a returning section recalls its look | **Have** | `ChangeGovernor.identities`/`remember`, `LibraryChooser.recall`; D5 already recalled the dimmer side |
| (f) restraint budget | **Have** | `RestraintBudget`; gates in the renderer (snare strobe, white lift, build chase), `dimmer_auto.choice_for` (`fast_ok`, `wide_ok`), `_smart_hits_input` (pops) |
| (h) club vs stage/camera | **Have** | `VenueStyle` (persisted, `GET/POST /api/effects/venue-style`), `_apply_venue_style`, `_strobe_blocked_by`, `HitInput.blackout_allowed` |

So item (c) is no longer Partial. Every change point changes one of position, colour or movement density;
a section change is the one bigger change and lands its remembered identity. Nothing changes again inside
2 bars, except a drop, an unlocked clock, or a section committed in the same bar as a phrase change. The
colour no longer drifts with the mood between changes.

Read-only status: `GET /api/effects/group-dimmer/busking` and the Group Dimmer Effect card.

## What D12b built

Items 1-3 of "What is left" as it stood after D12, in `backend/app/services/effects/palettes.py`. The
automatic look engine recalls them under the D12 governor.
- Each library has its own persisted switch (`GET/POST /api/effects/palettes`, `palettes.json`).
- **Every default is the show as it was:** with the defaults the wire output is byte-identical to D12.

See `docs/DIMMER_EFFECTS.md` (D12b) for the details, the limits and how to try it.

| Item | Status now | Where |
|---|---|---|
| (b) colour schemes from a library | **Have** (colour = library) | `COLOUR_SCHEMES`: 9 designed pairs and triads. A section's scheme is recalled with the turn it opened on, and a colour change point turns it (`EffectsEngine._scheme_colours`). Beams take colour 1, the bed colour 2, the bars a triad's colour 3 |
| (a) a texture/gobo role | **Have** (gobo = auto) | `palettes.gobo_fixtures`: fixtures with a gobo wheel, in selection order. The dimmer roles are unchanged |
| (b) gobo/beam palettes | **Have**; per-profile slots since D12c | `BEAM_PALETTES` by section and tier, a primary change of its own (`busking.BEAM`, `ChangeGovernor.kinds`). `GoboGate` changes a wheel only at intensity 0 or on a phrase start (`_apply_gobo_palettes`). D12c: a profile's gobo slot table (`fixture_library/gobo_wheel.py`, from GDTF or named ranges) gives each head its own slot by meaning, never a shake or scroll; a profile without one keeps the generic values |
| (b) focus points as position palettes | **Have** (position = focus) | `POSITION_PALETTES` (floor, DJ booth, audience, ceiling sweep), `live_looks.PALETTE_POSITIONS`, from the rig's room targets (`live_rig.rig_focus_targets`) or its geometry |

So (a) and (b) are no longer Partial when the libraries are on. The governor's rule still holds with all
three running: one primary change per change point (position, colour, density or gobo palette), a 2-bar
hold, and a returning section that opens with its scheme, gobo palette and focus point.

`gobo_engine.py` is still not called, for two reasons:
- it chooses its A/B gobos by `hash(fid)`, which is an id, and a different one in every process;
- it slews the wheel index across frames, which on a real wheel scrolls through every slot while lit.

D12b took its section policy and slot names instead.

## What is left

In order of show impact:

1. **(b) Gobo charts for the bundled heads.** D12c reads per-profile slots from GDTF and from named ranges,
   but none of the bundled gobo heads has a sourced chart yet, so they keep the generic values. Each needs
   its manual's DMX chart checked against the bundled mode's layout (`DIMMER_EFFECTS.md`, D12c).
2. **Turn the libraries on by default**, once they have been watched on a real rig. They are opt-in today.
3. **Gobos without a clock lock.** With no phrase grid a wheel changes only in the dark. A rig whose gobo
   heads never go fully dark keeps its gobo until the music stops or the clock locks.
4. **(h) Stage mode on the legacy renderer.** Only the live (rebuild) renderer fades and floors today.
5. **(f) A per-night component of the budget.** It currently counts per song.
   **(f) A level-independent tier.** The tier reads the engine's raw energy, which follows the input gain,
   while the section detector and the accent governor measure against the programme's own level. A rig
   fed at a low gain never reaches the high tier, so the snare strobe stays closed outside a drop. Key the
   tier on the programme level if that shows up in a venue.
6. **(d) 8-bar song-phrase commits** for section changes. Low impact; the bar-line commit was chosen
   deliberately.
