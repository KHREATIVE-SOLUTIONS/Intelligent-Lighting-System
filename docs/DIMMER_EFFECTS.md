# Dimmer effects

## Audit (2026-11-30, master aa058a0)

**Live path (rebuild renderer, the default).** `EffectsEngine._update_fixtures_rebuild` sets every
fixture's `dimmer` once per frame. The formula is `energy x base_floor x shape`, where `base_floor`
depends on the section: 0.26 in a breakdown, 0.62 by default, 0.68 in a verse, 0.74 in a build,
0.78 in a chorus and 1.0 in a drop. `shape` comes from `live_roles` (bar and bed shapes,
`WASH_LEVEL`) or from the renderer's own chase (`own_chase_bump` with `chase_floor` 0.18-0.26).
A look's `live_dimmer` effect redistributes light under a ceiling and never adds any.
After that the frame is multiplied by `(1 - drop_dip)` and capped at `audience_intensity_cap`.
The ambient hold and the idle look then lerp dimmers toward their own levels.
**Floors are not zero in this path:** every role keeps `energy x base_floor` lit, so only silence
(energy 0) takes the rig to exactly 0.
Accent strobes are set to an exact 0 outside the drop.
The grand master, the blackout latch and the flash limiter are applied downstream in the
G2 output stage, not in the engine.

**Legacy path** (`_update_fixtures`, used when the rebuild renderer is off).
The dimmer is `energy x DimmerEngine.get_intensity(...)`, and `get_intensity` already multiplies
by energy, so the level is effectively energy squared.
Several floors apply here: `max(dimmer, 0.45 x energy)` on some branches, `kick_flash` and
`kick_sustain` presets with `min_intensity` 0.1 and 0.2, a breathing preset with a 0.2 floor,
and `x1.9` and `=1.0` overrides.
`KICK_FOLLOWER` decays as `e^(-t/tau)`, which never reaches the floor.
`/effects/dimmer` and its presets only affect this legacy path.

**Fixture order.** No path uses the order the operator selected fixtures in.
- The rebuild chase sorts by truss row (z), then x, then **fixture id**.
- `live_dimmer.beam_places` also breaks ties by id.
- `FixtureGroupManager` auto groups sort by (x, z).
- Rig groups (`group_name`) are built in **patch order**: universe, then DMX address, then id.
- `create_custom_group` keeps the list order it is given.
- Before this change nothing stored a group order.

**Previs.** `RigVisualizer` reads post-stage frames (`collect_output_frames`, about 45 a second)
through a ref and updates every fixture inside `useFrame`, so there is no React state per frame
and nothing is throttled.
Intensity used to be eased with `s += (target - s) x min(1, dt x 15)`, which caused two problems:
- A zero dimmer never drew as exactly 0. The beam hid below `BEAM_VISIBLE_FROM` (0.015), but the
  lens glow (`emissiveIntensity = intensity x 3`) kept a faint tail.
- A rise took about 130 ms to reach 90%, so short bumps lost their peak.

## What changed (D1)

- **`selection_order.py`** is the shared ordering helper.
  - It keeps the order fixtures were selected in, or the group's stored order.
  - Reorder modes: `reverse`, `left_to_right` (by x), `front_to_back` (downstage, +z, first),
    `centre_out`, and `shuffle` with a fixed seed.
  - Ties keep selection order. It never sorts by id or DMX address.
- **Group order is saved** in the nullable JSON column `rigs.group_orders` (migration 012, which
  only adds that column). The rig loader applies the saved order when it builds a group.
- **`group_dimmer.py`** implements the beat bump.
  - The group snaps to `level` (full by default) on the beat, then decays as `(1 - t/decay)^2`,
    which reaches **exactly 0** at `decay_ms`.
  - The floor defaults to 0, so between hits the level is 0.0 and the DMX byte is 0.
  - `downbeat_only` fires on beat 1 of the bar, using the engine's bar line.
  - The beat comes from the engine's beat clock, which follows the detected beat and BPM. When no
    audio is arriving it falls back to tap tempo. This is a minimal clock with BPM from the median
    tap gap, where the first tap is beat 1.
  - It runs as the last step before `_emit_dmx`, so it goes through the G2 output stage and
    reaches the console and the previs in the same frames.
- **Flash limit.** Every bump counts as a flash for the output stage, and the stage allows
  `floor(hz)` flashes per 1.1 s. The bump therefore fires every 1, 2, 4 ... beats, whichever is the
  smallest stride that fits, and a runtime guard counts its hits the same way the stage does. No
  bump is ever slowed into a fade.
  - At the default limits that means every beat up to about 98 BPM and every second beat above it.
  - Downbeat-only fits every bar up to about 196 BPM.
- **Previs**: `previs/intensityFollow.ts`. Rises and zero are drawn exactly as sent; only falls to a
  non-zero level are eased. Zero means no beam, no lens glow and no floor pool.
- **API** (all under `/api/effects/group-dimmer`):
  - `GET` returns the status.
  - `POST /start` takes `group`, optional `fixture_ids` in selection order, `effect`, `decay_ms`,
    `downbeat_only`, `order_mode`, `seed`, `floor` and `beat_source`. Starting a group that is
    already running reconfigures it.
  - `POST /stop` stops one group, or all of them if no group is given.
  - `POST /tap` adds one tap to the tap tempo.
- **UI**: a "Group Dimmer Effect" card on the Dashboard shows the active effect and the fixture
  order list.

Fixtures outside the group stay with the running look. A fixture in two running groups takes the
higher level. Swapping the live rig stops every group effect.

## What changed (D2: odd/even and alternating)

- **`group_dimmer.py`** gains the effect `odd_even`. It splits the ordered list (from
  `selection_order`) into two sides that take turns:
  - Side A hits on beats 1 and 3 and side B on beats 2 and 4.
  - Each hit is the D1 snap and `(1 - t/decay)^2` decay, so it reaches **exactly 0** at `decay_ms`.
  - When one side hits, the other side is set to exactly 0 at that moment.
  - The floor still defaults to 0, so between hits every fixture reads 0.0.
- **`split`** picks the sides. Position in the ordered list decides, never id or DMX address.
  - `odd_even`: the 1st, 3rd, 5th... fixtures are A (odd) and the 2nd, 4th... are B. Selecting
    7, 2, 9, 4 makes 7 and 9 odd.
  - `left_right`: the first half of the list is A and the second half is B (an odd middle fixture
    goes with A). With order mode `left_to_right` the split is by x instead: left of the rig's
    centre is A, right of it is B.
  - `inside_outside`: the fixtures nearest the middle of the list are A (inside) and the outer
    ones are B. Groups of fewer than 3 fixtures have no inside, so they split odd/even.
- **Flash limit**: the same as D1. The output stage counts flashes per rig, so every hit of either
  side counts. The stride and the runtime guard are the bump's own.
  - The side is chosen per hit slot (`((beat - bar offset) // stride) % 2`), not per beat number.
  - So when the limit doubles the stride above about 98 BPM, A hits beat 1 and B hits beat 3.
    Without this, B would never fire.
  - `downbeat_only` alternates the sides bar by bar.
- **Output path**: the same as D1. The levels are applied in `_apply_group_dimmers` just before
  `_emit_dmx`, then go through the G2 output stage to the console and the previs.
- **API**: `POST /api/effects/group-dimmer/start` with `"effect": "odd_even"` and an optional
  `"split"` (default `odd_even`). The status includes `split`, and `sides: {a: [...], b: [...]}` in
  effect order. The top-level `splits` lists the choices.
- **UI**: the "Group Dimmer Effect" card has an **Effect** choice (Beat bump, Odd / even). Picking
  Odd / even shows a **Split** choice. The fixture order list colours each fixture by side, A in
  primary and B in secondary.
- **Speed**: 200 fixtures render in well under a millisecond per frame. The test's bound is 50 ms.

## What changed (D3: intensity chases)

- **`dimmer_chase.py`** is the pattern: slots, heads, levels and the flash fit. **`group_dimmer.py`**
  runs it as `effect="chase"` with the same start, stop and status, the same beat source (detected
  beat, tap tempo when no audio arrives) and the same output path (`_apply_group_dimmers`, then the
  G2 output stage, then the console and the previs).
- **Order** is always the selection order or the group's stored order from `selection_order`,
  optionally rearranged by the order mode. It is never the fixture id or DMX address: a selection of
  7, 2, 9, 4 chases 7, 2, 9, 4.
- **Slots.**
  - `blocks` groups adjacent fixtures into one step: blocks 2 on a-f gives (a b)(c d)(e f).
  - `wings` cuts the list into N parts that run together, with every second part mirrored, MA
    style. Wings 2 on 1..8 gives (1 8)(2 7)(3 6)(4 5), so a forward chase runs from both ends to the
    middle.
  - Blocks are formed first, then wings.
- **Directions:**
  - `forward`, `reverse`.
  - `bounce`: 1..N..2, so neither end lights twice in a row.
  - `centre_out`: the middle slot or pair first, then each ring outward.
  - `random`: a fixed permutation from `seed`, repeated every lap. The same seed and selection give
    the same chase.
- **Speed** is in beats per step: 1/4, 1/2, 1, 2 or 4. Any other value is refused; a chase never runs
  at a fixed rate in Hz.
- **Spread (MA2 style):**
  - `high` (default 1.0) and `low` (default 0.0) are the levels; they are the D1 `level` and `floor`.
  - `width` (default 1) is how many steps stay lit, so how many slots are on at once. Width 2 forward
    gives 1+2, 2+3, 3+4. The very first step has only one head behind it.
  - `fade` (default 0): 0 snaps. Otherwise it is the fraction of a step a change takes. The fixture
    turning on ramps up while the one turning off ramps down, over the first `fade` of the step.
  - `phase_deg` delays each slot that much of a step behind the one before. The first slot is never
    delayed.
- **Full black.** A fixture outside the window reads exactly `low` (0.0, DMX byte 0). With a fade it
  reaches exactly 0 at the end of the fade window. That value comes from an explicit branch, not
  from a ramp that only gets close.
- **Beat clock.**
  - The step position is `anchor step + (beats - anchor beat) / step length`, read from the engine's
    beat clock, which integrates phase. A BPM change therefore changes how fast the position moves,
    never where it is.
  - The first step starts on the next downbeat after Start (D6; it was the first whole beat), and the
    group is black until then.
  - A new step length (a new speed, or the flash fit doubling it) is taken only on a step boundary
    that lies on the new length's beat grid.
  - The position never runs backwards. A clock reset or a switch between audio and tap holds the
    current step, and the next step starts on the next whole beat.
  - With no beat at all (audio lost and no tap tempo), the group holds at `low`. When the beat
    returns, the group stays dark until the next whole beat and then carries on from the next step.
  - Reconfiguring a running chase keeps the step count. The new pattern takes over on the next step.
- **API:** `POST /api/effects/group-dimmer/start` with `"effect": "chase"` and any of `direction`,
  `speed_beats`, `width`, `fade`, `blocks`, `wings`, `phase_deg`, `high`, `low`.
  - The status adds `slots` (the steps, in order), `period_steps`, `step`, `step_beats_in_use`,
    `flash_limit_multiplier` and `lit`.
  - The top level lists `directions` and `speeds`.
- **UI:** the card's **Effect** choice gains **Chase**, with Direction, Speed, Width, Fade, Blocks and
  Wings in place of Decay and Downbeat only.
  - It lists the chase steps in order, and the fixture order under them.
  - It says when the flash limit has slowed the chase.
  - There are no hit or flash buttons. The show is automated and the card only configures and
    observes it.
- **Speed of computing a frame:** 200 fixtures with width 3, fade, blocks, wings and phase take well
  under a millisecond. The test's bound is 50 ms.

### The G2 flash limit and chases

The output stage counts a rise of 0.18 of full or more within 100 ms as a flash. It allows
`floor(hz)` of them (2 at the default strict limit) per slot, per fixture and per rig in any 1.1 s.
It slows a rise over budget into a fade.

- **The rig limit does not see a moving chase.** In a snap chase of steady width, one fixture goes
  dark in the same frame the next one lights, so the rig's mean light stays flat. The lit count can
  change from step to step: centre-out with an odd count (rings of 1 then 2), uneven wings, or a
  phase offset. In those cases the group's swing is counted against the rig size the engine reports.
  Five fixtures stepping from one lit to two is a rig flash; fifty is not.
- **The per-fixture limit is the one that matters.** Each fixture lights once a lap (twice for the
  inner fixtures of a bounce), so a short list at a fast speed is the risky case. The chase never
  lets the stage smear it. As D1 does, it doubles the step (x2, x4...) until no fixture has more
  rises in any window than the stage allows, with 5% tempo headroom, and it stays on the beat grid.
  A shorter step is only taken back once it fits a 3% faster tempo, so a BPM on the line does not
  flip the step length back and forth. One exception: when the tempo really changes (a new record)
  up past a limit, the
  longer step waits for a boundary on its own beat grid. A step or two can therefore still run at
  the old rate, and the stage may soften those few into a fade.
- **What that means at the default limit (2 a second):**
  - A forward chase of N fixtures needs a step of at least about 1.16 s / 2N.
  - 4 fixtures at 1/4 beat run as set up to about 103 BPM. Above that they step every 1/2 beat.
  - 2 fixtures at 1/4 beat at 128 BPM step every beat (x4).
  - 8 fixtures at 1/4 beat are never slowed below about 207 BPM.
  - 1 beat per step on 3 or more fixtures is never slowed at any normal tempo.
- **A slow fade is not a flash.** A crossfade that climbs less than 0.15 of full in 100 ms needs no
  budget and is never doubled. One example is a full-step fade at 60 BPM.
- **No budget at all** (a flash cap of 0 with a snap chase): no step fits, so the group is held at
  `low` and the card says "held dark".
- The tests run fitted chases through the real `OutputStage` at 96, 128 and 174 BPM, and centre-out on
  five fixtures. Every step arrives unslowed and every dark fixture is byte 0. Without the fit, 1/4
  beat on two fixtures at 174 BPM is limited by the stage and some steps arrive as fades.

## What changed (D4: dimmer waveforms)

- **`dimmer_wave.py`** is the pattern: shapes, phase offsets and the flash fit. **`group_dimmer.py`** runs
  it as `effect="wave"` with the same start, stop and status, the same beat source (detected beat, tap
  tempo when no audio arrives) and the same output path (`_apply_group_dimmers`, then the G2 output
  stage, then the console and the previs).
- **Shapes** (one cycle, from `low` at the bottom to `high`):
  - `sine`: starts at the bottom and peaks halfway.
  - `saw`: a triangle, straight up to the top halfway and straight back down, so it is smooth both
    ways. A falling sawtooth would snap up once a cycle, which is a flash, so it is not offered as
    "saw". `triangle` is accepted as another name for it.
  - `ramp`: rises over the cycle, then drops to the bottom at once. A drop is never a flash.
  - `square`: `high` for the first half, exactly `low` for the second half.
  - `pulse`: `high` for the first `duty` of the cycle (default 0.25, from 0.05 to 0.95), exactly `low`
    for the rest.
  - Every cycle starts at phase 0 on the beat. Square and pulse open on the beat, and the smooth
    shapes leave the bottom on it.
- **Speed** is in beats per cycle: 1/4, 1/2, 1, 2, 4 or 8. Any other value is refused; a wave never
  runs at a fixed rate in Hz.
- **Spread (MA2 style):**
  - `high` (default 1.0) and `low` (default 0.0) are the levels; they are the D1 `level` and `floor`.
  - `spread_deg` (default 360) is the phase across the ordered fixtures. Slot k lags the first slot by
    `k x spread / N` of a cycle, with N slots, so 360 rolls the wave once across the selection and the
    last fixture is one slot behind the first one, not in step with it. 0 moves the whole group
    together; 720 rolls the wave twice. The cap is 3600.
  - `groups` (0 is off) repeats the spread every that many slots. With groups 2, every second slot is
    in step.
  - `blocks` and `wings` work as in the chase: blocks of adjacent fixtures share a phase, and wings
    mirror the list so the wave runs from both ends.
  - Directions:
    - `forward`: the wave travels from the first fixture to the last.
    - `reverse`: it travels from the last to the first.
    - `bounce`: the phase runs forward for one cycle and back for the next, so the wave goes out and
      back with no jump at the turn. A bounced ramp rises over one cycle and falls over the next.
    - Centre-out and random are chase directions only, and the API refuses them for a wave.
- **Order** is always the selection order or the group's stored order from `selection_order`, never
  the fixture id or DMX address. A selection of 7, 2, 9, 4 at spread 360 puts 7 at 0°, 2 at 90°, 9 at
  180° and 4 at 270°, and the fixtures peak in that order.
- **Full black.** The bottom of every shape is exactly `low` (0.0, DMX byte 0) on the frames that go
  out, not just in the formula:
  - Square and pulse read exactly 0.0 for their whole off part.
  - A frame rarely lands on the bottom instant of a sine, saw or ramp. So the first frame after a
    smooth shape passes its bottom reads exactly `low`, and any level within half a DMX step of
    `low` is written as `low`.
  - The tests check that every fixture returns to exactly 0.0, and byte 0 on the wire, on every cycle.
- **Beat clock.** The cycle count is a `ChaseClock` with one step per cycle, so a wave behaves like
  the chase:
  - The position is `anchor + (beats - anchor beat) / cycle length`, read from the integrating beat
    clock, so a BPM change alters only how fast the phase moves, never where it is.
  - The first cycle starts on the next downbeat after Start (D6; it was the first whole beat), and the
    group is black until then.
    A fixture whose spread delays it is black until its own first cycle starts.
  - A new cycle length is taken only on a cycle boundary that lies on the new length's beat grid.
  - One difference from the chase: after a clock reset or a switch between audio and tap, a wave
    freezes where it is and the next cycle starts on the next whole beat. Parking at the end of the
    cycle, as the chase does, would be a jump, and on a ramp a snap up to full.
  - Reconfiguring a running wave keeps the cycle count. The new settings take over at the start of
    the next cycle.
- **API:** `POST /api/effects/group-dimmer/start` with `"effect": "wave"` and any of `shape`,
  `cycle_beats`, `spread_deg`, `duty`, `groups`, `blocks`, `wings`, `direction`, `high`, `low`.
  - The status adds `slots`, `slot_phase_deg`, `cycle`, `cycle_beats_in_use` and
    `flash_limit_multiplier`.
  - The top level lists `shapes`, `wave_speeds` and `wave_directions`.
- **UI:** the card's **Effect** choice gains **Wave**, with Shape, Speed, Phase spread, Duty (pulse only),
  Direction, Groups, Blocks and Wings. Each fixture is listed with its phase in degrees, above the
  fixture order. The card says when the flash limit has lengthened the cycle. There are no hit or
  flash buttons; the card only configures and observes the show.
- **Speed of computing a frame:** 200 fixtures with spread 720, blocks and wings take well under a
  millisecond a frame. The flash fit is built once per tempo; that frame, the slowest, is also tested
  under 50 ms.

### The G2 flash limit and waves

The output stage is unchanged. Its rule: a rise of 0.18 of full or more inside 100 ms is a flash. It
allows `floor(hz)` flashes (2 at the default strict limit) per slot, per fixture and per rig in any
1.1 s, and holds a granted flash open for 75 ms of attack.

- **A smooth wave is not a flash until it is steep.** A sine, saw or ramp that never climbs 0.18 in
  100 ms needs no flash budget at all. It is never slowed, even with the flash cap at 0. A full-depth
  sine stays under that line from a cycle of about 2 s.
- **A steep smooth wave would be softened by the stage.** One fast rise stays over the line for
  longer than the 75 ms attack, so it needs several grants. A full sine once a beat at 128 BPM climbs
  0.6 of full in 100 ms. Measured through the real stage, a 1 s full sine came out up to 86 DMX steps
  low, while a 1 s square passed untouched.
- **So the fit plays the real curve through the stage's own rule.** It runs one fixture's curve, and
  the group's swing in the rig's mean light, frame by frame at 60 fps. Then it takes the smallest of
  x1, x2, x4... on the cycle length at which no rise would be refused, as the chase and the bump do:
  slow down by doubling and stay on the beat grid.
  - The fit leaves the usual 5% tempo headroom. It takes a shorter cycle back only once that cycle
    fits a 3% faster tempo.
  - Square and pulse fit the same way as a chase step, by doubling on the beat.
  - With no flash budget, a full square or pulse is held at `low` and the card says "held dark".
- **What that means at the default limit (strict, 2 a second, full depth):**

  | Shape at 1 beat per cycle | 96 BPM | 128 BPM | 174 BPM |
  |---|---|---|---|
  | sine | 4 beats | 8 beats | 8 beats |
  | saw | 4 beats | 4 beats | 4 beats |
  | ramp | 2 beats | 2 beats | 2 beats |
  | square, pulse | 1 beat | 2 beats | 2 beats |

  - A 4-beat sine runs as set up to about 115 BPM.
  - Smaller swings (a lower `high` or a raised `low`) need less slowing; a swing under 0.18 never
    needs any.
  - The fit is checked against the real stage on a single slot. The fit's line for a full sine
    matches the stage's to 25 ms; for saw and ramp the fit is 25 ms optimistic, which the 5% headroom
    covers.
- The tests run every shape at 1/4, 1 and 4 beats per cycle, at 96, 128 and 174 BPM, with spread 0
  and 360, through the real `OutputStage`. In every case no frame is limited, every byte arrives as
  sent, and every fixture reaches byte 0 each cycle. Without the fit, a 1-beat sine at 128 BPM is
  limited by the stage.

## What changed (D5: energy-aware automatic intensity)

The show now picks and switches the group dimmer effects by itself during playback. Nothing is
programmed and there are no hit, flash or bump buttons. **`dimmer_auto.py`** decides *what* runs and
*when* it changes, and a private `GroupDimmerEffects` runs it. The output is therefore the D1-D4 code
itself, applied in `_apply_group_dimmers` just before `_emit_dmx`, then sent through the G2 output stage
to the console and the previs.

- **What runs.** The detector's section is read as a family: breakdown, intro and outro are *calm*;
  verse; chorus; buildup is *build*; drop. Energy is read as a tier (calm, mid, high) from the mean
  energy of the last whole bar.

  | Family | calm energy | mid energy | high energy |
  |---|---|---|---|
  | calm | sine, 4 beats a cycle, spread 360 | sine, 2 beats | sine, 2 beats |
  | verse | sine, 2 beats | odd/even | chase, 1 beat |
  | chorus | odd/even | chase, 1 beat | chase, 1 beat, bouncing, half the rig lit |
  | build | chase, 1/2 beat, then 1/4 beat once the energy rises 0.08 over the build's first bar (or reaches high) | | |
  | drop | a downbeat bump on every fixture **and** a 1/2-beat chase, on the same fixtures; the higher level wins | | |

  - A chase lights a share of the rig, normally a third of it, not one lamp.
  - A new chase lands with all of its width lit; it does not fill up step by step.
  - Each family has its own top level: calm 0.6, verse 0.8, chorus and build 0.9, drop 1.0.
  - A new wave lands with every fixture already inside its cycle, at its own phase, rather than each
    waiting dark for its phase delay.
  - Every level is scaled by the loudness, `min(1, envelope / 0.7)`, where the envelope is the energy
    smoothed over 0.8 s. Louder music is brighter, and the envelope alone climbs at most about 0.15
    of full in 100 ms, even from silence to full energy (the stage's flash line is 0.18).
  - Silence takes the scale to 0 at once.
- **Low is exactly 0.** Every layer's low is 0, and the scales multiply, so a fixture an effect has not
  lit reads 0.0 and DMX byte 0.
- **Order is the rig's geometry.** `selection_order` gives left to right, centre out or front to back,
  never ids or DMX addresses.
  - An order is only offered when the rig has spread on its axis. One truss row has no front and back.
  - Each new section family takes the next order in turn, never the one on stage, so the order varies
    between sections.
- **Fixtures.** The layer runs on the beams, the moving heads that `live_roles` gives the chase.
  - The other roles stay with the look. Washes and pars are the room's steady bed, the bars run their
    own pattern, and the strobes carry the accents.
  - A rig with no beams gives the layer every fixture except strobes. The status names the group:
    `beams` or `all`.
  - A fixture in an operator-started group belongs to the operator. It is taken out of the automatic
    order, and the manual start, stop and tap API works as before.
- **Anti-nervous rules:**
  - **On the bar.** A change lands on a bar line of the beat clock. The new effect's first hit and its
    chase or wave grid start on that line (`start(start_beat=...)`), and it lights from the frame the
    line is crossed, with no dark beat. A section the detector commits up to half a beat late still
    lands on the line it was meant for.
  - **Hold.** An effect stays for at least 2 bars. A drop is the only exception: it never waits, and
    lands on the next bar line.
  - **Phrases.** A change of energy inside one section waits for a phrase line (every 4 bars from the
    section's start). A build steps up on any bar.
  - **Hysteresis.** Mid is entered at 0.45 and left at 0.35; high is entered at 0.70 and left at 0.58.
  - **Recall.** A section family that returns starts with the order and energy tier it had the first
    time, so the second chorus looks like the first. This memory is forgotten on a new song or a new
    rig.
- **The drop's opening belongs to the look.** The musical contract wants the drop to land within
  250 ms as a sustained lift, with an accent and no fixture near black.
  - The look's drop pipeline already does that. So while the anticipation's committed lift or the
    detector's drop window is up, and for 4 s after the detector names the drop, the rig is crossed to
    the look over 0.15 s.
  - The director keeps deciding underneath, so the drop's bumps and chases are already on the bar grid
    when the rig is handed back.
  - The speculative dip before a drop scales the automatic levels as it scales the look's, so a drop
    that never comes only ever takes light away.
- **When it runs:**
  - Only during playback in auto mode: audio arriving, not 2 s of silence, the beat clock locked to
    engage, and neither the ambient hold nor the idle look up.
  - Otherwise the look keeps its intensity. A lost feed or a silent room is never held dark by an
    effect waiting for a beat.
  - The setting is `EffectsConfig.auto_dimmer_effects` and defaults to on.
- **API:**
  - `GET /api/effects/group-dimmer` now has an `auto` block. `GET /api/effects/group-dimmer/auto`
    returns that block alone. It holds the effect, its description, the rate asked for and the rate in
    use after the flash fit, the group, the order mode and order, the section family, the energy tier,
    the build stage, the loudness gain, whether the look has the drop, and the last few changes with
    their reasons.
  - `POST /api/effects/group-dimmer/auto` with `{"enabled": false}` switches it off.
- **UI:** the top of the Dashboard's "Group Dimmer Effect" card shows the automatic effect, its rate,
  group and order (with the order as numbered chips), and why it was picked. The only control is the
  on/off switch.
- **Speed:** a frame of the layer on 200 fixtures takes about 0.3 ms, and a landing frame (which builds
  the new pattern) under 10 ms. The test's bound is 50 ms.
  - This needed one D3 fix: the chase's steady-state table used to take about 300 ms to build for a
    67-wide chase on 200 fixtures.
- **Through the real output stage** at 128 BPM on 8 fixtures, the stage limited no frames:
  - a build's chase;
  - a chorus chase, then the handover to the look at the drop, the handback, and the layered drop
    groove (downbeat bump and chase).

  Every fixture the layer leaves dark is byte 0 on the wire.
- **What changed in other tests:** `test_live_library` measures the look's own intensity frame by frame
  (its dimmer effects against the one chase), so it now runs with `auto_dimmer_effects=False`.
  Everything else runs with D5 on and unchanged, including the musical contract (`tests/musical`), the
  idle look, `live_roles`, the accent governor and the drop anticipation tests.

## What changed (D6: phase lock)

Every group dimmer effect (bump, odd/even, chase, wave, and the automatic D5 layer) now keeps time
with the bar, not only with the beat.

- **Start on the downbeat.** A manual start waits for the next beat 1 of a bar on the beat clock,
  and the group is black until then. It lights from that frame, and no dark beat follows.
  - A start exactly on a downbeat lights on that frame.
  - If the bar line is voted elsewhere before the first step, the first step follows it.
  - An explicit `start_beat`, which D5 uses to land a change on the bar line it has just crossed,
    is kept. Within a beat of it, the first hit fires on it. Up to a bar after it, the run carries
    on in place with no late hit and no dark wait. D5 uses this when an operator takes some beams
    mid-bar and it restarts on the rest.
  - The bar's beat 1 comes from the engine's bar line. With tap tempo, the first tap is beat 1.
  - The status gives `first_step_beat`, the downbeat a start is waiting for, until it lands.
- **Phase reset** (chase and wave; `reset`: `none`, `bar`, or `phrase`, the default):
  - On a bar line, or a phrase line, a run whose lap does not start there jumps forward to the start
    of its next lap. Bar lines are the clock's live bar line. Phrases (every 4 bars) are counted in
    bars from the run's own first step, so a D5 change that lands on bar 2 of the clock's phrase is
    not reset three bars later. Counting is rounded to whole bars, so a bar line voted a beat
    elsewhere still counts.
  - A chase starts its lap again from its first step, and a wave starts its cycle again (out and
    back, for a bounce).
  - Laps count from the step the run started on. A D5 chase starts full, `width - 1` steps in, so a
    reset brings back the look it landed with.
  - The step count only goes forward. A reset skips steps ahead and never goes back.
  - A run already on the grid is left alone. Every speed is a power of two in beats, so after a
    downbeat start that covers most runs. Resets come into play for odd-length laps (5 fixtures),
    bounces, a run held through a clock reset or a source switch, and a moved bar line.
  - A lap longer than the line spacing doubles the spacing (every 2 bars, then 4...), so an 8-beat
    wave is never cut in half on every bar.
  - The bump and odd/even need no reset: their hits are already counted from beat 1 of the bar.
- **A reset never adds a flash.** Each run on its own already passed the flash fit, so only the jump
  itself can add a flash, and it is checked before it happens:
  - **Chase:** the flash fit's own test runs on the spliced run. No fixture, and not the rig, may
    have more rises in any 1.1 s than allowed, with the same 5% headroom. A jump that would light a
    fixture again too soon is refused.
  - **Smooth wave** (sine, saw, ramp): the wave never jumps up. Every fixture must land no higher
    than it was, and the wave must be gentle enough that its rises need no flash budget at all. In
    practice a wave with no phase spread resets through its bottom, and a spread wave usually
    cannot reset, because some fixture would jump up. So it keeps running.
  - **Square and pulse:** switching on at the line is the restart. The spliced curve is played
    through the stage's own rule (`stage_passes`), for each distinct phase (at most 16; more is
    refused) and for the rig. Only the window after the join is played, since a flash the join adds
    can only fall there. The slowest case (16 phases, bounce, an 8-beat cycle at 60 BPM) is tested
    under 50 ms.
  - A refused reset is counted (`resets_skipped_for_flash_limit`) and the next line tries again.
    The limit used is the effects' own, which is stricter than the stage's when strobes are off
    (2 a second rather than 3).
- **BPM changes.** Chases and waves already took their position from accumulated beat phase (a
  `ChaseClock` on the integrating beat clock, followed at no more than 1.04 times the tempo). D6
  tests this through the engine's real clock: kicks at 128, then 140, then back to 128, mid-chase
  and mid-wave. The step and the wave phase only move forward, each frame by at most its share of
  the tempo, and never a whole step at once.
- **The beat clock.** A steady 128 BPM settled on 126.7 BPM, and once jumped forward by a fraction
  of a beat. There were four causes:
  - **Neighbouring bins re-adopted.** On loose material (phase confidence around 0.1 to 0.3) the comb
    bins either side of the held tempo traded the lead several times a second. Each one won a
    "challenge" and was adopted. Every adopt parked the tempo on a bin (126.74, 127.50...) and moved
    the phase by up to half a beat, which is the measured 124 to 132 BPM wander and the forward
    jump. A challenger within 2% of the held tempo is now the same tempo, not a new one. Instead,
    a slow trim (16 s) follows the comb's own peak between bins, and it works whatever the phase
    confidence is. It only follows a real peak, one that stands at least 2% clear of its
    neighbourhood, so an empty comb cannot walk the tempo.
  - **The tempo came from a comb bin.** The bins are 0.6% apart: 126.74 and 129.03 are the bins
    either side of 128. When the phase loop was unsure, it never trimmed the tempo off the bin. The
    clock now reads the peak between bins (a parabola through three of them).
  - **The period loop followed an artefact.** Analysis blocks arrive about 21.5 times a second, and
    they do not divide the beat. So where a kick falls inside its block drifts in a slow sawtooth of
    about ±0.05 beat, and the loop (gain 0.10) followed it: a steady 128 read anywhere from 127.0 to
    129.6. The gain is now 0.01. It starts at 0.10 just after the clock takes a new tempo and
    decays over 4 s, so pull-in stays quick.
  - **A late timestamp reset the clock.** A block stamped at or before the last one reset it
    completely, and relocking snapped the phase by up to half a beat. That happens with the 15.6 ms
    tick of the Windows monotonic clock, or when the audio thread reads the frame time while the
    render thread moves it. Only a step back of more than a second now counts as a new time base.

  Measured on clean kick trains at 122 to 174 BPM, from three start phases: every case is within
  0.5 BPM by about 11 s, and a steady 128 then stays within 0.2 BPM. With an off-beat hit, level
  noise and ±10 ms block jitter (phase confidence about 0.25), a steady 128 stays within 0.45 BPM,
  with at most one adopt after the first 10 s. A tempo change of 128 to 140 is followed within
  about 4 s, and the phase never steps back or more than half a frame ahead (the existing slew
  cap).
  - **Limit:** material whose off-beat is as loud as its beat, under heavy noise, is ambiguous to a
    loudness comb. There the clock can still lose the tempo, or briefly sit about 1 BPM off at phase
    confidence near 0.1.
- **API:**
  - `POST /api/effects/group-dimmer/start` takes `"reset"`.
  - Each effect's status adds `reset`, `reset_every_beats` (after any doubling), `resets`,
    `resets_skipped_for_flash_limit`, `last_reset_beat` and `first_step_beat`.
  - The top level lists `reset_modes`, and the `auto` block gives the running layer's `reset`.
- **UI** (read only):
  - The Group Dimmer card's running chase or wave line says "restarts on each phrase (4 bars)" or
    "restarts on each bar", and how many resets the flash limit held back.
  - While a start waits, it says "starts on the next downbeat".
  - The Automatic dimmer line names the running layer's reset.
  - There is no new control, and still no hit, flash or bump button.
- **Hard rules kept:**
  - Off fixtures read exactly 0.0 (DMX 0).
  - Order is the selection order, never id or address.
  - The output stage's flash limit is untouched.
- **Speed:** a line frame on 200 fixtures (a chase reset check, a square wave reset played through
  the stage rule, and a bump) is tested under 50 ms.
- **Older tests:** the D3 and D4 tests now say their bar starts on beat 1, so their first step lands
  where it did before. The D1 downbeat test now expects the beat-0 hit that a start exactly on a
  downbeat makes.

## What changed (D7: layer mixing and masters)

Every group dimmer effect now goes through **one** mixer, `dimmer_mix.py`, called from
`_apply_group_dimmers` just before `_emit_dmx`. It has a fixed layer order, a defined way for each layer
to meet the layers below it, and levels that multiply.

- **Layer order, bottom to top:**

  | # | Layer | What it is | Combines with what is below | Settable |
  |---|---|---|---|---|
  | 1 | `base` | The running look, with the ambient hold or idle look on it | (the bottom) | no |
  | 2 | `auto` | The automatic dimmer layer (D5) | LTP (default) or HTP | mode and level |
  | 3 | `operator` | The operator's group dimmer effects (D1-D4, D6 timing) | LTP (default) or HTP | mode and level |
  | 4 | `safety` | The output stage's blackout latch and watchdog | always wins | no |

  - **LTP** (latest takes precedence): where the layer has a fixture, its level replaces everything below
    it. An effect's black is therefore exactly 0.0 (DMX 0), even over a lit look. This is the default for
    both layers, and it is exactly how D1-D6 behaved.
  - **HTP** (highest takes precedence): the higher of the layer's level and whatever is below it. An
    effect then only adds light, and its black shows the layer underneath. A chase in HTP over a lit look
    is a chase of peaks over the look, not a chase to black.
  - **Inside the operator layer**, groups always combine HTP with each other, as before: a fixture in two
    running groups takes the higher level.
  - **Ownership:** with the operator layer on LTP, a fixture in an operator group is taken out of D5's
    order (as in D5). On HTP, D5 keeps it, and the operator's effect adds to it.
  - **D5's handover** to and from the look's drop is still a 0.15 s crossfade on LTP. On HTP the layer
    fades in as a contribution to the highest-wins comparison.
- **Levels multiply:**

  `fixture level = effect level x group level x layer level`, then the layers combine as above, then
  the audience cap. In the G2 output stage come `x grand master x blackout/watchdog`, and then the
  flash limit.

  - The **group level** is a fader for one operator group (default 100%). It is applied before the
    groups are compared, so a group at 30% loses to a full group's 50% step.
  - The **layer level** is the playback level of the whole `auto` or `operator` layer (default 100%).
  - At 100% a level is not multiplied at all, so an effect's high and its 0.0 pass through unchanged.
  - **50% group x 50% grand master = 25% of the effect's high on the wire.** The byte is 63: the engine
    sends 127 for 0.5, and the stage floors 127 x 0.5.
- **Where the grand master is applied.** The task asked for the masters to be applied in one place
  before the G2 stage. The grand master is the exception, on purpose: it is still applied once, in
  the stage. The stage is the only place that sees every writer, so raw channel writes, the fixture test
  and walk mode stay under it too, and applying it in the mixer as well would square it. The mixer
  owns everything else in the chain, and its status reports the grand master and blackout after its
  own levels. With no stage attached, the engine applies the master once when it renders the frame, as
  before.
- **A level move is never a flash.** Every layer and group level glides at 0.5 of full a second. That
  is 0.05 in any 100 ms, far below the stage's flash line of 0.18. A group that is not running takes
  its new level at once, so it starts at it.
  - Scaling by 1 or less only makes rises smaller, so the D1-D6 flash fits stay valid. The fits are
    worked out on the unscaled effect.
  - A test pushes a group level from 0 to full under a running sine wave through the real stage, and
    the stage limits no frame.
  - **A mode switch does not glide.** Changing a layer from LTP to HTP mid-effect lifts every fixture
    in the effect's black to the look's level on the next frame. That can be a large rise; the output
    stage treats it as a flash and fades it if it is over budget. Switch modes between songs, not in
    the middle of a chase.
  - `reset` glides the levels back to full too: modes return to LTP at once, running groups and the
    layer levels glide to 100%, and levels for groups that are not running are dropped.
  - The output stage and its flash limit are unchanged.
- **The virtual dimmer (RGB and LED fixtures with no dimmer channel).** The fixture's `dimmer` is a
  virtual intensity channel: `_render_fixture` multiplies every colour channel by it. That covers red,
  green, blue, white, amber, UV, lime, indigo and additive CMY. The stage's patch marks those channels
  as intensity, so the master, blackout and flash limit treat them as dimmers.
  - Every dimmer effect therefore works on these fixtures unchanged.
  - Full black (0.0) is exactly 0 on every colour channel, including a white or amber channel the look
    has left lit.
  - The previs reads the same post-stage frames and takes such a fixture's level from its colour
    (`beamState.ts`), so the console and the 3D view agree.
  - D7 adds tests for this rather than new code.
- **API:**
  - `GET /api/effects/group-dimmer/mix` returns the layers in order, each with its mode, level and
    target (while gliding). It also gives the group levels (with `running`), `grand_master`,
    `blackout`, `audience_cap` and `chain` (the formula in words). `GET /api/effects/group-dimmer` carries
    the same data as `mix`.
  - `POST /api/effects/group-dimmer/mix` takes
    `{"layers": {"operator": {"mode": "htp", "level": 0.8}}, "groups": {"Front": 0.5}, "reset": false}`.
  - Only `auto` and `operator` can be set. A level outside 0-1, an unknown mode, or the `base` or
    `safety` layer is refused. `reset` returns to LTP and 100% everywhere.
  - These are settings that glide, never a hit.
- **UI** (read only): the Dashboard's "Group Dimmer Effect" card lists the layers bottom to top. Each
  line shows its mode ("LTP: replaces below", "HTP: highest wins", "always wins") and its level, and a
  gliding level shows "60% → 80%". Below that come chips for each running or non-full group level, and
  the grand master, the audience cap and the blackout state. It has no buttons, switches or sliders.
- **Hard rules kept:** off fixtures read exactly 0.0 and DMX 0 on the default LTP layers, on dimmer
  and colour channels alike. Order still follows the selection, never ids. There are no hit, flash or
  bump buttons. The flash limit is untouched. One output frame feeds both the console and the previs.
- **Tests** (`tests/unit/test_dimmer_layer_mix.py`, `tests/integration/test_api_group_dimmer_mix.py`):
  - Group level and grand master multiply a bump's high through the real `OutputStage`, with 50% x 50%
    giving 25% and black giving byte 0. This is also tested with no stage.
  - HTP and LTP stack two layers, in all four combinations.
  - The D5 layer, engaged in a verse: its layer level x the grand master scale its own levels on the
    wire. On HTP, an operator bump on one of its fixtures leaves that fixture in D5's order, and the
    fixture reads the higher of the two on every frame.
  - HTP over a lit look: the effect's black shows the look.
  - A virtual-dimmer RGB and RGBW+A+UV chase walks the selection order, with every off step at 0 on every
    colour byte and no frame limited by the stage.
  - The glide stays under the flash line.
  - A 200-fixture engine frame (half of them dimmerless, two groups, levels and master) plus the stage
    is tested under 50 ms. Measured: a median of 7 ms and at most 13 ms for the whole frame, of which
    the group effects and the mix take a median of 0.6 ms.

## What changed (D8: strobe and flash safety)

Strobes are now **off until someone switches them on**, a strobe is a **real strobe on the fixture's
shutter or strobe channel** where the profile allows it, every strobe rate is **clamped**, and there is
one **Stop All FX** control. Settings and arithmetic are in `strobe_safety.py`; the engine asks through
one predicate and one function; the G2 output stage enforces the result on the wire.

- **Off by default.** `StrobeSafety.enabled` starts `False`. It is remembered in `strobe_safety.json`
  next to the database, and a missing or unreadable file means off. Only
  `POST /api/effects/strobe-safety {"enabled": true}` switches it on.
  - While it is off, **no path strobes**, on a shutter or by flicking a dimmer:

    | Path | What stops it |
    |---|---|
    | The autopilot's drop and snare strobes | `strobe_armed()` in the live renderer |
    | The manual strobe (`/effects/strobe`, bursts, presets) and the drop sequence | `strobe_armed()` in the layer renderer |
    | The pro strobe overlay and the phrase white flash | `strobe_armed()` in the layer renderer |
    | The automatic dimmer layer (D5) and operator group effects (D1-D4) | They never ask for a strobe. They are dimmer effects, fitted to the stage's flash limit, which is at most 3 a second while strobes are off |
    | Raw channel writes, cues, the fixture test, walk mode, the older websocket renderer | The stage's shutter guard (below) |
    | The `strobe` test pattern | Refused with 409 by `POST /api/dmx/test/pattern` |
    | A dedicated strobe fixture | Held fully off by the stage, as before D8 |

  - **It can only tighten.** Switched on, a strobe still needs everything it needed before: the strobe
    layer on, a `conservative` or `performance` safety profile, no camera mode, and not a theatre,
    broadcast or corporate room. The status says which of these is blocking (`blocked_by`). All of
    them are one predicate now, `EffectsEngine.strobe_armed()`; `flash_policy()` returns it, so the
    stage's strobe switch and D1-D7's flash fit follow it too.
  - The accent governor switches the strobe layer on only inside an accent, frame by frame. So
    `strobe_armed()` is the per-frame gate, and the status goes by `strobe_ready()`: the same checks
    with the layer read as the operator left it. ARMED means "will strobe when the show asks".
  - **Stopping the server** with the last look held (the default) sends that look once more with any
    strobing shutter at its open value, so no fixture is left flashing with nothing to stop it.
- **A real strobe on the shutter channel.** The engine's one strobe path is `_drive_strobe(fixture, hz)`.
  It sets `fixture.strobe_hz`, and `_render_fixture` turns that into a byte using the profile's ranges
  from `channel_ranges.py`.
  - A fixture's **shutter** is used if its profile has a plain strobe range that can run at the rate;
    otherwise its **strobe** channel if that can. Its other shutter and strobe channels rest at their
    open value. Its dimmer is held steady and white for the strobe window, not flicked.
  - **Dimmer fallback.** A fixture with no such channel, with no plain strobe range (only random or
    pulse strobes), or asked for a rate below its range's slowest, strobes on its dimmer exactly as
    before D8. That goes through the G2 flash limit, which is unchanged.
  - The autopilot's **snare burst** always stays on the dimmer. It lasts at most 0.11 s, which is
    shorter than one period of any allowed rate, so it is one flash, not a strobe.
  - **Strobe off is the open value.** A strobe has to be asked for again on every frame. A fixture
    nobody asked for is back at its open byte on the next frame, so a renderer that stops asking
    cannot leave a fixture strobing. The same happens on blackout, on the idle look, when strobes are
    switched off, and when the engine is stopped (one last frame goes out with every shutter open).
- **Hz to DMX.**
  - If the range's name states its rates ("Strobe 1Hz -> 20Hz", "Strobe 2-12Hz"), the byte is a
    straight line between them across the range, rounded toward the slow end. "fast -> slow" ranges
    run the other way.
  - **If the profile has no Hz information**, the range is assumed to span **1 Hz to 30 Hz**
    (`ASSUMED_STROBE_HZ`) and the byte is a straight line across it. The top is high on purpose: a
    fixture that really tops out at 15 Hz then strobes slower than asked, never faster.
  - A **strobe channel with no ranges at all** is read by convention: 0 rests, 1-255 strobes slow to
    fast over the same assumed span. A **shutter with no ranges** is never strobed (nothing says which
    bytes strobe); it takes the dimmer fallback.
- **A clamped rate.** Every strobe rate is the lowest of:

  | Limit | Value | Why |
  |---|---|---|
  | `cap_hz` | 10 Hz by default, settable from 0.5 to 20 | The configured cap |
  | Hard maximum | 20 Hz | The cap cannot be set above it; a request for more is refused, not clipped |
  | Half the output tick | 20 Hz at the 40 Hz tick (15 at 30, 22 at 44) | A tick cannot render more |
  | The venue's flash cap (`strobe_hz_cap`) | 3 Hz as the app boots (`conservative`) | See below |

  - The venue's cap is included because the G2 flash limiter cannot see a shutter strobe: the byte sits
    still while the fixture flashes. Leaving it out would let a shutter flash faster than the venue
    allows a dimmer to. So as the app boots, a switched-on strobe runs at no more than 3 Hz until the
    safety profile is changed. `GET /api/effects/strobe-safety` lists every limit and the lowest.
  - The D8 cap is **never** passed to the stage as a flash limit. The flash limit is still the venue's.
- **The shutter guard in the G2 stage.** The stage now gets a second patch, `shutter_guards`: every
  shutter and strobe slot with the profile's reading of its bytes. On every frame, from every writer:
  - strobes off (or blackout, a master at zero, the watchdog's black): a byte that flashes the fixture
    is sent as that channel's open value;
  - strobes on: a byte in the plain strobe range that is faster than the limit is sent as the limit's
    byte, and a random or pulse strobe range is sent as open, because nothing says what rate it runs at.
  - It is one table lookup per universe. A 200-fixture frame with the guard is tested under 50 ms.
- **Stop All FX.** `POST /api/effects/stop-all` (`EffectsEngine.stop_all_fx`):
  - stops every operator group dimmer effect (D1-D4);
  - switches the automatic layer (D5) **off** and releases it. Left on, it would start again on the
    next bar. Turn it back on with its switch on the card;
  - stops every strobe source, puts every shutter at open, and switches strobes **off** (remembered),
    so the next drop does not start one again;
  - hands a forced section (an operator drop or build) back to the detector;
  - emits one frame at once, through the stage. It is **not a blackout**: the look stays lit, and
    blackout, the grand master and the D7 levels are left as they are.
- **API:**
  - `GET /api/effects/strobe-safety` returns `enabled`, `armed`, `state` (`off`, `armed` or `strobing`),
    `blocked_by`, `cap_hz`, `effective_max_hz`, `limits`, `hard_max_hz`, `active_hz`, and how many
    fixtures are strobing on shutters and on dimmers.
  - `POST /api/effects/strobe-safety` takes `{"enabled": true, "cap_hz": 8}`, either or both. A cap
    outside 0.5-20 is refused (422) and nothing changes.
  - `POST /api/effects/stop-all` takes no body.
- **UI:** the Dashboard has a small "Strobe Safety" card. A chip reads **Strobe OFF**, **Strobe ARMED** or
  **STROBING 6.5 Hz**, next to "cap 10 Hz" (and "held to 3 Hz here" when another limit is lower). The
  one button is **Stop All FX**, a safety control, allowed despite the no-hit-buttons rule. There is
  no switch for enabling strobes on the card: that is an API call, on purpose.
- **Hard rules kept:** every byte still goes through the G2 stage, and the flash limit is not loosened
  anywhere. Full black is still exactly 0 and D1-D7's selection order is untouched (their tests pass
  unchanged).
- **Known limits:**
  - The G2 flash limiter, the venue simulator and the test suite's flash counters **cannot see a shutter
    strobe**. They count rises in light, and a strobing shutter makes none. The rate is held by the
    clamp and the shutter guard instead. The 3D previs does not draw a shutter strobe either: it shows
    those fixtures steady white for the window.
  - **Shutters are not synchronised.** Each fixture's shutter runs on its own clock, so twelve
    fixtures at 3 Hz are twelve 3 Hz strobes out of phase, and the room can see more than 3 flashes a
    second in total. The stage's rig-wide limit counts dimmer rises and cannot see this. A dimmer
    strobe is one grid for the whole rig and does not have the problem. If the rig-wide count matters
    more than a real shutter strobe at a venue, leave strobes off there.
  - A profile whose stated or assumed rates are wrong gives a wrong rate. The assumed 1-30 Hz span
    errs slow; a profile that states a range slower than the fixture really runs errs fast.
  - A slot the patch cannot read (an unpatched universe, the unpatched demo rig) is not guarded.
  - A shutter with no ranges is only guarded while strobes are off: 1-254 are sent as 255. Switched
    on, those bytes pass as written.
  - The manual strobe (`/effects/strobe`) is stopped by the section templates on the next frame while
    templates are on. That was so before D8 and is unchanged.
  - A flash's length on a shutter is the fixture's own. The `strobe_max_duty_cycle` setting only
    shapes the dimmer fallback.
  - Changing the default means the show no longer flashes on drops out of the box, at any profile,
    until strobes are switched on.
- **Tests** (`tests/unit/test_strobe_safety.py`, `tests/integration/test_api_strobe_safety.py`,
  `frontend/src/__tests__/StrobeSafetyPanel.test.tsx`):
  - Off by default. Two seconds of the same show, once left alone and once with every strobe asked
    for: the staged frames are identical byte for byte, the shutter sits at its open value and no
    dimmer flashes. The autopilot's drop with D5 on, a raw shutter write, and a strobe level set on a
    fixture by hand are tested the same way.
  - Switched on, the shutter byte is inside the profile's strobe range at the byte for the rate.
  - A 15 Hz burst is clamped to the cap, to a lower cap, and to half the tick; the venue's 3 Hz bounds
    a shutter strobe; the D8 cap never raises the stage's flash limit.
  - A fixture with no strobe channel strobes on its dimmer and stays within the stage's flash limit.
  - Stop All FX stops two group effects, the D5 layer and the strobes, opens the shutters, leaves the
    look lit with no blackout, and every frame goes through the stage.
  - The settings API round trip, validation and the refused test pattern. The settings file round
    trip, with junk read as off.
  - On an engine with the accent governor attached (as the app runs it): the status stays ARMED
    between accents, and with strobes off the governed, `performance` engine makes no flash at all.
  - The transmitter stopping mid-strobe sends the held look once more with the shutters open.
  - **Older tests that changed.** Their helpers now switch strobes on explicitly where they mean
    "strobes allowed": `tests/musical/metrics.py` (both engine builders), `test_accent_governor.py`
    (`shipped_engine`), `test_live_strobe.py`, `test_strobe_fixtures_off.py`,
    `test_value_ranges_strobe_off.py`, `test_output_stage_wire.py` and `test_idle_look.py`. These
    assertions changed with the contract:
    - `test_strobe_fixtures_off.py`: with strobes off, a batten's own strobe channel now rests at 0
      (it used to pass through as written); with strobes on, a strobe fixture's rate byte is held to
      the cap (three tests); the engine-render writer asks through `_drive_strobe`.
    - `test_idle_look.py`: a strobe level left on a fixture is cleared on the next frame (it used to
      stay on the wire until the idle look began).
    - `test_live_strobe.py`: its flash counter skips fixtures strobing on their own shutter, because
      it counts dimmer flashes.

## What changed (D9: fixture realism)

Each fixture profile now says how its lamp turns a level into light: a **dimmer curve**, applied to the
bytes on the wire, and a **lamp response** (rise and fall times), which the 3D previs uses to draw the
lamp. Code: `backend/app/services/dmx/fixture_realism.py`, the curve step in `output_stage.py`, and
`frontend/src/components/rig/previs/intensityFollow.ts`.

- **Curves** (`dimmer_curve`):

  | Curve | Shape | Byte 128 goes out as |
  |---|---|---|
  | `none` | raw: the bytes are left alone, for a fixture with its own curve | 128 |
  | `linear` | straight | 128 |
  | `square` | square law, x², slow start | 64 |
  | `inverse_square` | 1 - (1 - x)², fast start | 192 |
  | `s_curve` | smoothstep 3x² - 2x³: slow at both ends, fast through the middle | 128 |

  - Every curve sends **0 as exactly 0 and 255 as exactly 255**. That is set in the table, so it does
    not depend on rounding. Any level above 0 goes out as at least 1, so a lit fixture never reads dark.
    Every curve is monotonic. Full black is still DMX 0 on every curve.
  - Each curve is a 256-entry table, built once.
- **Lamps and their defaults** (`lamp_type`, `rise_ms`, `fall_ms`):

  | Lamp | Curve | Rise | Fall | Why |
  |---|---|---|---|---|
  | `led` | linear | 0 ms | 0 ms | The driver follows the byte within a frame |
  | `tungsten` | square law | 200 ms | 350 ms | A filament's thermal lag; it cools slower than it heats. Square law gives a fader travel that looks even |
  | `discharge` | linear | 50 ms | 50 ms | The arc stays lit; a mechanical dimmer flag and shutter do the dimming |

  - Each value is optional on the profile. If it is unset, the profile takes the lamp's default.
  - If the profile does not name its lamp, the lamp is **inferred from evidence only**:
    - an `led_par` or `led_bar` type, or a profile with RGB emitters (`has_rgb`), is always an LED, whatever
      its name says. An "RGBW PAR 64" is an LED in a PAR 64 can, and an emitter is stronger evidence than
      a housing's name;
    - a `dimmer` fixture type (a conventional dimmer channel) is tungsten;
    - words in the model name or categories: "halogen", "tungsten", "PAR64", "Fresnel", "Source Four" are
      tungsten; "MSD", "HMI", "Platinum", "discharge" are discharge; "LED" is LED (and wins, because an
      "LED PAR 64" is an LED);
    - with no evidence, a fixture is an LED.
  - A moving head's type alone is not evidence, so LED movers are never drawn ramping by mistake.
  - OFL imports read `physical.bulb.type` and GDTF imports read the Beam geometry's `LampType`. A new
    import therefore names its lamp when the source does.
  - The engine's own `Fixture` defaults to an LED (linear, instant). The demo rig and every fixture built
    without a profile send exactly the bytes they sent before D9.
- **Where the curve is applied: once, in the G2 output stage.** In `OutputStage._process` the order is:
  1. inversion;
  2. `x grand master x blackout/watchdog`;
  3. **the curve**;
  4. the strobe hold-off;
  5. the flash limiter;
  6. the shutter guard.

  So the full chain is: effect x group x layer (D7), the audience cap, the grand master, the curve, then
  the flash limit.
  - **After the master.** A 50% level at 50% master is curved once, as byte 63. It is not curved twice,
    and it is not `curve(full) x 0.5`. The master is not applied anywhere else, so neither is the curve.
  - **Before the flash limiter.** The limiter judges the bytes that really go out. An inverse-square
    curve turns a free linear rise of 0.157 of full into 0.29 of full, which is a flash, and the limiter
    counts it (tested). Putting the curve after the limiter would let it slip flashes past.
  - **Which slots.** A fixture with a dimmer channel is curved on that channel (and on each repeat,
    `dimmer_2`), byte by byte. A fixture with no dimmer channel (the **virtual dimmer**) is curved on its
    additive colours together: the brightest colour takes the curve exactly, and the others are scaled
    by the same factor, so the hue holds. Subtractive CMY flags, `dimmer_fine`, position, shutter and
    unpatched slots are never curved. A slot named twice is curved once.
  - The engine hands the curves to the stage with the rest of the patch
    (`FixtureGroupManager.dimmer_curve_patch()`, `set_patch(dimmer_curves=...)`). The curve is part of
    the engine's patch key, so a profile edit re-patches the stage on the next frame.
- **The lamp response is a model, not smoothing on the wire.** Nothing in the output path reads
  `rise_ms` or `fall_ms`. A 0-to-full step on a tungsten profile is byte 255 on the very next staged
  frame (tested), so DMX still snaps and D9 adds no latency on the wire. The curve itself is one table
  lookup per curved slot: a 200-fixture frame with curves is tested under 50 ms, and the added time is a
  fraction of a millisecond.
- **The previs** (`intensityFollow.ts`, called from `RigVisualizer`'s per-fixture frame loop, through refs
  and with no React state per frame):
  - The fixture's response comes from the `realism` block its profile carries (below). A fixture with
    no data is drawn as sent.
  - **LED: instant both ways.** A 0-to-1 step reads 1 on the next frame, and a fall reads its new level
    on the next frame. The D1 fall ease (15 per second) was generic smoothing and has been removed.
  - **Tungsten and discharge** slew at a fixed rate. A full-scale rise takes the rise time and a
    full-scale fall takes the fall time, and the lamp arrives at the sent level exactly, so a dark lamp
    draws exactly 0 with no lens tail.
  - A change the lamp completes within one frame is taken exactly as sent.
  - **Colour.** A fixture whose colour carries its level (RGB with no dimmer) is split into level (the
    brightest colour) and hue. The response applies to the level, and the hue snaps. The old colour ease
    from black at 15/s used to soften every snap on RGB pars. A dark fixture keeps its last hue, so a
    lamp fading down keeps its colour.
  - Beams are drawn one component per fixture, not instanced (only the crowd is instanced). That has not
    changed; the response is a few comparisons per fixture per frame.
- **API:**
  - `GET /api/fixtures/{id}/realism` returns:
    - `set`: what the profile sets, with null meaning the default;
    - `realism`: the values in force, with labels, `instant`, and `source` for each value (`profile`,
      `default` or `inferred`);
    - `options`.
  - `POST /api/fixtures/{id}/realism` takes any of `dimmer_curve`, `lamp_type`, `rise_ms` and `fall_ms`:
    - only the fields sent change, and null resets a field to the lamp's default;
    - an unknown curve or lamp, a time outside 0-5000 ms, or an unknown field is refused with 422, and
      nothing changes;
    - running fixtures built from the profile take the change at once (`live_fixtures_updated`), with
      no rig reload, so running effects carry on.
  - `GET /api/fixtures/realism/options` lists the curves, and the lamps with their defaults.
  - Profile responses include the four raw fields.
  - The rig's fixture data, which the previs receives (`GET /api/rigs/{id}`, and the demo rig), includes
    the resolved `realism` block for every fixture.
  - The output stage status adds `dimmer_curved_slots`.
- **DB:** migration 013 adds four nullable columns to `fixtures`: `dimmer_curve`, `lamp_type`, `rise_ms`
  and `fall_ms`. It only adds them, and unset means the default.
- **UI** (read only): the rig editor's fixture details end with one line, for example "Dimmer curve:
  Square law · Tungsten, rises in 200 ms, falls in 350 ms" or "Dimmer curve: Linear · LED, instant".
- **Hard rules kept:**
  - Every byte still goes through the G2 stage, and the flash limit and the D8 strobe safety are not
    loosened.
  - Off is exactly 0 on every curve.
  - Selection order is untouched.
  - The D1-D8 tests pass unchanged, because the engine's default curve is linear.
- **Known limits:**
  - **The previs draws RGB fixtures with no dimmer a little differently.** It now gives the beam a full
    hue at a lower level, where it used to give a dim colour at full level. The beam's alpha and the
    pool light are linear in level, so the overall brightness is about the same, but the dark-colour lift
    in the haze (`luminance < 0.09`) now applies to every pure blue.
  - **The defaults change real output for one kind of profile.** A profile with no RGB emitters whose type
    is `dimmer`, or whose name says tungsten, now goes out on a square law, so its mid levels are lower than before D9. Set
    `{"dimmer_curve": "linear"}` on it to go back.
  - The curve is not applied to a frame rendered with **no output stage** attached. Only tests do that;
    the live app always has a stage.
  - On a **multi-cell fixture with no dimmer**, the virtual-dimmer curve is taken from the brightest
    colour across the whole fixture, not per cell.
  - A 16-bit dimmer's fine byte is not curved, just as the master does not scale it.
  - A colour's own dimness counts as level on a fixture with no dimmer. That is how the stage already
    reads such fixtures.
  - Settings are per profile: every fixture of a profile shares them. There is no per-instance override.
  - The response model is a constant slew, not a thermal model. It ignores the real fixture's own
    internal curve and any preheat.
- **Tests:**
  - `tests/unit/test_fixture_realism.py`:
    - every curve maps 0 to 0 and 255 to 255, is monotonic, and sends lit levels as at least 1;
    - the square-law midpoint is below linear, inverse square is above, and the S-curve has its shape;
    - lamp inference, defaults and their sources;
    - the stage curves a slot once, after the master, never twice and never compounding frame to frame;
    - the virtual dimmer keeps the hue;
    - the limiter judges curved bytes;
    - a chase step off reads exactly DMX 0 through every curve, through the engine and the real stage;
    - a chase on RGB pars with no dimmer: every off step is 0 on every colour byte, and the lit peak is
      `curve(peak x master)`, so the curve is applied once, at full master and at half;
    - a profile edit re-patches the stage;
    - the response data is in the fixture payload;
    - a tungsten snap leaves on the same frame;
    - a 200-fixture frame with curves stays under 50 ms.
  - `tests/integration/test_api_fixture_realism.py`: GET and POST, validation and 404, the rig payload,
    and a live edit reaching only that profile's fixtures.
  - `frontend/src/__tests__/previsIntensityFollow.test.ts`:
    - an LED steps instantly both ways;
    - tungsten ramps over its rise time and falls to exactly 0 over its fall time;
    - an RGB par's snap is not softened;
    - the level and hue split;
    - the detail line's wording.
  - **Older test changed:** the D1 case "eases a fall to a level above zero" in
    `previsIntensityFollow.test.ts` is replaced on purpose: an LED fall is now drawn as sent.

## What changed (D9b: flash fits that know the dimmer curve)

Before D9b, the D1-D6 flash fits worked on the level the effect asks for. But the G2 stage puts each
profile's dimmer curve on the bytes (D9) *before* its flash limiter, so the limiter judged
`curve(level)`, not the level. Square law, S-curve and inverse square are each steeper than linear
over part of the range. A wave or faded chase fitted for linear could therefore reach the limiter on
those fixtures and come out as a fade. That was safe, but not what was planned.

Code: `backend/app/services/effects/dimmer_curve_fit.py`, and `fits`, `reset_fits` and `fit_multiplier`
in `dimmer_wave.py` and `dimmer_chase.py` (each now takes `curves`).

- **Where the curves come from.** The engine builds them where it patches the stage
  (`EffectsEngine._stage_curve_map`, from `fixture_dimmer_curve`), so the fits read exactly the fixtures
  the stage curves, and a profile edit reaches both on the same frame. The map is passed as
  `BeatInput.curves`, which holds only non-linear fixtures. A rig held off the wire, or an engine with no
  stage, has no curves, because nothing on the wire is curved.
  - The map is also read on the very first frame, before the stage has been patched. Otherwise the
    first fit would be linear, and a correction to a longer step would wait for a boundary on its own grid.
- **What the fits judge.** Each fixture's level goes through its own curve, `curve(level)`, before the
  stage's rule is applied.
  - **Waves:** each distinct curve in the group is played through the rule (`stage_passes`) on its own,
    and the rig limit is played on the group's sum, each fixture on its own curve.
  - **Chases:** a snap step is the whole curved swing, `curve(high) - curve(low)`, under the D3 count
    rule. With `low` 0 and `high` full that is unchanged, because 0 and full are fixed points. A **faded**
    chase is also played frame by frame, for each fixture's lap and for the group's sum. A bent ramp can
    stay over the stage's line for longer than one granted attack, which a count cannot see. A curved
    crossfade also no longer sums flat (x² + (1-x)² dips to a half), so the rig's mean light can swing
    on every step.
  - **A curved fade is checked across the whole tempo headroom**, from 95% to 100% of the step in
    0.5% steps, not only at its fast end. A bent fade is not monotonic in its length: a slightly
    longer one can stay steep past the stage's 75 ms attack and need one more grant. A sweep of
    8,418 fitted chases found none failing anywhere inside its band.
  - The frame-by-frame rule used here (`frames_pass`) is the wave's `stage_passes`, worked out with
    numpy except for the grants. It is tested to agree with `stage_passes` on 400 random runs. The
    group's sum is skipped when the fixtures whose fade-up can overlap one look-back could not lift
    the rig's mean light past the line even together. That is the case on any large rig.
  - **Bump and odd/even:** the snap is one frame and the decay only falls, so a hit is one flash on
    every curve. Their stride and runtime guard are unchanged. The tests show them unslowed on every curve.
- **Mixed groups** fit to the strictest fixture: each curve in the group has to pass, and the rig check
  sums every fixture on its own curve. Linear fixtures in a mixed group count too.
- **Master scales.** A lower master only makes a linear or square-law rise smaller (`(m·x)² = m²x²`).
  The S-curve and inverse square are steepest *inside* their range, so a master below full can move a
  raised `low` onto the steep part. Fixtures on those two curves are therefore also checked at 0.75 and
  0.5 of full.
- **Lamp response** (`rise_ms`, `fall_ms`) is not read: nothing on the wire applies it (D9), so the stage
  never sees it.
- **Hard rules kept:**
  - The G2 flash limit is untouched.
  - The fits only slow down by doubling on the beat grid, as before.
  - Off is exactly 0.0 and byte 0.
  - Selection order and phase continuity are unchanged: the curves change only *which* multiplier is
    chosen, and the clock takes it on a boundary as it always did.
  - **Linear and raw fixtures take the old code path**, so their output is identical to before, byte
    for byte (tested on a deterministic clock across tempo changes, with linear, raw and no curves).
- **What it changes, at 128 BPM, at the fits' limit (2 a second), full depth, four fixtures.** These
  are the cycle or step lengths in use:

  | Effect as set | linear | square law | S-curve | inverse square |
  |---|---|---|---|---|
  | saw wave, 1 beat a cycle | 4 beats | 8 | 8 | 8 |
  | ramp wave, 1 beat a cycle | 2 beats | 4 | 4 | 4 |
  | sine wave, 1 beat a cycle | 8 beats | 8 | 8 | 8 |
  | snap chase, 1/4 beat a step | 1/2 beat | 1/2 beat | 1/2 beat | 1/2 beat |
  | chase, fade 1, 1/2 beat a step | 1/2 beat | 4 beats | 4 beats | 4 beats |
  | chase, fade 0.5, 1 beat a step | 1 beat | 1 beat | 8 beats | 8 beats |

  The stage's own limit at boot is 3 a second, and the fits use the stricter 2 a second. So without
  D9b, a ramp or faded chase was the case that really reached the limiter on a curve. The tests show
  each such case cut without D9b (`limited_frames > 0`) and passing with it.
- **UI (read only):** when a curve is what forced the fit, the Group Dimmer card's note names it:
  "cycles every 8 beats (flash limit: Square law dimmer)", or "held dark: no step fits the flash limit:
  S-curve dimmer". The status gives `flash_limit_curves`, a list of curve labels, which is empty when the
  effect would be slowed as much on linear fixtures. That comparison runs only when the status is read,
  never on the frame that refits. Linked (D10) runs report it too. There are no new controls.
- **How to try it:**
  1. Give a profile a curve through the API (the rig editor shows it, read only), for example `POST /api/fixtures/{id}/realism
     {"dimmer_curve": "square"}`. Running fixtures take it at once.
  2. Start a 1-beat ramp wave on those fixtures at about 128 BPM:
     `POST /api/effects/group-dimmer/start {"group": "pars", "effect": "wave", "shape": "ramp",
     "cycle_beats": 1}`.
  3. The card reads "cycles every 4 beats (flash limit: Square law dimmer)". On linear fixtures the
     same wave runs every 2 beats with a plain "(flash limit)". While it runs,
     `GET /api/dmx/transmit-status` shows `output_stage.limited_frames` not going up.
  4. Set the profile back with `{"dimmer_curve": "linear"}`. Note that `null` resets the curve to
     the lamp's default, which on a tungsten profile is square law. The next fit is the linear one
     again, taken on a cycle boundary.
- **Known limits:**
  - **Faded chases on linear fixtures can already reach the stage limiter (from D3, unchanged here).**
    D3's count rule treats a faded rise as one flash. A fade longer than the stage's 75 ms attack that
    still climbs more than 0.18 of full in 100 ms needs several grants. Through the real stage, a fade-1
    chase at 1 beat a step on four linear fixtures is limited at 96-174 BPM, and so is fade 0.5 at 1/2
    beat at 128 BPM. (At 174 BPM that one measured limited only because the beat clock fell to 124.9
    mid-run; since task #59 it holds 174 and passes.) D9b uses the frame-by-frame rule only for curved fixtures, because changing
    linear output was out of scope. A curved group's note never blames the curve for this: it is compared
    with the same rule on linear.
  - A curve changed while an effect runs, like a real tempo change, waits for a boundary on the new length's
    grid. A step or two can still run at the old rate.
  - The master check uses three scales (1, 0.75, 0.5), not every master. The fits' 5% tempo headroom and
    the stricter 2-a-second fit limit cover the gaps in between. A master *above* the fit's level never
    happens: the master only scales down.
  - A fit for a long, faded, curved chase on a big rig is slower to work out than the linear one. It
    runs once per tempo or configuration, and a 200-fixture refit is tested under 50 ms.
- **Tests:**
  - `backend/tests/unit/test_dimmer_curve_fits.py`: waves (saw, ramp, sine), faded chases, snap chases,
    the bump and odd/even, on square law, S-curve and inverse square. All run through the engine and the
    real `OutputStage` with the curves patched (`dimmer_curved_slots` checked). The test asserts no limited
    frame and that every staged byte is exactly `curve_lut[byte sent]`, with dark fixtures at byte 0.
  - Controls: the pre-D9b fit on the same fixtures is cut by the stage.
  - Also: mixed groups, linear frames unchanged, the note's curves, a D10 linked wave, master 0.75 and
    0.5, and a 200-fixture refit under 50 ms.
  - `frontend/src/__tests__/GroupDimmerPanel.test.tsx`: the note's wording and no new buttons.

## What changed (D10: dimmer plus movement)

Two things, both in the existing paths: heads **move in black** when the automatic look engine changes
look, and a group dimmer chase or wave can be **linked to the heads' pan/tilt wave**, so light rolls with
the movement. Code: `move_in_black.py`, `movement_link.py`, `live_looks.wave_timing`, the linked step in
`group_dimmer.py`, the D5 choice in `dimmer_auto.py`, and `_apply_move_in_black` in the engine.

- **Move in black (MIB), on by default.**
  - When the live renderer's look library takes a new look (a new section or phrase), every head that
    already has a position is held on the look it is showing. The old movement keeps running, so a lit
    head neither jumps nor freezes. A phrase recolour on its own holds the heads' colour the same way.
    Only the beams' base colour is held: white accents and strobe white still come through.
  - After the D7 mix, as the last step before `_emit_dmx`, each waiting head is checked on the frame
    going out:
    - **Dark** (engine level exactly 0.0, or a master or blackout at 0): it starts toward its new
      position and takes its new colour **on that frame**. The output stage only ever limits rises, so an
      engine level of 0.0 is always DMX 0 on the wire: the position bytes change on a frame whose dimmer
      byte is 0.
    - **Still lit after `max_wait_beats`** (default 2 beats, on the beat clock; a stopped clock also ends
      the wait after that many seconds): it glides to its new position at the head's own rate
      (`live_moves`, the same glide a look change always used), and its colour crosses over 1 beat.
  - **No intensity is touched.** The dimmer bytes are the same with MIB on or off, frame for frame
    (tested), so MIB adds no latency to the light. The stage itself costs a dictionary pass over the
    waiting heads.
  - A dark frame **starts** the move; it does not finish it. Heads still never turn faster than
    `MAX_PAN/TILT_DEG_PER_S`, so the head-speed tests stand unchanged.
  - Not held: the first look of a show (there is nothing before it), and anything while the ambient
    hold or the idle look have the rig, because those move the heads themselves.
  - **The older travel dip** (`_apply_mib_transition`, `config.mib_enabled`, from the section templates)
    is a different thing: it darkens a head while it travels, and it runs on the legacy renderer only.
    It is unchanged. The section templates rewrite `config.mib_enabled` every frame, which is why the D10
    switch is separate.
- **Dimmer linked to the movement** (`link: true` on `POST /group-dimmer/start`, chase or wave).
  - The renderer publishes its movement each frame as a `MovementWave`: the cycle in beats
    (`cycle_beats / speed`, after the look's speed fit) and, for each head, the fraction of a cycle at
    which it is at the **top of its wave**. The top is the furthest lean of a tilt, the far end of a
    circle's tilt, the full swing of a sweep, and the open end of a fly. That is `live_looks.wave_timing`,
    the same arithmetic the heads are aimed with.
  - **Order:** the group's fixtures in the order they reach the top, from the one that tops first. Heads
    at the same phase share a step: a ripple's mirrored pairs, or one truss of a rows look. Ties keep the
    selection order, never ids. A fixture that is not in the wave goes with the fixture before it in the
    selection.
  - **Phase:**
    - A linked chase's step `k` starts at its heads' top, so the lit head is the one leaning furthest
      out (tested against the rendered tilt).
    - A linked wave has each head's phase set from its top, so its swell peaks there: the middle of the
      lit part for sine, saw, square and pulse, and just before the drop for a ramp.
    - Steps can be uneven, because a ripple's tops fall in half a cycle.
  - **Speed:** one lap per movement cycle, or `link_laps` 2, 4 or 8 laps a cycle. It is in beats, never Hz.
  - **Beat clock:** the position is `beats / cycle - lead top`, read through the effects' `BeatFollower`.
    It never runs backwards and never faster than 1.04 times the tempo. It is continuous through a BPM
    change because the beat clock integrates phase (tested at 128, then 140, then 128). D6 resets are off
    for a linked run, because its phase is the movement's.
  - **Flash fit:** the D3 and D4 fit, made by whole movement cycles (x2, x4...). The steps are spread over
    the longer lap, and each one still lands on its own heads' top. The chase is fitted on its shortest
    step, so uneven steps can only make it safer.
  - **Movement stops** (a look that holds still, the rebuild renderer off, link switched off, or heads
    still waiting to move in black): the effect keeps its last order and runs on at its last rate from
    where it is, with no jump. When a movement runs again, or a different one starts, the effect takes it
    at the start of its next lap.
- **Automatic (D5).**
  - The build's and the drop's chases link to the movement when a wave is running with **at least 3
    phases** across the layer's fixtures. One phase is a unison look, which is a rig pulse, not a chase.
  - The wave counts as running for 4 beats after it was last seen, so the MIB gap at a look change does
    not flip the choice.
  - Laps are chosen so the step stays near the table's 1/2 or 1/4 beat, so a build still speeds up.
  - The width is a third of the movement's steps.
  - Linking changes the look D5 compares, so a switch lands only by the D5 rules: on the bar, after the
    2-bar hold, and on phrases.
  - The look engine's own look changes use MIB as above.
- **API:**
  - `GET /api/effects/group-dimmer/move-link` returns:
    - `mib`: `enabled`, `max_wait_beats`, `waiting` and `waiting_fixtures`, `fading_colour`, and the
      counts `moved_in_black` and `moved_after_wait`;
    - `link_enabled`;
    - `movement`: `running`, `look`, `motion`, `cycle_beats`, `heads`, `phases`;
    - `linked`: each linked effect's group, `state` (`linked`, `holding` or `waiting`), order, phase and
      lap length;
    - `auto_linked`.

    `GET /group-dimmer` carries the same data as `move_link`.
  - `POST /api/effects/group-dimmer/move-link` takes `{"mib_enabled": true, "max_wait_beats": 2,
    "link_enabled": true}`, any of them. A wait outside 0.25-16 beats, a non-boolean or an unknown field is
    refused with 422, and nothing changes.
  - `POST /group-dimmer/start` takes `link` and `link_laps`. A linked bump or odd/even is refused (400).
    A linked effect's status adds `linked`, `link_state`, `link_order`, `link_steps`, `link_phase`,
    `link_lap_beats`, `link_cycle_beats` and `lit`.
- **UI** (read only): the Group Dimmer Effect card shows:
  - "Move in black: on (waits up to 2 beats) · 3 fixtures waiting in black";
  - a line per linked effect, such as "Linked to movement: group Beams · order mh2 → mh1 → … · phase 38% · lap
    8 beats" ("movement stopped, running on" while it holds);
  - "Automatic chase linked to movement";
  - a movement chip.

  There are no buttons, switches or sliders; settings go through the API.
- **Defaults:** MIB on, 2 beats, link on. No DB migration: the settings live in the engine, like the D7 levels.
- **Hard rules kept:** every byte still goes through the G2 stage. The flash limit, D8 and the D9 curves
  are untouched. Off is exactly 0.0 and DMX 0, including through a look change and in a linked chase.
  Order is the selection's or the wave's, never ids.
- **Known limits:**
  - **The link source is the live (rebuild) renderer only.** The legacy, pro and LFO movement engines
    publish no wave. A linked effect waits dark until it sees one, and runs on alone without one.
  - **A dark frame cannot hide a whole move.** MIB starts the glide on a dark frame. A head that is lit
    again before it arrives is seen finishing the move. A true move in black needs a dark gap as long as
    the travel (about 0.5-1 s for a big move).
  - Holding is for moving heads: position, the beams' base colour, and the palette narrative of the
    section it was in. Washes and pars recolour as before, since they are a lit bed through the music and
    would only ever wait. The live renderer does not drive gobo or beam channels, so there is nothing
    there to hold.
  - **Re-linking to a different movement, or the flash fit changing its lap length, lands on a lap
    boundary, and the phases change there.** That one join is not vetted the way a D6 reset is; the
    output stage's flash limiter still softens any rise that is too fast.
  - With `link_laps` above 1, the lead head lights at its top. The other heads light in order in between,
    not at their own tops.
  - The movement's own glide at a look change (MIB or not) is not "the wave", so the link holds for those
    beats.
- **Tests:**
  - `tests/unit/test_move_in_black.py`:
    - a dark head's position bytes change on the change frame, with its dimmer byte 0, before it lights;
    - a lit head holds for the 2-beat wait (lit throughout), then glides within the head's rate;
    - switched off, it glides at once;
    - the dimmer bytes are identical with MIB on and off;
    - off is DMX 0 through a change;
    - the wait in beats, its stopped-clock backstop, and master 0;
    - settings validation;
    - the stage on a 200-head frame: median under 5 ms, every frame under 50 ms.
  - `tests/unit/test_movement_link.py`:
    - each head's top is its greatest lean;
    - the order comes from the wave, with ties in selection order and not ids;
    - the linked chase lights the head leaning furthest out;
    - the linked wave peaks on each top and reaches exactly 0 each cycle;
    - the phase is continuous at 128, 140, 128;
    - when the movement stops, there is no jump and the order is kept;
    - only a chase or wave can be linked;
    - the D5 choice, the 3-phase rule and its grace;
    - through the engine and stage, off is DMX 0 while linked.
  - `tests/integration/test_api_move_link.py` and `frontend/src/__tests__/MoveLinkStatus.test.tsx`.

## What changed (D11: smart automatic hits)

The show now places its own hits. There are still **no hit, flash or bump buttons**: `dimmer_hits.py`
listens to the analysis the engine already has (energy, bass, high band, spectral flux, programme level,
the beat clock, the section and the section manager's drop projection) and decides when a hit lands, what
kind it is and on which fixtures. Code: `dimmer_hits.py`, the `hits` layer in `dimmer_mix.py`, and the
D11 block in `_apply_group_dimmers`.

- **What fires:**

  | Hit | When | On what | Decay |
  |---|---|---|---|
  | `drop` | The drop's downbeat (the 1), confirmed by the audio | The whole rig, but dedicated strobes | 2 beats |
  | `impact` | The low end and the level jump together (outside builds) | The accent fixtures together | 1 beat |
  | `accent` | A snare or clap: the high band jumps and the low end does not | The next slot of the accent fixtures | 1/2 beat |
  | `pop` | With each impact | The audience-facing fixtures | 1/4 beat |

  - Every length is in beats at the current tempo. Nothing runs at a rate in Hz.
  - **Accent fixtures** are the operator's selection when one is set (`accent_fixture_ids`), otherwise the
    room's washes and pars (the roles D5 leaves to the look), otherwise the rig. They are cut into at most 4
    slots, and each accent takes the next slot **in selection order**: a selection of 7, 2, 9, 4 is hit 7,
    2, 9, 4, never by id.
  - **Pop fixtures** are fixtures whose type or name says blinder or audience, otherwise the static washes
    and pars that face the room.
  - The rig's order is its stored "all" group order. Operator groups on LTP are left out, because the
    operator layer is above the hits.
- **Debounce.** Every onset is a z-score against the band's own running mean and spread (1.5 s), so the
  gates read the same at any fader level, and quiet material (energy under 0.08) is never hit.
  - Each detector has **hysteresis**: it fires on crossing its threshold and re-arms only below half of it.
  - **Minimum spacing**: accents at least 1 beat apart, impacts at least 1 bar (4 beats).
  - **A cap per bar**: 2 accents at the default sensitivity.
  - Nothing fires while a drop is draining or black, for 2 beats after a drop hit, or in a breakdown, intro or outro.
  - Impacts are not hit inside a build or while a drop is projected. That moment belongs to the drop path,
    and a build that impacts and then breaks down must not be bumped (the musical contract tests this).
  - A dense run of transients is therefore a bounded number of hits per bar, never one per transient. The
    status counts what was `debounced`.
- **Anticipating the drop.** Two sources project the drop's downbeat onto the beat clock:
  - the section manager's `DropPredictor`, when it is pending with enough confidence. Its `seconds_to_drop`
    is projected on the clock and snapped to the nearest bar line;
  - the hits' own **build watch**. A build is the detector's buildup section, or two bars of rising level
    over a snare roll without it. It is anchored to its first bar (counting back up to two bars the
    detector was late), and the drop is projected 8 bars on, then 16 if 8 passes. Its confidence grows with
    the rise of the level (or of the high band: a riser) from the build's first bar to its last, and with
    the density of high-band onsets (a snare roll).

  The target is read again on every frame from the live bar line, so a bar line voted a beat elsewhere
  moves the hit with it.
- **Blackout, then hit.**
  1. **Drain.** From the beat boundary at least one flash window (1.1 s at the default limit, plus 50 ms)
     before the downbeat, at most a bar, the rig may not rise. Each fixture is held at or under its level
     of the frame before, scaled down to 0.0 by the start of the last beat. That is 3 beats at 128 BPM, 2 at
     96 and 4 at 174.
  2. **Blackout.** The last beat is exactly 0.0 on every fixture: DMX 0 on every dimmer byte, and on every
     colour byte of a par with no dimmer.
  3. **Hit.** The hit is **confirmed by the audio**, by the engine's own drop confirmation restated: louder
     than the build's peak by 1.15x, the low end back by a real step, and the programme loud in its own
     terms. The detector naming the drop within half a beat of the target also confirms it.
     - A confirmation up to a quarter beat early fires on the frame that crosses the downbeat, so it lands
       within one frame (17 ms) of the beat. A later one fires on its own frame.
     - The analysis blocks come about 21 times a second. When the drop's first block is a touch ahead of the
       clock's beat, the hit is under 50 ms after the beat (tested through the engine and the real stage).
     - When the drop's audio starts exactly on the beat, the hit waits for that block: at most one block and
       a frame late, about 67 ms in the tests (also tested).
     - On the musical harness's drop track, played through the real analyser and beat clock with nothing
       forced, the drop was anticipated by the predictor and hit 35 ms after the 1. That was 0.7 s before the
       detector named the drop.
     - The status gives each drop's `late_ms` (`last_drop`).
     - The hit is confirmed rather than purely quantized because of the anticipation contract: an
       unconfirmed projection may only ever take light away. A purely quantized hit would put a full-rig
       flash into every build that does not drop.
  4. **Not confirmed** within a quarter beat: no hit. The blackout glides back at 0.15 of full per 100 ms
     (under the flash line), so **a drop that never comes only ever took light away**. That is the
     anticipation contract D5 and the look already keep, and `test_drop_anticipation` now holds the hits to
     it too.
  - A drop the detector names **without warning** is hit on the next downbeat (or at once, within a tenth
    of a beat of one), with no blackout: the drop is already playing.
  - **A projection that points past the real drop.** The detector lags the music, so a drop it names more
    than half a beat *before* the projected downbeat came early: the projection was wrong. The drain or
    blackout is let go on that frame (it glides back), and the drop is hit reactively on the next downbeat.
    The musical contract's second drop, whose projection is known to point two bars late, is the test of
    this.
  - One drop hit per 16 beats at most.
- **The flash limit.** `FlashLedger` watches the **final** level of every fixture on every frame (after
  the look, D5, the operator's effects and the hits are mixed and capped), and counts flashes as the G2
  stage does: a rise of 0.18 of full above the lowest level of the last 100 ms, counted once per 75 ms
  attack, per fixture and on the rig's mean. The limit is the effects' own (`flash_policy`, at most
  `live_dimmer.MAX_CYCLES_PER_S`). Like the stage, it starts from dark, so the rig coming up at start-up
  is counted as the flash the stage counts it as. No hit lands in the first flash window after start.
  - A hit is granted only if every fixture it would flash has a flash left in the window, and the rig too
    when the hit would flash the rig. A fixture already lit near the hit's level needs no budget.
  - **Accents and impacts leave one flash for the layer underneath**, so a D5 bump that follows is not
    smeared by the stage. Where D5 spends the whole budget on a fixture, an accent there is skipped
    (`skipped_for_flash_limit`), never fired late or slowed.
  - **The drop makes its budget.** Nothing rises in the window before it (the drain), so its flash always fits.
  - With **no flash budget** at all (a cap of 0) there is no drain, no blackout and no hit.
  - The stage is unchanged, and still the last word.
- **Strobe (D8).** Nothing here strobes. A hit is one rise followed by a decay, fitted inside the flash
  limit; there is no repeated flash on a dimmer and no shutter use. Strobes stay off by default.
- **Layering (D7).** The mixer gains a `hits` layer between `auto` and `operator`:
  base, auto, **hits**, operator, safety.
  - A hit's level is **HTP** over what is below. It only adds light, and its decay hands back to D5 or
    the look with no step.
  - The drain and the blackout are **ceilings** that always replace what is below, so the blackout is 0.0
    whatever is underneath.
  - The layer's mode is fixed (an LTP hit would end its decay in a step up, which is a flash). Its level is
    settable like the other layers (`POST /group-dimmer/mix` with `{"layers": {"hits": {"level": 0.6}}}`)
    and scales the hits, not the blackout.
  - The operator's groups on LTP are above the hits and keep their fixtures, through the blackout too.
- **When it runs:** D5's playback gate without D5's switch. Auto mode, audio arriving and not 2 s silent,
  the clock locked, and neither the ambient hold nor the idle look up. Only on the live (rebuild) renderer.
  Audio blocks are queued in `update_audio` and read on the next render frame.
- **Lifecycle:**
  - Stop All FX switches the hits off, and a drain in progress glides back.
  - A new song forgets the build being watched.
  - A new rig forgets everything.
  - A failure on a frame releases any blackout.
- **Sensitivity** (0-1, default 0.5):
  - onset threshold `3.5 - 2 x s` (2.5 at the default);
  - drop confidence needed `0.75 - 0.4 x s` (0.55);
  - accents per bar `1 + round(2 x s)` (2).
- **API:**
  - `GET /api/effects/group-dimmer/hits` returns:
    - `enabled`, `sensitivity`, `engaged`;
    - `last_hit` (type, time, `ago_s`, beat, bar and beat, fixtures, source, `late_ms` for a drop);
    - `next_drop` (source, phase `watching`, `drain` or `black`, confidence, beat, bar and beat, `in_beats`,
      `in_s`);
    - `build` (watching, anchor bar, confidence, rise, riser, roll);
    - `last_drop` (the same fields, for the last drop hit);
    - `counts`, `debounced`, `skipped_for_flash_limit`, `cancelled_drops`, `history`;
    - the accent order and slots, the pop fixtures, and the thresholds in force.

    `GET /group-dimmer` carries the same data as `hits`.
  - `POST /api/effects/group-dimmer/hits` takes `{"enabled": true, "sensitivity": 0.6,
    "accent_fixture_ids": ["f7", "f2", "f9", "f4"]}`, any of them. An empty list goes back to the default
    accent fixtures. A sensitivity outside 0-1, a fixture not in the live rig, an unknown field or an empty
    body is refused with 422, and nothing changes. Settings only: nothing here fires a hit.
  - Stop All FX's answer adds `smart_hits_were_on` and `smart_hits_enabled`.
- **UI** (read only): the Group Dimmer Effect card shows:
  - "Smart hits: on · sensitivity 50%";
  - "Last hit: Drop hit (whole rig) · 2 s ago · on bar 17 beat 1 · 18 fixtures · 12 ms after the beat";
  - "Next drop: in 2.5 beats (1.2 s) on bar 25 beat 1 · predicted 82% · draining";
  - chips for the counts, and for what the flash limit skipped or the debounce held back.

  It has no buttons, switches or sliders.
- **Defaults:** on, sensitivity 0.5. No DB migration; the settings live in the engine, like D7's levels.
- **Hard rules kept:**
  - Off is exactly 0.0 and DMX 0, through the blackout, on dimmer and colour channels.
  - Accents walk the selection order, never ids.
  - Every length is in beats.
  - Every byte goes through the G2 stage, and no hit makes the stage slow a rise.
  - D8 is untouched.
- **Known limits:**
  - **A drop hit is as early as the audio allows.** The hit waits for a confirming analysis block. When the
    drop's first block arrives on or after the beat, the hit lands up to one block and a frame (about
    65 ms) after it, which is over 50 ms. A projection that is late is let go when the detector names the
    real drop, and that drop is hit on the next downbeat, up to a bar late. A projection that is early
    drains the rig ahead of a drop that is not there yet; the blackout then glides back unconfirmed, and
    the real drop is hit reactively.
  - **A drained, unconfirmed bar is dark.** A build that projects a drop that does not come loses its last
    beats of light. That is the speculation the anticipation contract allows (only ever less light), but
    it is visible.
  - **The ledger works on engine levels**, before the grand master and the D9 curve. A master below 1 only
    shrinks rises. A steep curve can make a rise the ledger missed into a flash; the stage then softens it.
  - **Accents compete with D5 for the flash budget.** On a rig with no moving heads, D5 runs on every
    fixture and spends the budget, so accents there are skipped for the flash limit (the card counts them).
    The default accent fixtures (washes and pars) are the ones D5 leaves alone on a rig with moving heads.
  - **A metronome is accented.** A click is a broadband transient, and the snare detector hears it as one.
    Each accent stays inside the per-bar cap.
  - **Pops need an audience-facing fixture.** A rig with no blinder, audience light or static wash has no
    pop.
  - **Onset detection is band-energy based.** A clap and a snare are not told apart, and a hi-hat
    accent loud in the high band can read as one.
- **Older tests that changed:**
  - The D7 layer list now has five layers (`test_dimmer_layer_mix.py`, `test_api_group_dimmer_mix.py`).
  - `test_drop_anticipation.py` measures the look's own dip and lift frame by frame, which a
    blackout-then-hit deliberately steps. It runs with the hits off (`build_engine(smart_hits=False)`), as
    D5's `test_live_library` did, except its two "a drop that never comes only ever takes light away" tests,
    which run with the hits on.
- **Tests:**
  - `tests/unit/test_dimmer_smart_hits.py`:
    - through the engine and the real `OutputStage`, a synthetic build then drop fires one whole-rig hit:
      - under 50 ms after the downbeat with the drop's audio a touch ahead of the clock;
      - within one block and a frame with it exactly on the beat.

      Every fixture is 0.0 and every light byte is DMX 0 from the beat before it until the hit, and the stage
      slows nothing in the flash window around it;
    - a steady build and its drop need no limited frame at all;
    - a projection two bars late, named mid-drain, lets the drain go and hits reactively;
    - a dense stream of transients is held to the cap per bar and the spacing;
    - backbeat snares bump one slot at a time, in selection order 7, 2, 9, 4, and only that slot rises. The
      same is checked on the wire through the engine;
    - switched off, there is no hit of any kind;
    - an unconfirmed drop only takes light away and glides back;
    - with no flash budget there is no drain, blackout or hit;
    - a drop named without warning is hit on the next downbeat with no blackout;
    - the drain never raises a fixture under a chase;
    - a night with hits has no limited frame near any hit, and no more limited frames than the same night
      without them;
    - the latency is one frame from the onset block;
    - a 200-fixture frame costs well under 50 ms;
    - operator groups on LTP and strobes are left out;
    - Stop All FX;
    - settings validation.
  - `tests/integration/test_api_smart_hits.py`: the settings round trip, validation, the fixed mode of the
    layer, and Stop All FX.
  - `frontend/src/__tests__/SmartHitsStatus.test.tsx`: the wording, and that the view is read only.

## What changed (D12: busking parity)

D12 started with an audit of the automatic show against how a club operator busks a night
(`docs/BUSKING_PARITY.md`: each practice marked Have, Partial or Missing, with the code, and ranked by show
impact). The top four were built, as automation: there are still **no hit, flash, bump or busking
buttons**. Code: `effects/busking.py` (the decisions), wired into `_update_fixtures_rebuild`,
`_apply_group_dimmers` and `_smart_hits_input`. Small hooks: `dimmer_auto.choice_for` (`fast_ok`, `wide_ok`),
`dimmer_hits.HitInput.blackout_allowed`, and `live_library.LibraryChooser.recall`.

- **The anti-nervous change governor** (`ChangeGovernor`):
  - Before D12, every phrase line took a new library look **and** a new colour at once, and the colour
    then drifted with the mood on every frame.
  - Now each change point changes **one** primary thing:
    - **position**: a new library look, which is where the heads aim, how they move and the look's dimmer
      shape;
    - **colour**;
    - **movement density**: the same look at half, normal or double time. It is a beat division, fitted
      to the tempo as before (`live_looks.speed_fit`).
  - The kinds take turns, except that when the energy tier has moved since the last change, the change is
    density, in the energy's direction.
  - A change point is a phrase line of the locked clock (the renderer's 8-bar phrase, counted from the
    section's start). Without a lock it is every `major_change_min_bars` (2) bars.
  - **After any change nothing changes for 2 bars** (`config.major_change_min_bars`).
  - **A section change is the one bigger change.** The section's whole look (look, colour, density) lands
    on the bar the detector committed it on, which is phrase 0 of the new section. On a locked clock it
    waits out the hold too, so a phrase change and a section change are never inside 2 bars of each
    other. Exempt:
    - a **drop**, which lands at once;
    - no locked clock (no bar grid), which lands at once;
    - a section committed **in the same bar** as a phrase change, which takes that change point over. The
      detector commits up to an analysis block late, and that is still one change point, not two.
  - **The colour holds.** It snaps to the palette and mood blend as before, then settles on the mood as it
    was **at that change** and stays there. A mood that moves between change points no longer moves the
    colour.
  - A change is applied on the frame it is decided, so it adds no latency. Move in black (D10) still
    holds a lit head's old look and colour; a density change is held the same way.
- **Energy hysteresis** (`EnergyTier`):
  - The mean energy of each whole bar becomes a tier (calm, mid, high) with **D5's own thresholds**
    (`dimmer_auto.tier_for`): on at 0.45 and 0.70, off at 0.35 and 0.58.
  - So the look layer and the dimmer layer change tier on the same bar, and energy hovering on a line
    flips nothing.
- **Look-identity recall** (`ChangeGovernor.identities`):
  - The first time a section is heard in a song, its opening look is remembered: the library look, the
    held colour and the density.
  - When the section returns, that identity is put back (`LibraryChooser.recall`, which goes around the
    selector's "not one of the last four" rule). So **the second chorus opens exactly as the first did**,
    and D5 already recalls its dimmer side.
  - Phrase changes inside a section vary one thing and never overwrite the identity.
  - Forgotten on a new song or a new rig.
- **Restraint** (`RestraintBudget`): the big tools wait in reserve.

  | Tool | What it holds back | Opens at |
  |---|---|---|
  | `blinders` | D11's pops on the audience-facing fixtures | 0.45 |
  | `fast_chase` | D5's 1/4-beat build chase (stays 1/2), the renderer's 3-a-beat build chase (stays 2.4), double-time movement | 0.60 |
  | `strobe` | the snare strobe (when strobes are switched on at all) | 0.70 |
  | `full_rig` | D5's half-rig bouncing chorus chase (stays a third of the rig), and the white lift on loud peaks | 0.85 |

  - The budget is `0.7 x tier/2 + 0.3 x min(1, seconds of music in this song / 180)`.
    - **Calm:** nothing ever opens.
    - **Mid:** nothing at first; blinders after a minute and the fast chase after about two and a half
      minutes. Never the strobe.
    - **High:** blinders, the fast chase and the strobe at once, the full rig after 90 s. The accent
      governor's own per-song strobe budget still applies on top, as before.
  - A **build** opens it at least halfway (blinders).
  - **The drop opens everything:** the drop is where the reserve is spent. D11's drop hit, the drop
    strobe and the drop bed are untouched.
  - It is forgotten on a new song, so each song builds.
  - Gates only choose tools; no level is scaled. The anticipation contract (an unconfirmed drop only takes
    light away) and the lift into the drop are unchanged.
  - The status counts snare strobes the budget withheld.
- **Venue style, club or stage/camera** (`VenueStyle`):
  - It is remembered in `venue_style.json` next to the database, like D8's switch. A missing or unreadable
    file means club.
  - It is separate from the older five-value `venue_mode` (`POST /safety/profile`), which still does what
    it did.
  - **Club (the default):** nothing changes. Off is exactly 0.0 and DMX 0, full black is allowed, and so
    are the D11 drain and blackout before a drop. Strobes still need D8's switch.
  - **Stage (or camera):**
    - Every dimmer fades: a full move takes at least `STAGE_FADE_S` (0.6 s), up or down. The fade is
      applied on the final frame, after the mix and before the flash ledger, move in black and the G2
      stage, so they all see what is sent.
    - The engine's one strobe predicate is closed ("the venue style is stage"), so nothing strobes,
      neither shutter nor dimmer. Switching to stage stops anything strobing at once.
    - The show makes no blackout of its own. D11 plans no drain and no black, and an anticipated drop is
      still hit on its confirmed downbeat (faded). Switching mid-drain glides back.
    - The accent governor stands down (it reads the mirror `config.venue_style`), so it makes no accent
      and no build ramp or pre-accent dip on the audience cap. Measured without this: the dip took the cap,
      and the key light with it, to 0.04.
    - The **key light** never falls below `STAGE_KEY_FLOOR` (0.3): fixtures assigned to a performer zone
      (`key_lighting`), otherwise the room-facing bed (static washes and pars), otherwise the moving
      washes.
  - The operator's blackout latch and the grand master are downstream and still win in both modes.
- **API:**
  - `GET /api/effects/group-dimmer/busking` is read only. It returns `governor` (state, last change, bars
    since it, hold, density, deferred, recalls, the remembered look per section, history, energy tier),
    `venue` and `restraint` (level, open, reserved, opens_at, music_s, withheld).
  - `GET /group-dimmer` carries it as `busking`.
  - `GET /api/effects/venue-style` returns the style.
  - `POST /api/effects/venue-style` takes `{"style": "club" | "stage" | "camera"}`. Anything else, or an
    unknown field, is a 422 and nothing changes. A setting only: nothing fires.
- **UI** (read only): three lines under the smart hits on the Group Dimmer Effect card, plus a chip per
  remembered section look. It has no buttons, switches or sliders:
  - "Look changes: holding (1 of 2 bars) · last: colour on bar 17, 3 s ago · energy mid"
  - "Venue: club · full black allowed"
  - "Reserve: 35% · held: blinders, fastest chases, strobe, full rig"
- **Hard rules kept:**
  - Off is exactly 0 in club mode.
  - Selection order, not ids: nothing here orders fixtures.
  - Every speed is a beat division.
  - Everything goes through the same G2 stage with the flash limit unchanged.
  - D8's switch, cap and clamp are unchanged; stage mode only adds one reason to the predicate.
  - The per-frame cost is well under a millisecond for the decisions, and a 200-fixture frame stays well
    under 50 ms in both styles (tested).
- **Known limits:**
  - **Colour is still a derived pair**, not a scheme from a library (`BUSKING_PARITY.md` b). D12b adds a
    scheme library, off by default.
  - **There is no gobo/texture role.** D12b adds one, off by default.
  - The key-light floor needs a bed, a wash or a key zone; a rig of moving heads alone has none.
  - Stage mode runs on the live (rebuild) renderer only.
  - The restraint time share counts per song, not per night.
  - ~~The tier follows the input gain.~~ Fixed by task #61: the tier now reads the energy against the
    track itself, not the input level (see "Energy normalisation").
  - A section committed a bar after a phrase change waits up to 2 bars for its look.
- **Behaviour change without a clock lock.**
  - Before D12, the renderer changed looks every 2 bars on a counter and ignored section changes until the
    next one, so a drop could keep a verse look for up to 2 bars.
  - Now the section's look lands with the section.
  - A drop look's musical strobe mode (`live_strobe`) therefore applies from the drop's first frame.
- **Older tests that changed:**
  - `test_live_library.py`'s "does not repeat them" now holds the D12 contract: a returning section shows
    the look it opened with, and every look is still one tagged for its section.
  - `test_strobe_safety.py`'s dimmer-fallback test runs with `look_strobe_modes=False`. It measures the
    renderer's own drop rate on a par, and its random drop look may now name a one-a-beat strobe mode from
    the first frame.
- **Tests:**
  - `tests/unit/test_busking_parity.py`:
    - the governor: one primary change per change point and none inside 2 bars, the hold deferral, the
      drop exemption, the same-bar takeover, the unlocked grid;
    - hysteresis thresholds, and density answering a change of tier;
    - recall, and forgetting on a new song;
    - the budget closed at low energy and opening with energy, time, the build and the drop;
    - the venue style's persistence and validation, and the stage fade and floor arithmetic;
    - through the engine:
      - one dimension changes at a time and the colour holds while the mood moves;
      - a returning chorus and verse open identically;
      - at low energy the fast build chase and the snare strobe stay in reserve (and do fire with the
        budget forced open), and blinders wait until the drop;
      - club allows full black before a drop;
      - stage has no drain or black, no strobe, faded steps and the key floor on the wire;
      - cost on 200 fixtures, and the status.
  - `tests/integration/test_api_busking_parity.py`: the status, the round trip and validation.
  - `frontend/src/__tests__/BuskingStatus.test.tsx`: the wording, and that the view is read only.

## What changed (D12c: gobo slot tables per fixture profile)

D12b's gobo/beam palettes used one typical wheel's values for every head, so a real head could show
the wrong gobo, and on many wheels the sharp palette's high values (0.82, 0.92) shake or scroll it.
D12c gives each fixture profile its own gobo wheel slot table, and the palettes pick from it by meaning.
Still no manual controls: the card only reads. Code: `fixture_library/gobo_wheel.py` (the table),
`gdtf_parser._gobo_wheel`, `rig_loader._gobo_table`, and `palettes.wheel_for` / `GOBO_MEANINGS`.

- **The table** (`GoboWheelTable`), stored on the profile as `fixtures.gobo_wheel` (JSON, migration 014):
  - `open`: the range that leaves the beam open;
  - `slots`: each static gobo, with its index on the wheel, its DMX range, a meaning tag (`dots`, `star`,
    `spiral`, `breakup`, `lines`, `grid`, `cone`, `sharp`, or `texture` for an unnamed look) and its name;
  - `shake`: ranges that shake a gobo;
  - `scroll`: ranges that rotate, scroll, spin or randomise the wheel;
  - `prism`: the prism's `in` and `out`, where the fixture has one;
  - `source`: where it came from (`gdtf`, `profile ranges`, or a manual).

  A stored slot whose centre lies in open, a shake or a scroll range is dropped as it is read. A table can
  therefore never hand out an unsafe byte, even when it was written by hand.
- **Where a table comes from**, in this order:
  - **GDTF import** fills the column from the file's `<Wheels>` (slot names) and from each channel function's
    attribute: `Gobo1` is the static slots, `Gobo1SelectShake` / `WheelShake` are shakes, and every other
    gobo function (`SelectSpin`, `WheelSpin`, `WheelRandom`, `WheelIndex`, ...) is a scroll. The attribute
    decides, not the set names: a shake function's sets carry the same names ("Dots") as the static ones.
    This runs on every GDTF path (fixture import, rig import, MVR).
  - A bundled definition may carry a `gobo_wheel` too. It is seeded with the fixture, and backfilled onto a
    library that was seeded before the definition had one. A table someone entered or imported is never
    overwritten.
  - **A GDTF profile is never read from its named ranges.** Those flatten every function's sets, so a shake
    set named "Dots" would read as a static gobo (tested). A GDTF imported before D12c gets its table by
    importing the same file again: that fills an empty `gobo_wheel` and leaves everything else alone.
  - **Otherwise the rig loader reads one from the mode's first gobo channel's named `value_ranges`** (and
    the first prism channel that is not a rotation): "Open", "Gobo 3", "Dots", "Gobo 1 shake", "Wheel
    rotation". An OFL import, or a chart typed into the fixture editor, therefore works without the column.
    A name that says nothing ("No function", "Reset", an unknown word) is never taken for a slot. Neither is
    a range spanning several slots ("Gobo 1 - Gobo 7") or a phrase like "Normal gobo change". The first gobo
    channel is the one the palettes write, so only its ranges count. If it is a shake, rotation or mode
    channel, the fixture has no table.
    - **Checked against the whole local OFL snapshot:** for every gobo channel that yields a table, every
      palette pick sits on a `WheelSlot` capability with one whole slot number (not open, not a shake,
      rotation, half slot or span). The sweep found and fixed three misreads: span labels, a substring
      ("during" read as "ring") and a mode channel's phrases.
  - **Otherwise there is no table**, and the generic values stay.
  - **Measured on a real chart:** the snapshot's Chauvet Intimidator Spot 260 reads as open 0-7, seven
    gobos 8-63, shakes 64-119 and wheel rotation 128-255. The sharp palette's generic bytes, 209 and 234,
    would have spun its wheel. With the table every pick is a slot centre between 8 and 63.
- **The bundled profiles have no table yet.** None of the 18 bundled gobo heads (Intimidator Spot 375Z,
  Rogue R2 Spot, Robin Pointe/MegaPointe/Spikie/BMFL/T1, MAC Quantum, ERA 600, Platinum FWD, Smarty Hybrid,
  Focus Spot 5Z, Vizi Beam 12RX, Ayrton Ghibli/Mistral/Perseo, Maverick MK2, Thrill Mini) has a sourced
  gobo chart: `VALUE_RANGES_PROVENANCE.md` already counts 0 of 36 gobo channels sourced, and the local OFL
  snapshot matches none of them (the T1 was refused for a phantom second wheel). A slot typed from memory is
  the defect the provenance rules forbid, so they keep the generic values. To give one a table, check its
  manual's DMX chart against the bundled mode's channel layout, then either add `"gobo_wheel": {...}` (with
  `"source": "<manual and revision>"`) to the definition, or add the gobo channel's `value_ranges`.
- **Picking a slot** (`palettes.wheel_for(palette, place, prism_ok, table)`):
  - Each palette gobo asks for meanings, most wanted first (`GOBO_MEANINGS`). For example, "dots" asks for
    dots then texture, "sharp_cone" for cone then sharp, and "tight_spot" for sharp then cone. It gets the
    **centre byte of the first static slot**, in wheel order, with the first meaning the wheel has.
  - A wheel with none of the meanings still gets one of its own static slots, never a generic byte. The
    palette's B gobo avoids the A gobo's slot, so neighbouring heads still differ.
  - **Open is always the profile home** (`OPEN_WHEEL`), never the table's open centre. The gate's "at home"
    and the release when the palette is switched off are unchanged.
  - The prism goes in at the centre of the table's "in" range. It is left out when the table names none:
    with a table, the generic 0.5 is never used.
  - The level handed to the renderer is `(byte + 0.5) / 255`, because the renderer truncates. Tested for all
    256 bytes.
- **Repeated channels.** On a fixture with a table, a second channel typed `gobo` or `prism` (a second wheel,
  a prism rotation) is held at its home. It no longer mirrors wheel 1's byte, which there could shake a
  static wheel or spin the prism. A fixture without a table mirrors exactly as before.
- **Hard rules kept:**
  - The wheel still changes only at intensity 0 or on a phrase start (`GoboGate` is unchanged).
  - Selection order, not ids: the A/B split still walks the "all" group's stored order.
  - Full black and every intensity rule are untouched: a gobo is not light.
  - **With the gobo palette off the output is byte-identical.** A test plays the same show with and without
    tables and compares every frame.
- **Status and UI** (read only): `GET /api/effects/palettes` `gobo` gains `tabled` (texture heads with a
  table) and `slots` (the names of their own slots on show, in selection order). The card's palette line
  shows them: "Palettes: … · gobo soft texture (Dots, Leaves breakup) on 6 heads, 2 waiting for black · …".
  On a rig with no tables the line reads as in D12b.
- **Known limits:**
  - Only the first gobo wheel is driven. A second wheel stays at its home, as in D12b.
  - The meaning tag comes from the slot's name. A gobo named only "Gobo 4" is a `texture`, so it is reached
    only as a fallback.
  - The table belongs to the profile, not to the mode. A fixture whose modes lay the gobo channel out
    differently needs the table written for the mode the rig patches.
  - A fixture without a table keeps D12b's generic values and its mirrored repeats.
  - The GDTF reader has been run only on synthesised files: the repository ships no real `.gdtf`. It
    takes `WheelSlotIndex` to count from 1 (Open is usually slot 1), which should be checked against a
    real file and the DIN SPEC 15800 text.
- **Tests:** `tests/unit/test_gobo_slot_tables.py`:
  - a GDTF profile is never read from its flattened set names;
  - the whole-snapshot OFL sweep above;
  - a chart reads as open, slots, shakes, scrolls and a prism, and round-trips through the stored form;
  - names that say nothing are never slots, and stored unsafe slots are dropped;
  - every byte survives the level round trip;
  - a tabled fixture gets the named slot's centre for each palette, and no palette value ever falls in a
    shake or scroll range (also for a wheel of unnamed slots);
  - a fixture without a table keeps the generic values;
  - a tabled fixture's second wheel and prism rotation stay at home;
  - **on the wire** (`club_night`), tabled heads show only their own slot centres, untabled heads only the
    generic bytes, and the status names the slots;
  - with the gobo palette off, tables change no byte;
  - GDTF import fills the table, keeping the shake function's slot-named sets as shakes; a GDTF without
    wheel data has none;
  - the loader prefers the stored table, then the named ranges of wheel 1 (not wheel 2, not the prism
    rotation), then none; the importer carries the column.

## What changed (D12b: palette libraries)

The next three gaps in `docs/BUSKING_PARITY.md`, built as automation. There are still **no hit, flash,
bump or busking buttons**, and the card only reads. Code: `effects/palettes.py` (the libraries, the
setting and the gobo gate), wired into `_update_fixtures_rebuild` and `_apply_gobo_palettes`. Small hooks:
- `busking.ChangeGovernor.kinds` and the optional palette fields on `LookIdentity`;
- `live_looks.PALETTE_POSITIONS`, `PALETTE_LOOKS` and `look_of`;
- `live_rig.install_patched_rig(focus_targets=...)`.

- **The setting** (`PaletteSettings`):
  - It is remembered in `palettes.json` next to the database, like the venue style.
  - Each library has its own switch, and every default is the show as it was:
    - `colour`: `designed` (the default) or `library`;
    - `gobo`: `off` (the default) or `auto`;
    - `position`: `looks` (the default) or `focus`.
  - A missing or unreadable file, or a bad value in it, means that setting's default.
  - **With the library defaults the output was byte-identical** to D12. Six scripted songs were compared
    frame by frame on the wire: four rigs, stage style and an unlocked clock. A test checks that every
    gobo and prism byte stays at its profile home.
    - Since #71 the colour cap (below) is on by default and moves hues. With `cap` off, the D12 comparison
      holds as before.
  - A change of setting fires nothing. It lands at the next change point the governor gives.
- **Colour schemes** (`COLOUR_SCHEMES`, colour = library):
  - Nine designed schemes, all pairs or triads, never a single colour. Examples: deep blue / violet,
    ocean, teal / amber, purple / gold, neon, fire, ice blue / white.
  - Each is tagged with the sections and energy tiers it suits.
  - A section heard for the first time takes the first scheme made for it and its tier that no other
    section of the song is using. The choice is deterministic, so a show repeats.
  - **The beams take the first colour, the washes and pars the second, and a triad's third goes to the LED
    bars.** This replaces the derived pair (the base colour plus a hue-turned bed).
  - **A colour change point turns the scheme.** A pair swaps which colour is on the beams and which on the
    bed; a triad moves every colour on by one. It is still one primary change.
  - **A returning section recalls its scheme and the turn it opened on.**
  - The scheme is shown as designed:
    - the section narrative's desaturation and red/blue swaps are not laid over it;
    - the white accents are, as before;
    - the strobe's white still wins.
  - A head held in move in black keeps the bed and bars that went with the colour it holds.
- **Gobo and beam palettes** (`BEAM_PALETTES`, gobo = auto):
  - **The texture role:** every fixture with a gobo wheel (`gobo` or `gobo2`), in the order the rig's "all"
    group stores. Never id or address.
  - The role is an overlay. Those fixtures' dimmer role (beam, wash) is unchanged.
  - Seven palettes, each tagged by section and energy tier: open beams, soft texture, spiral texture,
    breakups, star beams, sharp beams and an aerial prism.
  - **Neighbouring heads alternate between the palette's two gobos**, in that order.
  - The prism goes in only on a fixture with a prism channel.
  - **The palette is a primary change of its own** (`beam`). It joins the governor's turns (position,
    colour, density, beam) only on a rig with gobo wheels, so a rig without them keeps the D12 rotation.
  - A section change lands the section's palette, and **a returning section recalls it**.
  - **The wheel changes only in the dark or on a phrase start** (`GoboGate`):
    - It runs last on the frame, after the mix, the stage style and move in black.
    - A fixture's wheel takes its new gobo and prism only on a frame where its final intensity is 0 (or
      the master is 0), or on the first frame of a phrase of the locked clock.
    - A phrase start needs the clock locked on the frame before as well. A lock that arrives, or comes
      back, mid-phrase picks its own origin, which is not a phrase line, so it never counts. Tested: before
      this rule, 12 lit wheels changed on the frame the clock locked.
    - Otherwise it waits, however long: there is no timeout, unlike D10's glide. A lit gobo never changes
      mid-phrase.
    - Every wheel starts at its home (open).
  - **Switched off**, the wheels go home under the same rule, and then the engine stops commanding them.
  - Gobo, rotation and prism are not light: the flash limit, D8 and the G2 stage see them as before.
- **Position palettes** (`POSITION_PALETTES`, position = focus): the focus points as palettes.
  - **Floor:** the dance floor's centre.
  - **DJ booth:** every beam on the DJ, at chest height.
  - **Audience:** the heads spread along the audience line at 1.7 m, by their place on the truss, so the
    spread is mirrored.
  - **Ceiling sweep:** beams thrown high and far, at 64° from vertical, sweeping.
  - **Where the points come from.** When a rig from the database is activated, re-patched or loaded at
    start-up, its room's focus targets (`focus_presets.targets`: the booth, the dance floor, the audience
    line) are handed to the engine. A rig swap drops them. The engine's fixtures and the room share one
    frame (`position_x/y/z`, as the focus table reads them). A test sends a head's beam through pan and
    tilt and finds it within 1 cm of the room's dance-floor point. Without a room, the same palettes are placed from the rig's own
    geometry.
  - **A position change point moves the heads to the next focus point under the running look.** The look's
    motion and phase carry on, and its dimmer shape and strobe mode stay, so it is one change. Lit heads
    swing in black (D10) as for any move.
  - A section change takes the section's look and lands the section's focus point, which a returning
    section recalls.
  - The palette looks (`pal_audience_sweep_ripple` and the like) live beside `LOOKS` and `POSITIONS`. Those
    are unchanged, so the look library and the symmetry tests see the same looks.
- **API:**
  - `GET /api/effects/palettes` returns `settings`, `defaults`, and three blocks:
    - `colour`: scheme, label, pair or triad, turn, colours;
    - `gobo`: palette, how many texture fixtures, how many wait for black, changes made dark and on a
      phrase start;
    - `position`: palette, the room targets in use.
  - `POST /api/effects/palettes` takes any of `{"colour", "gobo", "position"}`, and since #71 `"cap"`. A bad value or an unknown
    field is a 422, and nothing changes (not even the valid half). A setting only: nothing fires.
  - `GET /group-dimmer/busking` carries the same block as `palettes`.
- **UI** (read only): one line under "Reserve" on the Group Dimmer Effect card. It has no buttons,
  switches or selects:
  - "Palettes: colour designed (default) · gobo off · position from the looks"
  - "Palettes: colour purple / gold (pair) · gobo soft texture on 6 heads, 2 waiting for black · position
    audience (room)"

  A gobo palette change shows on the "Look changes" line as "gobo palette".
- **Hard rules kept:**
  - Off is exactly 0. Club full black stays 0, and stage keeps its fades and key-light floor: nothing here
    sets an intensity.
  - Selection order, not ids: the gobo A/B split walks the "all" group's stored order.
  - Everything goes through the same G2 stage, and D8 is untouched.
  - **Latency:** on 200 moving heads, each with a gobo wheel and a prism, with every palette on, a frame
    costs about 2 ms more than with them off (median 6.3 ms against 8.5 ms here). The test holds the added
    median under 10 ms and the 95th percentile under 50 ms.
- **Known limits:**
  - **A fixture without a gobo slot table still gets the generic values** ("dots" is byte 30, "prism in"
    0.5), and on such a head the top of the channel (the sharp palette's 0.82 and 0.92) may shake or
    scroll. D12c gives a profile its own table; see there for which profiles have one.
  - Gobo rotation, zoom, iris and frost are not driven: they stay at their homes.
  - **Switched on mid-song**, a library applies from the next change point, but sections already heard
    in that song keep their remembered look without a palette (an identity is kept from a section's first
    hearing). They take a palette, rather than recall one, until the next song.
  - **Room targets are handed over** when a rig is activated or re-patched and at start-up. Editing the
    room or its focus targets afterwards reaches the palettes at the next activation, re-patch or restart.
  - **Without a locked clock there are no phrase starts**, so a wheel changes only in the dark. On a rig
    whose gobo heads are never fully dark (measured on `club_night` with an unlocked clock), the wheels
    keep their gobo until the music stops or the clock locks.
  - In stage mode the key-light floor keeps the bed lit, but the texture fixtures are beams, so they still
    go dark in chases.
  - **The DJ booth** sits upstage. A truss that faces downstage (`live_looks` keeps every target in front
    of its truss, so no head pans round through the crowd) aims as close in front of itself as it may.
    The booth reads properly only on trusses downstage of it, which face upstage.
  - **"Ceiling sweep" is an aerial sweep, not a ceiling.** A hung head cannot point at the ceiling without
    passing the horizontal through the crowd's eyes, which the looks' lean limit (68°) forbids.
  - **The audience line is at head height.** As with every look, the lean limit keeps a long throw off the
    horizontal, so a far crowd is lit below the line.
  - The demo presets carry a room of their own kind, so a demo rig uses the geometry fallback.
  - The scheme library is fixed in code; there is no editor for it.
- **Tests:**
  - `tests/unit/test_palette_libraries.py`:
    - the setting's defaults, validation and persistence;
    - schemes are pairs and triads, and a colour change turns the scheme;
    - the rig shows the scheme by role;
    - one primary change per change point for each library and for all three together;
    - a returning section recalls its scheme, its gobo palette and its focus point;
    - the gobo gate on its own;
    - the texture role and A/B split follow selection order;
    - **on the wire, with and without a locked clock, a gobo byte changes only where that fixture's dimmer
      byte is 0 or on a phrase start.** A mutant that lets lit wheels change was caught;
    - a clock that locks mid-phrase is not a phrase start, judged on the wire;
    - a head held in black keeps the bed and bars that went with its scheme colour;
    - a rig without gobo wheels changes nothing, and switched off the wheels go home;
    - palette looks are reachable by name and leave the library alone;
    - the palettes aim at the room's targets, and the ceiling sweep stays inside the lean limit;
    - room targets come and go with the rig;
    - **the default settings leave the wire unchanged**, and switching the libraries on and off before
      the show leaves no trace;
    - the added cost on 200 heads.
  - `tests/integration/test_api_palettes.py`: the round trip, validation, and nothing changing on a bad
    request.
  - `frontend/src/__tests__/PaletteStatus.test.tsx`: the wording, and that the view is read only.

## Tempo stability (task #59: one steady tempo at 60-200 BPM)

Beat-division dimmer effects take their step from the engine's beat clock (`bpm = 60 / _clock_period`),
so a tempo that moves changes every step length and refits the flash limit (D3, D9b) mid-run.

- **Why a steady 174 BPM fell to about 124.** Three separate causes, all measured:
  - **The beat clock took a tempo from nothing.** Its comb scores every tempo by the onsets it has
    heard, times a tempo prior that peaks at 124 BPM. With no onsets (a flat level, a pad, a held
    chord) every bin scores the same, so the prior alone picked the tempo: 124.9, two seconds in,
    when the clock's evidence timer ran out. A flat feed is exactly what the D3-D9b engine tests give
    it, which is where "174 jumps to 124" was seen. With the analyser's confidence it took 161.
  - **The analyser fell back to its beat-interval tempo** whenever the drum-aware tracker's
    confidence dipped (a breakdown, a fill). That estimate reads drum and bass at 3/4 of its tempo,
    about 130, for as long as the dip lasted.
  - **The tracker followed changes slowly and could score blends.** Its 8 s window held the old
    tempo for 4.4-6 s after a change, and while it held both it could publish 2/3 of 174 (116) for a
    couple of seconds, or flip a bare click's level after a change.
  - Also, the clock's range stopped at 190 BPM, so 200 BPM wandered 98-103 and stepped to 190.
- **What changed:**
  - *Beat clock* (`effects_engine.py`): it takes a tempo (on acquiring or on a challenge) only from a
    real comb peak: the best score stands 10% over the median, and is a local peak standing 25% over
    its surroundings within 15% of its tempo (kicks measure 0.47-0.9; flat and swelling input under
    0.02). While the comb is weak (its onsets under 0.3 of their recent peak, as when the beats come
    back after a long breakdown), a drum-aware analyser still naming the tempo the clock holds
    (within 2%) stops the comb's challengers: those first kicks once pulled the clock to 130 and 116.
    A full comb is never held back, so a real change still re-locks within D6's 2 s. (Since #68 a
    trusted analyser's tempo anchors the clock, and only an unambiguous comb re-locks before the
    analyser follows; see docs/REAL_RECORD_BENCH.md.) The range now runs to 210 BPM.
  - *Analyser* (`audio_analyzer.py`): once the tracker has published a tempo, it stays the published
    tempo through low confidence; `tempo_confidence` still reads 0 then.
  - *Tracker* (`tempo_tracker.py`): the first tempo is published when two estimates agree on its
    pulse (about 4 s). A change to an unrelated tempo is heard on the last 4 s alone, for 1 s, and
    taken only if that window has no hole in it (no onset for over two beats: a dropped bar, a pad)
    and no longer hears the old tempo; the older history is then dropped, so no blend is ever scored.
    3:2 and 4:3 relatives move only on the long window's sustained preference; double and half only
    after 8 s of it at confidence 0.6, so an ambiguous level is kept, not flipped. An estimate on the
    edge of the tempo grid is no estimate. Nothing is buffered: an update costs about 1 ms, every
    0.5 s, and the tracker is not on the beat path.
  - Tap tempo, MIDI clock and Pro DJ Link are untouched; none of them share this code.
- **Measured** on numpy-made audio (bare clicks, kick/snare/hat, drum and bass, half-time):
  - steady 70-200 BPM: published by the first update after 4.5 s (drum patterns usually at 4.1 s),
    then within 1.5 BPM of one level, no jump;
  - 128 to 174 and back on drum patterns: followed in 3.4-3.9 s, nothing in between, no flip after
    (a bare click: 3.4-4.4 s, 128 to 174 read at its half, 87);
  - other unrelated changes on drum patterns (100 to 128, 160 to 128, 140 to 174, 174 to 100):
    2.4-3.9 s; 3:2 and 4:3 changes (90 to 120, 100 to 150): 3.4-7.5 s;
  - the engine's clock fed by the real analyser holds 128, 140 half-time, 160, 174 and 200 BPM, and
    rides an 8 s breakdown at 174;
  - D9b's S-curve chase, fade 0.5, 1/2 beat at 174 BPM: unslowed, no frame limited (33 before).
- **How to try it:**
  1. `cd backend` and `venv\Scripts\python.exe -m pytest tests/unit/test_tempo_stability.py -q`.
  2. Live: play a steady drum and bass record (about 174 BPM). The beat payload's `bpm` settles about
     4 s in and stays there, `tempo_confidence` above 0.35; a Group Dimmer chase at 1/2 beat keeps its
     step. Cut to a 128 BPM record: `bpm` follows within about 4 s, with no value in between.
  3. Play a breakdown (pads only) inside a steady record: `bpm` holds, `tempo_confidence` falls, and
     the chase keeps its step.
- **Known limits:**
  - A bare click (no drums) under noise starts publishing late, up to about 12 s at 70 BPM, though it
    never jumps. With a whole bar dropped as well it can be misread once: 150 BPM read as 60 (one of
    72 noisy steady runs in the sweep). Drum patterns under the same noise hold. After a change a
    bare click can land on the new tempo's half and correct it a second later (160 to 128 read 64,
    then 128).
  - Genuinely ambiguous half-time material keeps the level it first published. Under noise one
    half-time 70 BPM run started at 70 and moved once to 140 after 8 s of confident evidence.
  - A real change between 3:2 or 4:3 relatives (90 to 120) waits for the long window: 3.4-7.5 s.
  - The beat clock pulls in over its first few seconds of beats (within 1.5 BPM by 8 s). A flat feed,
    with no onsets at all, never locks it now, so it keeps the tempo it was given; tests that need a
    bar grid on a flat feed start the clock locked (`_run(..., locked=True)` in the live library tests).
- **Tests:**
  - `backend/tests/unit/test_tempo_stability.py`: the steady tempos, dubstep 140, drum and bass 174
    never near 124, noise and dropped beats, 128 to 174 and back within 4 s, the latency of an update,
    the clock end to end through the real analyser (128, 140, 160, 174, 200), a comb with no peak, and
    a breakdown.
  - `backend/tests/unit/test_dimmer_curve_fits.py`: the 1/2-beat fade-0.5 chase at 174 BPM on S-curve,
    square law and linear.
  - Three engine tests that leaned on the old flat-feed "lock" were corrected, each with a comment:
    `test_dimmer_phase_lock.py` runs its refused-reset case at 140 BPM (its 0.2 s step; at a true
    75 BPM no reset is risky), and `test_live_library.py` starts the recall test's clock locked and
    holds the 320 BPM control to 2.5 x 1.05 (2.77 measured with the clock really at 320; the old 3.4
    came from the clock snapping to 124 and back).

## Energy normalisation (task #61: tiers that do not depend on the input gain)

In a club the input level is whatever the booth sends. The show has to make the same choices at -18 dB
and at 0 dB: the same sections, the same energy tiers, the same D5 looks, the same D11 hits.

- **Where energy was computed.** The analyser publishes the block's RMS (`rms_energy`). `main.py` hands
  the engine `engine_energy(rms) = min(1, rms x 2)`, and that raw level (`audio_features.energy`) was
  the energy almost everything read. The analyser's loudness-normalised `normalized_energy`
  (`programme_level`, 0.5 = this material's running reference) was read only by the drop gates.
- **Absolute thresholds that read the raw level:**
  - D5: the tier lines (`tier_for`: up at 0.45 and 0.70, down at 0.35 and 0.58) and the level scale
    (`ENERGY_FULL` 0.7);
  - D12: the bar energy tier (the same lines), and through it the restraint budget, whose strobe
    reserve opens at 0.70;
  - "Is music playing": the restraint's clock, D5's quiet gate and the song-change silence test, all
    `silence_threshold` (0.02, about -40 dBFS);
  - D11: the quiet-material floor (`ABS_ENERGY_FLOOR` 0.08) and its drop confirmation;
  - the drop anticipation's build reference, which forgets at an absolute rate per second;
  - the accent governor's floor (`ACCENT_ENERGY_FLOOR` 0.05) and its warm-up;
  - the decision engine's build test (an energy *difference* over 0.1), which forced an 8 s drop hold;
  - the look's own levels.
- **Why the gain moved the tiers.** Scaling the input scales every one of those readings, against
  fixed lines. Measured before this change on a club arc (calm intro, build with a riser and a snare
  roll, drop, breakdown) mastered like a released record. That first version of the arc's build ended
  as loud as its drop; the test arc's build now ends about 3 dB under it, as a released record's does.

  | Input | Top tier reached | D11 drop hit | Drop section ends | Other |
  |---|---|---|---|---|
  | 0 dB | high | none | 40.4 s | build and drop clip to the same 1.0 |
  | -6 dB | mid | yes | 40.4 s | |
  | -12 dB | calm | yes | 39.5 s | |
  | -18 dB | calm | yes | 35.9 s | the quiet intro read as silence: nine false song changes in 75 s, D5 dropping out every bar |

  A hot feed was wrong too: at 0 dB the build and the drop both clipped to 1.0, so D11 could not
  confirm the drop as louder than its build.
- **What changed:**
  - *The meter* (`services/audio/energy_reference.py`, `GainFreeEnergy`, numpy only). The analyser
    runs it on every block after the beat analysis, from values it already has, so nothing is
    buffered and the beat path waits for nothing (measured about 0.1 ms a block, 0.63 ms at most
    while level steps are being weighed).
    - The **reference** is the 90th percentile of a 45 s window of short-term loudness: the loud
      part of the recent track. It follows that with a 1.5 s attack and a 6 s release.
    - Until the track has been heard louder than it started (the window's 90th over 20th
      percentile reaching 9 dB), the reference sits 8 dB above it. A cold start on an intro
      therefore reads calm, not as its own loud part. That headroom fades after 20 s over 40 s, so a
      track that never gets louder is measured against itself.
    - **Fast release** (the window cleared, the reference re-seeded with the headroom):
      - after 1.5 s of blocks under the noise floor;
      - after a level jump down of 10 dB held 3 s;
      - after a harmonic track change, if the level is 6 dB away from the reference.
    - A jump up of 6 dB held 1.5 s drops the quieter history from the window.
    - `tier_energy` (0..1) = 0.75 x min(1, 0.85 x level / reference) + 0.25 x cues. The cues are
      gain-free: onset density (blocks 3 dB over the short-term level) and brightness (the spectral
      centroid, 2 to 5 kHz). The analyser's flux sits at 1.0 on mastered music and was left out.
    - **The noise floor is the one absolute number.** Under -48 dBFS nothing is music; music starts
      3 dB above it, so a noise sitting on the floor never flickers in. Then `tier_energy` and the
      relative level are exactly 0, nothing enters the window, and the reference is never pulled down
      to amplify the floor. Over the floor the reading is not scaled, so a quiet send reads exactly as
      a loud one.
    - **Two relative levels.** The tiers read the short-term level against the reference.
      `energy_relative` is each block's own level against it: the gain-free twin of the raw block
      energy, kick transients included.
    - **A fader move** (same music, only the gain changed) scales every frequency alike: the level
      steps and the spectrum's shape does not. Each block weighs the split one second back, the
      second before against the second after. It is a fader move if:
      - the step is at least 6 dB and happens at the split, not as a crescendo;
      - the second half still holds it, with no decay slope (a dying chord is the same timbre getting
        quieter);
      - the median block shape (log centroid and band shares) matches. Medians, because a kick in one
        window and not the other dominates any average on sparse material.

      The reference moves by the step, so no tier moves. A possible step is latched from its edge,
      and the tiers hold the reading from before it. A drop or a breakdown changes the shape (the
      riser leaves, the kick and the bass arrive), so it is let go within three blocks and never taken
      for a fader move.
  - *Transport:* the analyser publishes `tier_energy`, `energy_relative`, `energy_reference_db`,
    `energy_gain_offset_db`, `level_jump` and `music_present` with the frequency data. `update_audio`
    takes them as optional arguments. `main.py`, the websocket and the musical harness pass them; the
    demo (authored levels, not a microphone) and hand-driven tests do not, and keep the raw level.
  - *Engine:*
    - `show_energy()` feeds the tier picks: D5's look choice, D12's energy tier and the restraint
      budget.
    - `gain_free_level()` (0.25 x the block's relative level) feeds the consumers that compare
      levels: D11's onsets and drop confirmation, the drop anticipation, the accent governor and the
      decision engine. 0.25 is where the loud part of the reference renders their constants were
      tuned on reads raw (`tests/musical`, drops about 0.2 to 0.25), so every gain gets their tuned
      0 dB behaviour.
    - "Is music playing" is the meter's noise floor.
    - **The rig's levels stay raw:** the look's own levels, and D5's level envelope (its picks are
      gain free; `render(..., level_energy=)` scales on the raw level). The drop-landing contracts
      are tuned on the build/drop contrast they give, and they keep a room tone dark.
    - The decision engine's automatic drop strobe plays the legacy strobe sequence only.
      `trigger_drop_strobe` is the operator's Drop, which also holds the autopilot in a drop section
      for 8 s. From the decision engine that put a drop on its own guess, past the section detector,
      and only at some gains (measured: 0, -6 and -12 dB, not -18), since its build test compares raw
      differences against absolute steps. This applies to every source: at full level the drop look
      now ends with the detector's drop rather than being held for 8 s.
  - *Section detector:* it keeps the raw level (it measures every feature against its own centre, so
    a steady gain does not move it). A step in the gain does move it, and a fader move is recognised a
    second late. So the engine keeps a 1.6 s tape of detector snapshots and inputs. On a fader move it
    puts the detector back to before the move, rescales its level history to the new gain, and replays
    the frames since: as if the music had always been at that gain. No offset is kept, so a cut to
    another record mistaken for a fader move costs the detector only the old record's level.
  - *A level jump is no drop.* A drop the detector names while the level is jumping is shown as a
    chorus until the detector leaves it, so D11's drop hit and the drop strobe window stay quiet.
    Jumping means any of:
    - a latched step whose blocks so far look like a fader move;
    - the 4 s after a fader move;
    - the short-term level 12 dB over the track's reference (a much louder record cut in).

    A real drop reads about +4 dB over a reference its own build has raised, and its shape differs
    from the build's at once.
  - *Status* (read only, for the meter): `GET /api/effects/group-dimmer/busking` carries `energy`:
    - `source` ("track" or "input level") and `tier_energy`;
    - `raw_energy` and `relative`;
    - `reference_db` and `gain_offset_db`;
    - `level_jump`, `drops_vetoed` and `music`.

    No controls were added.
- **Measured after** (the final code; the same arc at 0, -6, -12 and -18 dB, and with fader moves
  in it):
  - every gain gives the same tier energy (to 0.02), the same sections, tiers, restraint and D5 looks
    (boundaries within 1 s; in practice within the clock's lock jitter), and one D11 drop hit within
    a quarter beat of the true downbeat (30.33 s against 30.32 s);
  - the reference follows the fader dB for dB (-10.0, -16.0, -22.0, -28.0 dBFS);
  - D11's *accents* still differ with the gain (2, 11, 27, 27): they are granted through the flash
    ledger, which watches the rendered levels, and those stay raw;
  - the intro is calm, the build reaches high, the drop holds high with the strobe reserve open, and
    the breakdown comes back to calm;
  - fader moves of +18, -12 and +12 dB inside the arc read as +18.0, -12.4 and +11.4 and move no
    tier. The arc itself, a dense track and a song with a breakdown read no fader move at all;
  - a hard cut from a quiet record to a loud one and back re-settles within 8 s, with no drop hit.
- **How to try it:**
  1. `cd backend` and `venv\Scripts\python.exe -m pytest tests/test_energy_gain_free.py -q` (about
     40 s, synthetic audio only).
  2. Live: play a track with an intro, a build and a drop at the normal level, with the Group Dimmer
     Effect card open, and watch `energy` in `GET /api/effects/group-dimmer/busking`. Then turn the
     input down by about 18 dB (the Windows recording level, or the booth send) and play it again: the
     same tier line, the same looks and the same drop hit, with `reference_db` about 18 lower.
  3. Move the input level up or down in the middle of a verse. The tier does not move,
     `gain_offset_db` follows the move about a second later, and nothing is hit as a drop.
  4. Stop the music: `music` goes false within a quarter of a second, and nothing is hit or strobed.
- **Known limits:**
  - **A track whose first sound is its loudest part** reads 8 dB under its own reference (mid, not
    high) for its first 20 s. That covers a wall-to-wall record from a cold start, or one after a
    silence. It climbs as the headroom fades over the next 40 s, or at once when something quieter is
    heard.
  - **A long breakdown can drift up.** One that trips the downward jump rule re-seeds with the
    headroom, so it reads calm. One longer than about 20 s then drifts towards mid as the headroom
    fades.
  - **Some changes are taken for fader moves:**
    - a record cut in with no gap, at a different level but the same spectral shape (measured: two
      synthetic pad-and-bass records, dense into an intro);
    - a sudden same-timbre step in the music itself.

    Either way the tier does not move, and the new record reads at the old one's tier until its own
    contrast moves the window. A slow fade (under 6 dB within 0.15 s) is not taken for a fader move:
    it reads as the music getting louder or quieter until the window follows.
  - **A recognised fader move takes a second.** The tiers hold through it, but for that second D11's
    onsets see the jump (perhaps an accent). For 4 s after it no drop is named.
  - ~~**The rig's brightness still follows the input level (the biggest limit).**~~ Fixed by task #63
    once the send is learned (see "Gain-free brightness"). As it stood after #61: the decisions are
    gain free; the levels they are rendered at (the look, D5's envelope) are raw, as the drop-landing
    contracts and the dark room-tone floor need. A -18 dB send makes the same choices, much dimmer,
    and D11's accents (granted against those levels) come out differently. Making the levels gain free
    too means retuning the drop-landing contracts in `tests/musical`.
  - **A drop with almost no build** (one or two bars after a long intro) is named by no one at any
    gain: the section detector wants a rise and D11 a build to watch. The level-jump veto is not
    involved (measured: none vetoed); not compared with the code before #61.
  - **A hot feed clips the detector's input.** The section detector still reads `min(1, rms x 2)`,
    so on a master near full scale a boundary can land a second or two off its place at -18 dB
    (measured: one chorus boundary 1.7 s apart on a 2-bar-build variant of the arc).
  - **A steady noise over the floor** (a hum, an open mic) is capped at calm once it has had no
    onset for 4 s, so it picks calm looks and never opens the strobe reserve; it is still "music", so
    the idle look does not take over until it stops.
  - **The noise floor (-48 dBFS) is absolute.** On a send where the loud part of the track sits
    about 20 dB under full scale, passages about 28 dB under that loud part read as no music.
  - **Still raw:**
    - the analyser's beat gates (`BEAT_RMS_GATE`, -52 dBFS);
    - the beat clock's comb, which is scale free;
    - the section detector, apart from the fader replay;
    - the analyser's own `normalized_energy`, unchanged.
  - **Synthetic material only.** Validated on numpy-made audio, not yet on recorded club sets.
- **Older tests that changed:**
  - `tests/integration/test_api_busking_parity.py`: the busking status's exact key set gains `energy`
    (as D12b added `palettes`), with what that block reads when no analyser feeds the engine.
  - Hand-driven engine tests pass no gain-free values and run exactly as before. The musical harness
    (`tests/musical/metrics.py`) passes them, as `main.py` does, and its contracts all hold.
  - `tests/unit/test_drop_anticipation.py::test_a_prediction_that_never_confirms_returns_the_rig_to_the_build_level`
    failed before #61 (0.00523 against 0.00471) and fails the same way after; it is not part of this
    change. Fixed in #62 (below).
- **Tests:** `backend/tests/test_energy_gain_free.py`:
  - the four-gain sweep: sections, tiers, D5 looks, tier energy, the reference, the drop hit and the
    top tiers;
  - the calm intro at 0 dB, the breakdown, and effects black on the wire;
  - silence and noise at the floor, and a steady noise 8 dB over it;
  - cuts between records;
  - fader moves on the same music, and the music never taken for one;
  - the meter alone: exact scale invariance, zero under the floor, release on silence, and the status.

## Drop dip recovery (task #62: a called-off drop never out-jumps the build)

- **Symptom:** `test_drop_anticipation.py::test_a_prediction_that_never_confirms_returns_the_rig_to_the_build_level`
  failed on #59 and later. Recovering from a drop dip that never confirmed was the steepest rise
  the rig made: 0.00523 per frame, against the build's own 0.00471.
- **Root cause:** the dip was given back at a fixed rate (full depth over one bar). The rig under
  the dip is `look * (1 - dip)`, so each frame rises by `look_step * (1 - dip) + look * release`.
  On the look's own rising edge the two terms add. The bug is older than #59; #59 only removed
  what hid it. The test's feed has no periodic onsets. Before #59 the beat clock locked on it anyway,
  at 126.4 BPM (a peak of the tempo prior, the same false lock #59 fixed at 174 BPM). The build then
  flashed on every beat, a 0.115 step, so "no larger than the build's biggest jump" was trivially
  true. With #59 the clock rightly stays unlocked, the build is a smooth pulse, and the stacking
  shows. Measured by swapping the pre-#59 `effects_engine.py` into a probe run.
- **What changed** (`effects_engine.py`):
  - At the end of every rebuild frame, `_drop_dip_observe_rig` records the look under the dip:
    the rig's mean level divided by `1 - dip`. It keeps the look's last two steps and its steepest
    rise, remembered for `_DROP_DIP_RISE_MEMORY_S` (8 s).
  - `_drop_dip_release` sizes each frame's give-back so the rig rises no faster than that steepest
    rise, with `_DROP_DIP_RELEASE_MARGIN` (5%) held in hand. The release is decided before the
    frame renders, so the slope is projected from the last two frames, with a guard band.
  - Pacing only ever slows the fade, never speeds it up (`_DROP_DIP_RELEASE_MAX_RATE` = 1.0x the
    one-bar fade). So the whole dip always takes at least a bar to come back, which is longer than
    a beat at any tempo. A first version let flat or falling frames release at 1.5x. That gave the
    musical build's dip (`tests/musical/test_musical_behaviour.py::test_a_predicted_drop_that_never_arrives_costs_the_show_nothing`)
    back in 0.72 s, under a beat, which reads as a snap.
  - On a still look the allowance is the plain one-bar fade, so the release behaves as before #62.
  - After `_DROP_DIP_RELEASE_TIMEOUT_BARS` (2) bars of releasing, the plain fade is the floor, so
    a dip over a swell always lets go.
  - The onset limiter, the commit's instant release and the drop-section zeroing are unchanged.
  - Result on the unit test's build: the dip is gone by 10.07 s (2.07 s after the projected
    instant; the test allows 2.5 s), and the steepest rise in the release window is 0.00424
    against the build's 0.00471.
- **The test is unchanged.** Its bound is right: #59 made it meaningful.
- **New tests** (`tests/unit/test_drop_anticipation.py`), both driving `_drop_dip_observe` /
  `_drop_dip_release` over scripted looks:
  - a sine-pulsed build released from eight phases never rises faster than the look alone (the
    old fixed fade fails: 0.00766 vs 0.00669);
  - a swell still lets go, and a still look keeps the one-bar fade.
- **How to try it:** from `backend/`, run
  `venv/Scripts/python.exe -m pytest -q tests/unit/test_drop_anticipation.py`.
  Live: play a build whose drop never comes (a fade-out or a false build), with the busking
  renderer in auto. The dip before the projected bar line should fade back inside the build's own
  pulse, not as a ramp laid on top of it.
- **Known limits:**
  - Operator-owned fixtures are not dipped. Dividing the whole rig by `1 - dip` over-estimates the
    look there, which only slows the release.
  - The look's slope is read one frame late. The guard band and margin cover a smooth pulse, but a
    look that steps up on the very frame the dip is releasing can still exceed its recent max rise
    for that frame.
  - On a still look any release is, strictly, larger than the look's zero motion. That is the
    plain one-bar fade, by design.
  - A look rising steadily for over two bars gets the plain fade on top of its rise.
  - Because pacing only slows the release, a busy pulsing build takes somewhat longer than a bar to
    recover: about 1.1 bars on the unit test's build. A look that rises for most of the bar could
    stretch it towards the two-bar floor.

## Gain-free brightness (task #63: the rig is as bright at -18 dB as at 0 dB)

- **Symptom:** after #61 a -18 dB send made the same choices as a 0 dB one, much dimmer. Measured on
  the club arc: drop rig mean 0.398 at 0 dB, 0.255 at -6, 0.147 at -12, 0.079 at -18; the intro,
  build and breakdown the same way.
- **Root cause:** every level the rig renders was a multiple of `audio_features.energy`, the raw
  `min(1, 2 x rms)`, and that is a multiple of the send. Where it scaled intensity:
  - the look renderer (`_update_fixtures_rebuild`):
    - every look level (beams under the look's dimmer effect and chase, the renderer's own chase,
      bars, washes, the bed, the breakdown, the snare burst's floor);
    - the drop bed (`min(0.80, energy x 2.6)`) and the crossing into it;
    - the gates that light or flash a fixture: the drop strobe's rate line (0.65), the snare
      strobe's absolute floor, the white lift (0.68), the dimmer clock's reset at energy 0;
  - D5's level envelope (`render(..., level_energy=)`, every auto level x `min(1, envelope / 0.7)`);
  - the legacy renderer: Layer 1's base intensity, the dimmer effect's `intensity *= energy`, the
    busking floor `0.45 x energy` and the x1.9 lift with their 0.05 gates;
  - non-reactive busking: the clocked chase's levels and the drop strobe's 0.58 line;
  - `_on_beat`: the white strobe flash (0.85) and the white accent lift (0.82, 0.7).

  D11's hit levels are not energy-scaled; its hits and accents are granted by the flash ledger
  against the rendered levels, so they follow from the above.
- **What changed:**
  - *The meter* (`GainFreeEnergy.level_energy`): the raw level as it would arrive at the send the
    look was tuned on: `2 x rms x 10^((NOMINAL_REF_DBFS - send_ref_db) / 20)`.
    - `NOMINAL_REF_DBFS` (-18.4 dBFS) is where #61's reference settles on the render the drop
      contracts were tuned on (`tests/musical`'s intro/build/drop track: -18.42 measured; the other
      reference renders settle between -16.4 and -18.9), so that track renders as it was tuned.
    - `send_ref_db`, the send, starts there. It follows #61's `reference_db` only while that can be
      trusted: the prior headroom gone, no level step being weighed, no level jump.
      - **Dimming** (the reference over the send): at once, with a 6 s time constant.
      - **Brightening by more than 1 dB:** only after the reference has stayed more than 1 dB under
        the send for 15 s (`SEND_DOWN_HOLD_S`), then with a 5 s time constant. A build can make the
        track "heard loud" before its loud part arrives. On the drop-contract track trust comes 18 s
        in, about 10 dB under its loud part; with no hold that drop rendered 3.4 dB bright. A build
        is shorter than the hold; untrusted stretches pause it.
      - **The last 1 dB** (`SEND_SETTLED_DB`) brightens with a 10 s constant and no hold, and the
        hold starts again. Once the gains have converged they then carry the same state, whichever
        side each came from.
    - It **holds** through silence, releases and track changes (the booth's send outlives a
      record), and moves by a recognised fader step at once. The correction is capped at +/-24 dB.
    - Under the noise floor `level_energy` is exactly 0. It is computed from the unclipped RMS (the
      raw `min(1, 2 x rms)` clips on a hot feed), on the same block, so nothing is buffered.
  - *Transport:* the analyser publishes `level_energy` with the frequency data; `main.py`, the
    websocket and the musical harness pass it to `update_audio(level_energy=)`.
  - *Engine:* `level_energy()` feeds every site above. Without a gain-free source (hand-driven
    tests, the demo) it is the raw level, as before. Audio loss settles it with the rest of the
    audio state. The busking status's `energy` block shows it.
  - **Why not the block's ratio to #61's reference directly?** That was tried first
    (`0.25 x energy_relative`). From a cold start the reference carries 8 dB of prior headroom, so:
    - a record that starts loud rendered at 0.4x for 20 s and more. The dense track's p95 fell to
      0.11, against `test_harness_reads_the_real_engine_not_a_model`'s 0.25;
    - a -45 dBFS room tone, measured against itself, lit the rig
      (`test_a_steady_noise_floor_leaves_the_rig_dark`).

    Until the send is known, the rig renders exactly as before, so both stay as they were.
  - **Learning rules rejected on the way** (measured):
    - 10 s for all brightening: a -18 dB send was still 0.21 dB off when the breakdown stopped the
      reference being trusted, and kept it through the next pass;
    - 3 s for the last dB: the drop-contract track's reference, still climbing from just under
      the send, brightened its drop by 0.34 dB;
    - a "converging" state cleared within 0.05 dB: a send that converged from above never reset
      its hold, so in the next build -18 dB brightened 15 s before the other gains.
- **Measured after** (the club arc twice, then its drop after the breakdown, then silence, at 0, -6,
  -12 and -18 dB):
  - the send is learned exactly the fader's step apart (corrections -11.07, -5.07, +0.93, +6.93 dB);
    through the second pass the four sends agree within 0.07 dB;
  - on the second pass the level the rig scales on agrees within 0.001. The rig mean agrees within
    0.0015 in every section, and each fixture's section mean within 0.011 (a chase phase). The
    median frame differs by under 0.001; the rest is a chase step or strobe flash a frame apart;
  - the drop after the breakdown takes the rig from 0.020 to 0.105 at every gain;
  - the drop-contract track renders as on the raw level (its dynamic range, p95 - p5, 0.4471 both
    ways), and its correction stays under +0.25 dB;
  - the breakdown-to-drop step lands within 50 ms of the raw path and of 0 dB;
  - silence after the set reads exactly 0.
  - **A hot master is now as bright as the reference renders.** The arc (a released record near
    -11 dBFS RMS) renders its drop at 0.18 rig mean at every gain, where 0 dB used to give 0.40.
    The look was tuned on the nominal send, and `NOMINAL_REF_DBFS` is the one number to move if
    the loud part of a track should be brighter or dimmer everywhere. The grand master is the
    operator's control.
- **How to try it:**
  1. `cd backend` and `venv\Scripts\python.exe -m pytest tests/test_gain_free_brightness.py -q`
     (about a minute, synthetic audio only).
  2. Live: play a track with a drop at the normal level with the Group Dimmer Effect card open.
     Then turn the input down by about 18 dB and play it again. Once
     `GET /api/effects/group-dimmer/busking` shows the drop has been heard, `energy.level_energy`
     and the rig come back to the same level, and `energy.reference_db` stays about 18 dB lower.
  3. Stop the music: the rig goes dark as before.
- **Known limits:**
  - **The first loud part on a new send renders at the old one.** From a cold start, and after a
    send change that was not recognised as a fader move, the rig follows the input level (as
    before #63) until the reference is trusted. On the arc that is 20.7 s in, in the build. A
    louder send is learned at once; a quieter one waits for the 15 s hold.
  - **So the first drop on a new send moves while the send is learned.** Measured on a cold start:
    - **0 dB** (a send 11 dB over the nominal): the correction goes from -3.6 dB at the drop to
      -10.4 dB 20 s into it. The first drop starts at the old, hotter level and settles about 7 dB
      down.
    - **-18 dB:** nothing is learned until 3 s into the drop (the hold). The correction then rises
      to +6.2 dB within 15 s, so the first drop starts at the old, dimmer level and comes up.

    From the second pass on, every gain renders the same.
  - **A wall-to-wall record from a cold start** is trusted only when the prior headroom has faded
    (59.7 s on a 150 s dense track), and a quieter send waits 15 s more. At -18 dB the correction
    is +11.2 dB at 80 s and within 0.1 dB of 0 dB's (18.0 dB apart) by 120 s. Task #69 takes the
    send from the window once, after 20 s of real music over a flat window, so such a record is
    learned 18.0 dB apart from 20 s (docs/REAL_RECORD_BENCH.md, #69). A record that shows its
    contrast first still follows this path.
  - **A quiet record after a loud one at the same send stays quiet** until its own loud part is
    trusted; then it is measured against itself, like any gain-free reading.
  - **A noise over the floor after a low send has been learned** is lifted with the music. A
    -45 dBFS hum on a learned -18 dB send renders like a -37 dBFS one did. Under the floor it is
    still exactly 0.
  - **A recognised fader move takes a second**, as in #61; for that second the rig follows it.
  - **Still raw** (decisions, not levels): the busker section intent and the reactive fallback
    section detector's energy lines, the beam look scheduler, the section detector's input.
  - **Synthetic material only.**
- **Older tests:** none changed. Nothing asserted that brightness follows the input gain.
  - `tests/musical/test_musical_behaviour.py::test_dimmer_dynamic_range_is_wide_enough_to_read` is
    a strict xfail on the drop-contract track's dynamic range (p95 - p5 against 0.45). It xfails on
    the raw level (0.4471, checked by putting the raw level back in place of `level_energy()` and
    running the test). The first #63 design flipped it to XPASS(strict), a failure, by brightening
    that track's first drop (0.6078). Its marker was left alone, and the learning rules above
    put it back at 0.4471.
  - An earlier note here said it already XPASSed before #63 (0.478). That was measured through a
    different engine setup from the test's `run_cached`, and was wrong.
- **A flaky acceptance test, and why** (found in the wide `-k` run):
  - **The symptom.** `test_a_drop_after_the_breakdown_still_raises_brightness_at_every_gain` passed
    with the file alone and failed in the wide run, at -6 dB: drop 0.09473 against 0.10503.
  - **Not a leak, and not test order.** Three plays of the same input in one process gave 0.10503,
    0.09473 and 0.10503. Every dimmer differed from the first frame, while the meter (the level, the
    send, every status field) was identical to the bit.
  - **The cause.** The look library picks its looks at random (a night should not open the same way
    every time). It seeds from OS entropy unless the engine has `look_seed`, and the musical
    harness's `build_venue_engine()` gives none. So each of the four gains drew its own first look,
    and the frame-by-frame comparison held only when the draws happened to agree.
  - **The fix.** The #63 file builds its engines with `look_seed` (63), as the unit tests that compare
    renders already do. No assertion or tolerance changed, and the app is unchanged: an unseeded
    chooser is the intended product. The harness default stays unseeded, so no other musical test
    sees different looks.
  - **Checked.** Plays are now identical to the bit; the file passes under seeds 1, 7 and 2024 as
    well, alone, and after `tests/test_energy_gain_free.py` (the wide order).
- **Tests:** `backend/tests/test_gain_free_brightness.py`:
  - the input is quieter dB for dB, and the send is learned exactly the fader's step apart;
  - the same level and the same per-fixture intensities at every gain, section by section;
  - silence after the set is exactly dark, a cold start is exactly the raw level, and under the
    floor is 0 at any send;
  - the drop after the breakdown raises the rig at every gain;
  - an effect step's off fixture is exactly 0.0, and DMX 0 on the wire;
  - no added latency, at the meter and on the drop's landing.

## Loud drops stay bright (task #64: a club master's drop is not dimmer than before #63)

- **Symptom:** after #63 a loud, heavily mastered record at the normal (0 dB) input level rendered
  its drop much dimmer than before: the club arc's drop 0.18 rig mean against 0.43. At LIV the
  rig did not seem to respond to the music.
- **Root cause:** #63 renders every record's loud part at `NOMINAL_REF_DBFS` (-18.4 dBFS), where the
  reference renders' loud part settles. Those renders peak at 0.35 (-9 dBFS) by the harness's
  convention. A released record peaks near full scale, so its loud part sits about 11 dB hotter
  (the arc: -7.3 dBFS), and #63 took those 11 dB off. Every record's drop came out at the same
  brightness, the brightness of a quiet-peaking reference render.
- **Measured before** (`.venv` scratch run: each record played twice, so the second pass has a
  learned send; rig mean / level per section; "pre-#63" is the raw level put back in place of
  `level_energy()`, the substitution #63's latency test uses):

  | record (peaks; peak-to-loudness) | section | pre-#63 0 dB | #63 0 dB | #63 -18 dB |
  |---|---|---|---|---|
  | club arc (-0.45 dBFS; 6.96 dB) | drop, pass 1 | 0.421 | 0.242 | 0.139 |
  | | drop, pass 2 | 0.437 | **0.184** | 0.178 |
  | | build, pass 2 | 0.173 | 0.052 | 0.051 |
  | | intro, pass 2 | 0.046 | 0.013 | 0.013 |
  | arc limited harder (drive 8; 3.97 dB) | drop, pass 2 | 0.489 | 0.198 | 0.198 |
  | arc unlimited (drive 0; 15.2 dB) | drop, pass 2 | 0.194 | 0.170 | 0.039 * |
  | drop-contract track (-9.1 dBFS; 9.37 dB) | drop, pass 1 | 0.206 | 0.208 | 0.058 * |

  \* Never learned at -18 dB: its quiet sections fall under the -48 dBFS floor (a #63 limit).

- **The fix, part 1: brightness from the mastering, not the input level**
  (`energy_reference.GainFreeEnergy`):
  - **`plr_db`**, how hard the record is mastered: the loud part's peaks over its loudness (the
    90th percentile of each 0.25 s slot's highest block peak, over the window's loud level). A
    ratio of the track to itself, so no fader moves it (identical to 0.01 dB at 0 and -18 dB).
    Measured while trusted: club arc 6.8 to 7.0, harder master 3.95, the drop-contract track 9.17
    to 9.3, click and drum renders 9.4 to 12, the unlimited arc 10.5 to 16. The analyser passes
    each block's peak (`update(..., peak=)`, one `max(abs)` on the block it already has).
  - **`peak_send_db`**: where the loud part's peaks sit, learned like the send (#63's learner,
    trust and hold, shifted by a recognised fader step, held through silence and releases). Its
    last dB converges on 4 s, not #63's 10 s: a master's peaks do not climb through a drop the
    way a loudness reference does. With 10 s a send learned from below was still 0.13 dB off at
    the end of the arc. That last dB brightens only while the window holds the record's loud
    part (see the gate), so a build's lower peaks cannot brighten its drop.
  - **`master_weight`** (0..1): 0 at a reading of 8.75 dB and over, 1 at 7.5 and under. It moves
    only while the send is trusted and the window holds the record's loud part: the gate opens
    with the reference within 1 dB of the learned send and shuts 3 dB under, linear between, and
    otherwise the weight holds (intros, builds, breakdowns, silence, track changes). Two rejected
    first tries, measured:
    - gating on the moment's own level: the arc's build climbs to within 3 dB of its drop and
      reads 9 to 11 dB (the drop has left the 45 s window), so the weight fell to 0.45 and the
      late build went 6 dB dim;
    - a hard gate: at sends 0.07 dB apart (#63's residual) it flipped a block apart, a 0.11 dB
      difference between gains.
  - **The correction** is #63's, blended by the weight towards "the loud part's peaks at full
    scale" (`NOMINAL_PEAK_DBFS - peak_send_db`). For a released record at the normal level that is
    exactly how it rendered before #63. At weight 0 it is #63's to the bit: the drop-contract
    track never reads under 9.17 while trusted, so its renders and the dynamic-range xfail
    (0.4705 p95-p5 on that track's first pass, unchanged) do not move.
- **The fix, part 2: the section detector gets the raw level unclipped**
  (`schemas.audio.engine_energy(..., clip=False)`, passed by main.py, the websocket and the
  musical harness as `update_audio(detector_energy=)`; the detector and its fader tape read it;
  audio loss settles it like the rest):
  - With the arc bright again, #63's per-fixture check failed in the second build: one mover's
    section mean differed by 0.040 at -6 dB, against 0.02, while the level agreed to 0.0004.
  - The section detector disagreed: 0 dB called the late build "buildup" from 103.3 s, every
    quieter gain still "verse". -6, -12 and -18 dB agreed frame for frame; only 0 dB differed.
  - The detector measures against its own running centre and spread, so it is gain free except
    where its input clips, and `min(1, 2 x rms)` clipped 23% of the arc's drop at 0 dB (none at
    -6). With the clip removed, 0 and -6 dB agree on all 1,020 frames. The reference renders
    never reach 1.0, so their decisions cannot move. It was there under #63 too, hidden by a
    0.05 build.
- **Measured after** (same run, committed code):

  | record | section | pre-#63 0 dB | #64 0 dB | #64 -18 dB |
  |---|---|---|---|---|
  | club arc | drop, pass 1 | 0.421 | **0.420** | 0.257 |
  | | drop, pass 2 | 0.429 | **0.437** | **0.437** |
  | | build, pass 2 | 0.169 | 0.178 | 0.178 |
  | | intro, pass 2 | 0.046 | 0.048 | 0.048 |
  | | breakdown, pass 2 | 0.094 | 0.099 | 0.099 |
  | arc limited harder | drop, pass 2 | 0.495 | 0.498 | 0.492 |
  | arc unlimited | drop, pass 2 | 0.194 | 0.170 (as #63) | 0.039 (as #63) |
  | drop-contract track | drop, pass 1 | 0.206 | 0.208 (as #63) | 0.058 (as #63) |
  | sparse trio, dense loud | whole | 0.018, 0.130 | 0.018, 0.130 (as #63) | |

  The pre-#63 arc's second drop reads 0.429 here against 0.437 in the before table: the
  detector's unclipped input applies on that path too.

  **The first bars of a first play** (a record heard once, the LIV case), rig mean from the drop's
  downbeat, pre-#63 then #64 at 0 dB:

  | play | 0-2 s | 0-4 s | 0-8 s | 8-16 s |
  |---|---|---|---|---|
  | the arc from a cold start | 0.852 / 0.848 | 0.832 / 0.823 | 0.658 / 0.636 (-3%) | 0.343 / 0.346 |
  | the arc after a dynamic record (weight 0, send learned) | 0.508 / 0.507 | 0.657 / 0.654 | 0.540 / 0.505 (-6%) | 0.379 / 0.388 |

  #63's send dims during the build before the weight has evidence (the correction reaches -4.5 dB
  4 s into the drop, back to -0.6 dB at 8 s). The opening hit saturates either way, so the first
  4 s are within 1%.

  **Reference renders that read as loud masters are lifted** (one pass, as the musical suite plays
  them, pre-#63 then #64 at 0 dB): the song render (7.34 dB, peaks at -9 dBFS) from mid-track at
  +9.1 dB, rig mean 0.100 / 0.158, p95 0.165 / 0.340; the DJ mix on the ramp (weight 0.18 to 0.53,
  +1.1 to +3.6 dB), rig mean 0.092 / 0.110, p95 0.152 / 0.192. Gain free, a compressed record
  peaking at -9 dBFS is a loud master played 9 dB down, so it renders as at full level.
- **Known limits:**
  - **The mapping is fitted to the harness, not a law.** The reference renders peak at -9 dBFS
    and read 9.2 to 12 dB, so the weight has to be 0 there. The club arc reads 6.9, so the
    dead zone between 7.5 and 8.75 dB is narrow. A real record on the ramp gets a part lift
    (the synthetic DJ mix reads 8.0 to 8.5: weight 0.18 to 0.53, +1.1 to +3.6 dB). On the ramp
    the weight is steep in the reading (0.8 per dB), and the song and DJ mix readings differed
    by 0.04 to 0.05 dB between 0 and -18 dB, which the ramp turns into roughly 0.4 dB of
    correction. Not tested.
  - **A record mastered with peaks far under full scale and read as a loud master** is lifted by
    that distance (measured above: the song render +9.1 dB). The dense render (7.4 dB) would be
    too, but is never trusted inside its 24 s. No musical test changed.
  - **The weight holds across records**, like the send. A dynamic record straight after a loud
    master starts on the loud master's rendering: measured at most 1.58 dB over the brighter of
    #63 and pre-#63, for about 15 s, until its own loud part is heard. A quiet trio after the arc
    renders at its pre-#63 level (0.03) until it is trusted, 11 dB over what #63 gave it.
  - **The first drop on a new send** still moves while the send is learned (#63's limit). At -18 dB
    the arc's first drop is 0.257, against 0.420 at 0 dB, and from the second pass on every gain
    renders the same.
  - **Inside a drop** the correction can drift 0.11 dB over its steady value while the window
    still mixes in the build's peaks (inside #63's +0.25 dB bound for this property).
  - **A hot feed that clips the input** clips the peaks, reads lower, and is lifted more. Not
    measured. **Synthetic material only.**
- **How to try it:**
  1. `cd backend` and `venv\Scripts\python.exe -m pytest tests/test_loud_drop_brightness.py -q`
     (about 2 minutes, synthetic audio only).
  2. Live: play a loud club record (a released master) at the normal level with the Group Dimmer
     Effect card open. Once the drop has played for a few seconds, `energy.level_energy` in
     `GET /api/effects/group-dimmer/busking` sits near the raw level, not about 11 dB under it,
     and the drop is as bright as it was before #63. The meter's own reading (`plr_db` about 6 to
     8, `master_weight` near 1, `peak_send_db`, `send_correction_db` near 0) is in the analyser's
     `show_energy.status()`; no endpoint shows it yet.
  3. Turn the input down 18 dB and play it again: after the send is learned the drop comes back
     to the same brightness.
  4. Play a quiet or dynamic record: `master_weight` falls to 0 once its loud part has been heard,
     and it renders as #63 does.
- **Older tests:** no assertion, tolerance or marker changed. The two strict xfails (the drop
  track's dynamic range, the sparse track's contrast) still xfail. The musical harness's mapping
  (`tests/musical/metrics.py::analysis_to_engine_kwargs`, which mirrors main.py) gained the
  `detector_energy` argument; the look bench scripts use that mapping and get it too.
- **Full suite:** 2 failed, 4312 passed, 38 skipped, 5 xfailed. Both failures predate #64: they
  fail the same way with the #63 base's engine, meter, analyser and schema files put back
  (`test_move_in_black.py::test_what_d10_adds_to_a_200_head_frame_stays_under_50_ms` and
  `test_movement_link.py::test_the_automatic_build_links_through_the_engine_and_a_unison_look_never_makes_it_solid`:
  the hand-driven engine never reaches a linked chase). Neither is in the `-k` selection.
  #65 traced both to #59, below.
- **Tests:** `backend/tests/test_loud_drop_brightness.py` (look seed 64): the drop within 10% of
  pre-#63 at 0 dB (two masters) and at -18 dB once learned; no section past its old level, and
  contrast kept; the reading and weight the same at 0 and -18 dB; a dynamic record (ridden so it
  is learned even at -18 dB), the drop-contract track and a quiet trio exactly on #63; a dynamic
  record after a loud master handed back to #63; silence dark with the weight held; a real
  quiet-to-loud change; a build cannot brighten its drop; off is 0.0; no added latency at the
  meter or on the landing.

## Two D10 engine tests after #59 (task #65: a flat test feed no longer locks the clock)

- **Cause:** #59 (`5a27818`, `_CLOCK_ACQUIRE_MIN_CONTRAST` and `_clock_is_peak`) stopped the beat
  clock taking a tempo from a feed with no comb peak. Before it, a flat level "locked" at the
  tempo prior's ~124.9 BPM. Two D10 tests drive the engine with a flat hand-set level, so since #59
  their clock never locks. In `test_movement_link.py::test_the_automatic_build_links_through_the_engine_and_a_unison_look_never_makes_it_solid`
  D5 engages only on a locked clock (`_auto_dimmer_playing`), so the build never linked. In
  `test_move_in_black.py::test_what_d10_adds_to_a_200_head_frame_stays_under_50_ms`, unlocked,
  the D12 change governor moves every two bars instead of on phrase lines. A position change at
  bar 3 held 100 heads in black again, and the run ended on `holding`, not `linked`. Measured:
  with the pre-#59 acquire put back in memory, both pass unchanged. Not timing, test order or the
  look library (both already seed `look_seed=1`).
- **Fix:** test setup only. Both loops hold `engine._clock_locked = True` each frame, as a playing
  show has it (the same as `test_dimmer_auto._play` and the other engine tests that drive levels by
  hand). The engine, and #59's refusal to lock on a flat feed, are unchanged. No assertion,
  tolerance or time budget changed.
- **Tests:** `tests/unit/test_move_in_black.py` 9 passed, `tests/unit/test_movement_link.py` 12
  passed, `tests/test_loud_drop_brightness.py` 17 passed, `tests/test_gain_free_brightness.py` 17
  passed, `tests/unit/test_drop_anticipation.py` 31 passed (each file run on its own). The 200-head
  timing test passed three times (alone, with the other fixed test, and in its whole file).

## Palette cap (#71: 2 or 3 colours at a time)

Full write-up: `docs/PALETTE_CAP.md`. In short:

- **The cap.** The rig shows at most N key colours at once: N = 2 or 3, default 3. White and black do not
  count.
- **Where it is applied.** One choke point, `EffectsEngine._emit_dmx`. The DMX bytes and the previs rows
  are rewritten there together.
- **What it changes.** Each fixture keeps its level and saturation, and takes the hue of its slot's key
  (beams, bed or bars). Dimmer, position, wheel and shutter bytes are never touched.
- **When the palette changes.** Only on a section change or a drop, on the downbeat, and never to the
  palette just shown. A colour change point inside a section only turns the slots.
- **The crossfade.** It lasts one beat. Each slot crosses as one, so the old and new palettes never
  overlap and no frame exceeds N.
- **The setting.** `cap` in `PaletteSettings` (`2`, `3` or `off`), saved in `palettes.json`. It is
  `POST /api/effects/palettes {"cap": ...}`, and the "Colours at once" select on the Group Dimmer card.

## How to try it

**D12c gobo slot tables:** the demo rigs carry no fixture profiles, so use a database rig.
1. Import a moving head whose wheel the source describes:
   - a GDTF file (Fixtures → import GDTF), or
   - an OFL fixture from the local snapshot whose gobo channel names its slots.
   `GET /api/fixtures/{id}` shows `gobo_wheel` for a GDTF. For an OFL import, the gobo channel's
   `value_ranges` list "Open", "Gobo 2", "Gobo 2 shake" and so on.
2. Patch a few of those heads into a rig, activate it, and switch the gobo library on:
   `POST /api/effects/palettes` with `{"gobo": "auto"}`.
3. Play a track with verses, choruses and a drop in auto mode, with the Group Dimmer Effect card open.
   - The palette line names the heads' own slots: "gobo soft texture (Dots, Leaves breakup) on 4 heads".
   - On the DMX monitor, the head's gobo channel shows only the centres of its static slots, and never a
     value from its chart's shake or rotation rows, even in the drop's sharp beams.
   - The rule from D12b still holds: a lit gobo never changes mid-phrase.
4. A bundled head (or any profile without a table) behaves exactly as in D12b.
5. `{"gobo": "off"}` puts every wheel home on the next dark frame or phrase line. From then on the output
   is the same, byte for byte, as a show that never had tables.

**D12b palette libraries:** play a track with verses, choruses and a drop in auto mode, on a rig with
moving heads that have gobo wheels (`club_night` among the demo rigs), with the Group Dimmer Effect card
and the 3D previs open. Out of the box nothing differs from D12, and the card reads "Palettes: colour
designed (default) · gobo off · position from the looks". Then switch the libraries on:
`POST /api/effects/palettes` with `{"colour": "library", "gobo": "auto", "position": "focus"}`.
- At the next change point the verse takes a scheme: the heads in one colour, the pars in its partner,
  and on a triad the bars in the third. The card names it ("colour teal / amber (pair)"). Eight bars
  later a colour change swaps the two over, and nothing else moves.
- The heads take a gobo. Watch the DMX monitor's gobo channel on a head that is lit: it never changes
  mid-phrase. It changes when that head goes dark in a chase, or right on the phrase line. The card counts
  "2 waiting for black" meanwhile.
- A position change sends the heads to a focus point (the dance floor, the DJ, the audience line, or a
  high sweep over the room) while the movement carries on. With a database rig whose room has a booth and
  a dance floor marked, the card adds "(room)", and the beams land on those points.
- When the chorus comes back, it opens with exactly the scheme, gobo and focus point it had the first
  time.
- `{"colour": "designed", "gobo": "off", "position": "looks"}` puts it all back. The gobos go home on the
  next dark frame or phrase line.

**D12 busking parity:** play a track with verses, choruses and a drop in auto mode, with the Dashboard's
Group Dimmer Effect card and the 3D previs open. Nothing has to be set.
- Watch a verse. Every 8 bars **one** thing changes, never two: the heads take a new position, or the
  colour moves, or the movement goes to half or double time. The card's "Look changes" line names each
  one and counts the 2-bar hold.
- When the chorus comes back, it opens with exactly the look and colour it had the first time. The card
  says "(recalled)" and the chip lists it.
- Early in a quiet song the "Reserve" line holds back the blinders, the fastest chases, the strobe and
  the full rig. They open as the song gets loud and goes on, and all of them on the drop.
- Send `POST /api/effects/venue-style` with `{"style": "stage"}`. The card reads "Venue: stage · fades
  0.6 s · key light 30% · no strobe or blackout": chases and bumps glide, the pars never go below 30%,
  and the build into the drop no longer blacks out. `{"style": "club"}` puts it back.

**D11 smart hits:** play a track with a build and a drop, in auto mode, with the Dashboard's Group Dimmer
Effect card and the 3D previs open. Nothing has to be set. In a verse, the snare on 2 and 4 bumps the
washes and pars a few at a time, walking along them; the card's "Last hit" line names each one. As the
build rises the card reads "Next drop: in … beats · from the build" (or "predicted"). About a bar before the
drop it adds "draining": the rig stops rising and sinks, and for the last beat every fixture is dark (DMX 0
in the console's monitor). On the 1 of the drop the whole rig snaps to full and decays over two beats into
the drop's look, and the card reads "Last hit: Drop hit (whole rig) · … ms after the beat". If the drop
does not come, the rig glides back up and nothing is hit. To make the hits hunt harder, send `POST
/api/effects/group-dimmer/hits` with `{"sensitivity": 0.8}`; `{"accent_fixture_ids": [...]}` sets which
fixtures the accents walk, in that order; `{"enabled": false}` switches the hits off.

**D10 dimmer plus movement:** play a track in auto mode on a rig with moving heads and open the 3D previs.
At each new phrase or section, watch a head that is lit: it carries on with its old movement and colour,
and swings to the new look only once a chase or bump takes it dark (or after about 2 beats, as a glide).
The card's line reads "Move in black: on (waits up to 2 beats) · n fixtures waiting in black" while it
waits. Then start a linked chase on the heads: `POST /api/effects/group-dimmer/start` with
`{"group": "<heads>", "effect": "chase", "link": true}`. Once the look is a ripple or rows movement (a tilt,
sweep or circle), the lit head is always the one leaning furthest out, and the light rolls out from the
centre with the beams. The card shows "Linked to movement: group … · order … · phase …". In a build or a drop
the automatic layer does this by itself ("Automatic chase linked to movement"). `POST
/api/effects/group-dimmer/move-link` with `{"mib_enabled": false}` shows the difference: lit heads swing at
once.

**D9 fixture realism:** open a rig in the rig editor and select a fixture. Its details end with a line
such as "Dimmer curve: Linear · LED, instant". Make one profile a tungsten lamp:
`POST /api/fixtures/<profile id>/realism` with `{"lamp_type": "tungsten"}`. The line now reads "Dimmer
curve: Square law · Tungsten, rises in 200 ms, falls in 350 ms" (reload the rig to see it). Start a
**Chase** on a group that mixes those fixtures with LED pars, and open the 3D previs. Each LED step snaps
on and off, while each tungsten step glows up over a fifth of a second and fades out a little slower. In
the DMX monitor both kinds still step in one frame, and a dark tungsten step is byte 0. Set the grand
master to half: the tungsten fixtures' bytes drop to about a quarter (square law), and the LEDs drop to
half. `{"lamp_type": null}` puts the profile back.

**D8 strobe safety:** open the Dashboard. The "Strobe Safety" card reads **Strobe OFF · cap 10 Hz**.
Play a track with a drop: nothing strobes, and in the DMX monitor every shutter channel sits at its
open value. Now switch strobes on and let them run faster than the boot profile's 3 Hz:
`POST /api/effects/safety/profile` with `{"profile": "performance"}`, then
`POST /api/effects/strobe-safety` with `{"enabled": true}`. The card reads **Strobe ARMED**. On the
next drop it reads **STROBING** with a rate of at most 10 Hz for a second and a half (a look with a
musical strobe mode runs slower, on the beat): fixtures with a shutter or strobe
channel hold steady white and strobe on that channel (the DMX monitor shows one constant byte inside
the strobe range), and pars with no such channel flick their dimmers. Send `{"cap_hz": 4}` and the
next drop reads 4 Hz or less. Start a chase on a group, then press **Stop All FX**: the chase and the
automatic layer stop, the card returns to **Strobe OFF**, every shutter is open, and the look stays
lit.

**D7 layers and masters:** start a **Chase** on a group of LED pars that have no dimmer channel. Each
lit step is the full colour, and every other par is completely dark, with every colour byte at 0 in the
console's DMX monitor. Then set the group's level to half and the grand master to half:
`POST /api/effects/group-dimmer/mix` with `{"groups": {"<group>": 0.5}}`, then the grand master. The
chase glides down over a second and peaks at a quarter. The card's layer list shows "Group dimmer
effects · LTP: replaces below", the group chip at 50%, and "Grand master 50%". Then send
`{"layers": {"operator": {"mode": "htp"}}}`. The chase's black now shows the look underneath, and only
the peaks rise above it. `{"reset": true}` puts everything back.

**D6 phase lock:** on the Dashboard's "Group Dimmer Effect" card, start a **Chase** on a group of 5
fixtures (Speed 1 beat) with music playing. Nothing lights until the next "one" of the bar, then the
chase steps on every beat. Five steps do not fit a 4-beat bar, so the chase drifts against the bars,
and every 4 bars (a phrase) it starts again from the first fixture, exactly on the "one". The card
says "restarts on each phrase (4 bars)". Change the BPM (or tap a new tempo) mid-chase: the chase
speeds up or slows down smoothly and never jumps back or skips a fixture. With the automatic layer
on, its line on the card names the reset it is using too.

**D5 automatic:** play music with the engine in auto mode. Nothing has to be set: once the beat locks, the
top of the Dashboard's "Group Dimmer Effect" card shows what the show picked, such as "Auto: sine wave,
4 beats a cycle · group beams · order centre out", and the previs shows it on the moving heads while the
washes, pars and bars keep their own looks. A breakdown breathes slowly
across the rig, a verse or chorus pumps odd/even or chases on the beat, a build's chase speeds up as it
rises, and after a drop's first few seconds (which are the look's lift) the rig bumps on every
downbeat under a fast chase. Changes happen on bar lines, and the second chorus looks like the first.
Turn **Automatic dimmer effects** off to hand the intensity back to the looks.

**D4 wave:** on the Dashboard's "Group Dimmer Effect" card, set Effect to **Wave**, pick a group, Shape
**Sine**, Speed **4 beats**, and leave Phase spread at **360**. Press **Start wave**. With music playing,
a smooth swell rolls across the group in the listed order, one fixture after another, and each
fixture goes fully dark at the bottom of its cycle. Then try **Square** at 1 beat for a hard on/off on
the beat, **Pulse** with Duty 0.1 for short blips, Phase spread **0** to move the whole group together,
or **Bounce** to send the wave out and back. With no audio, tap **Tap** four times. If the card says
"cycles every 8 beats (flash limit)", the wave is too steep for the venue's flash-safety limit at this
tempo, and it has slowed itself by doubling instead.

**D3 chase:** on the Dashboard's "Group Dimmer Effect" card, set Effect to **Chase**, pick a group, a
Direction (Forward is a good start) and a Speed (1 beat), and press **Start chase**. With music
playing, one fixture at a time lights on each beat, in the order listed under "Chase steps", and every
other fixture in the group is fully black. Then try Width 2 for a pair of neighbours moving together,
Fade 0.5 for a smooth crossfade, Wings 2 to run in from both ends, or Bounce and Centre out. With no
audio, tap **Tap** four times and the chase follows your tempo. If the card says "steps every 1/2 beat
(flash limit)", the tempo is faster than the venue's flash-safety limit allows for that speed on this
many fixtures, and the chase has slowed itself by doubling instead.

**D2 in one line:** on the Dashboard's "Group Dimmer Effect" card, set Effect to **Odd / even**,
pick a Split, and press **Start odd/even**. With music playing, side A flashes on beats 1 and 3,
side B on beats 2 and 4, and the side not hitting is fully black. Above about 98 BPM the flash
limit makes the sides swap every second beat (A on 1, B on 3), and the card says so.

**D1 beat bump:**

Open the Dashboard and find the "Group Dimmer Effect" card. Pick a group, set a decay (180 ms is a
crisp bump), and press **Start beat bump**. With music playing, the group flashes to full on every
beat and falls to complete black before the next one. Turn on **Downbeat only** to get one hit per
bar.

The card lists the fixtures in the order the effect walks them. Change **Order** to reverse them,
sort them by position, or shuffle them; later chase effects will use this order.

With no audio, press **Tap** in time four or more times and the bump follows your tempo. If the
card says "every 2 beats (flash limit)", the song is faster than the venue's flash-safety limit
allows for every beat.

Open the 3D previs alongside: the group's beams and lens glow snap on with each hit and go fully
dark between hits. **Stop** hands the fixtures back to the look.
