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
  - The first step starts on the first whole beat after Start, and the group is black until then.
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
  flip the step length back and forth. One exception: when the tempo jumps up past a limit, the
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

## How to try it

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
