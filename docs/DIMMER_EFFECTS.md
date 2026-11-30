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

## How to try it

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
