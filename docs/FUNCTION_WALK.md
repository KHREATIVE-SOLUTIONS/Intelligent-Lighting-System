# Fixture function walk

Flash and the setup checks tell you a fixture is the light at that address. The function walk
tells you its **patched DMX mode matches the mode the unit is really set to**. A spot patched
in 16-channel mode while the unit sits in 12-channel mode still lights, but its "red" is
someone else's tilt. The walk steps through every function the patched mode has, one at a
time, and you say whether the light did what the panel says it should.

## Using it

1. Open the rig in the Rig Builder. In the DMX Patch table, press **Walk** (the walking
   figure) beside **Check** on a fixture. The setup checklist on the dashboard links here too
   ("Function walk" on the Venue rig step). The link is optional and never holds back "Ready
   for the show".
2. Choose **This light only**, or **Every light in &lt;group&gt;** when the fixture is in a
   group. The lights in a group are walked one after another, in patch order.
3. Choose what **the other lights** do:
   - **Dark (show paused)**: the show is parked and the room is dark apart from the walked
     fixture. This is the easiest way to see one beam.
   - **Leave as they are**: the show carries on everywhere else, and only the walked fixture
     is taken over.
4. **Start walk**. Each step names a function and says what you should see, in plain words
   (for example "The beam turns red."). Press **Pass**, **Fail** or **Skip**. You can add an
   optional note, such as "came up green". **Back** returns to the previous step, including
   the previous fixture in a group.
5. At the end, a summary lists every step's answer and names the functions that failed.
   **Stop** ends the walk at any point and shows what was answered so far.

## Walking a group or the whole rig

At a new venue you want to check forty units, not one. Above the DMX Patch table there are
**Walk group** and **Walk whole rig** buttons. The setup checklist's Function walk entry has
the same two buttons, and they open the Rig Builder with the walk ready to start.

1. For a group, pick the group. Then choose **how to walk them**:
   - **All together, step by step** (the default here). Each step is lit on every light that
     has it, at once: all of them at full, all at low, then each colour, each wheel slot, the
     shutter, the strobe, pan, tilt, each gobo, zoom and focus. Lights go in patch order.
   - **One light at a time**: every step of the first light, then the next, as above.
2. In a step-by-step walk, the panel lists the lights lit for this step. A light whose mode
   does not have the step is not lit for it and not listed (a dimmer-only par sits out the
   colour steps; washes sit out the pan sweep). Steps are matched by name too: "Colour wheel:
   Red" on one model and "Colour wheel: Blue" on another are separate steps, each with one
   plain instruction.
3. Watch the rig. **Tick each light that did not do it**, then press **Save: N failed, the rest
   passed**, or **Pass all** if nothing is ticked. A note typed with lights ticked goes with
   those lights. **Skip step** skips it for every light.
4. At the end, a table lists each light with its passes, failures and skips, and what failed,
   with notes. Two buttons sit under it:
   - **Retry failed** walks again only the lights that failed, and only the steps they failed,
     in the same order as before. A light that passed is left out. A step the retry did not
     reach (because you pressed Stop) keeps its earlier failure.
   - **Download CSV**: the whole rig's results for the venue handoff (see below).

The Walk button on a single light still opens that light's walk. "Every light in &lt;group&gt;"
there defaults to one light at a time, and you can switch it to step by step.

### How many lights are lit at once

There is no cap. Every light still goes through the output stage. The grand master and
blackout apply to all of them alike, and none goes brighter than the venue's audience
intensity cap. The output stage has no power or load budget that a cap would protect, so
the venue's own circuits are the only limit on brightness. The flash limiter holds the rig as
a whole, as well as each slot and each fixture. All lights in a step share one clock, so a
sweep or the slow pulse rises in the same frame everywhere, and the room sees one flash per
pulse, not one per light.

The exception is a fixture's **own strobe** (a constant byte, flashing on the unit's internal
clock). The limiter cannot see it, and no two units keep the same time, so twenty of them
at 1 Hz could flash the room far faster than the limit. That step is therefore lit **on one
fixture at a time**, even in a step-by-step walk ("Strobe: Wash 3"). The slow software pulse
used for unrated strobes runs on all of them together, because the limiter can see it.

## The steps

Steps come from the fixture profile and the **patched mode**. A function the mode does not
have is not a step.

| Step | When | What it holds |
| --- | --- | --- |
| Intensity: full / low | always (dimmer, or colour emitters on a fixture without one) | full, then about a quarter |
| Colour: Red, Green, Blue, White, Amber, Lime, UV | each emitter the mode has (red, green and blue made with the CMY flags on a CMY fixture) | that emitter alone |
| Colour wheel: &lt;slot&gt; | a colour wheel with named slots (first 8; rotation and scroll ranges are not slots) | the middle of the slot |
| Colour wheel | a wheel whose profile names no slots | a few positions, about 2.5 s each |
| Shutter | a shutter channel | closes and opens every 2 s when the profile names a closed range, otherwise held open |
| Strobe | a strobe channel, or a shutter with a strobe range | see below |
| Pan sweep / Tilt sweep | pan, tilt | a slow swing either side of centre (±32 / ±24 coarse steps, 10 s each way and back) |
| Gobo: &lt;name&gt; (and Gobo 2) | gobo wheels with named gobos (first 8) | that gobo; unnamed wheels cycle |
| Zoom / Focus | zoom, focus | a slow sweep across the whole range (8 s) |

Moving heads rest at the middle of pan and tilt in every step, never at the DMX 0 end stop.
Shutter and strobe channels rest at their open or idle value unless their own step is
running.

## Safety

- Every value goes into the universe buffers and **through the output stage**. The grand
  master, the blackout latch and the flash limiter apply to the walk as they do to the show.
  A walk will not start while blackout is latched or the grand master is at zero, and it
  says why.
- The brightest the walk lights a fixture is the venue's audience intensity cap.
- The **strobe step never exceeds the flash limit**. The limiter cannot see a fixture's own
  strobe, because a constant byte on a strobe channel makes the unit flash with no change in
  the DMX. So the walk uses the fixture's own strobe only when the profile gives its rate in
  Hz (for example "Strobe 1Hz-20Hz") and the slowest rate is at or under both the flash limit
  and 2 Hz. In every other case it pulses the intensity at no more than 1 Hz (and no more than
  the limit), which the limiter can see. That pulse checks the light, not the strobe channel,
  and the step says so.
  With strobes switched off for the venue, or a flash limit of zero, the strobe step is left
  out and the summary says why.

## The light always goes back

The walk lets go of the fixture, and the show gets it back, when:

- you press **Stop** or close the panel, or the walk reaches its end;
- the browser tab goes away (pagehide), or the panel's websocket (`/ws/function-walk/{rig}`)
  closes because the connection dropped;
- the old `/test/stop` route is called for that fixture (in a group step, for any light that
  is lit; every light the walk holds goes back);
- **two minutes pass with no answer**. Only Pass, Fail, Skip, Back and Next count as answers.
  The panel's background status reads do not, so a tab left open does not hold a light.

In dark mode the show's own levels come back exactly as they were. In "leave as they are"
mode, the fixture's own slots are put back too. Only one walk, setup-check hold or
flash-and-tap walkthrough holds the lights at a time: starting one ends the others.

## Results and readiness

Each answer is saved straight away on the rig (`rigs.function_walks`, migration 012), one
record per fixture: when it was walked, each step's result and note, and the universe,
address and mode the walk was about. A new walk of the fixture replaces its last one.
Re-addressing the fixture or changing its mode retires the record: it no longer counts.
A group walk saves one record per light, with the same stamp, so readiness reads it the same
way. A retry's answers are laid over the earlier ones, so the record is still the whole walk.

## The handoff summary and CSV

`GET /rigs/{rig}/function-walk/summary` lists every light in the rig in patch order. For each
one it gives the mode, when it was walked, and whether the patch is unchanged since then. It
gives every saved step's result and note, the counts, and the failures that still count.
Lights never walked are listed as well.

**Download CSV** (`/summary.csv`) has one row per light per step, with these columns:
Fixture, Group, Universe, Address, Mode, Walked at, Patch unchanged since walk, Step, Result,
Note. A light never walked gets one row that reads "not walked". A cell that starts with `=`,
`+`, `-` or `@` gets a leading `'`, so a spreadsheet shows a note as text and never runs it as
a formula. The file is fetched with the operator's token, like every walk route.

The summary also gives, per light, `outcome` (pass, fail, skipped, not walked), `stale` and
`taken_on` (the universe, address and mode id it was walked on), and for the rig `total`,
`not_walked`, `stale`, `failed_fixtures` and `line` ("Walked X of Y, N failed, M not walked",
plus how many are stale; or "No function walk was done on this rig.").

### In the venue handoff pack

The [handoff pack](HANDOFF_PACK.md#function-walk) carries the walk: a FUNCTION WALK section
in README.txt (the line, then every failed or stale light), `function-walk.md` (one line per
light), `function-walk.csv` (one row per light per step, console fixture ids, universes from
1, the patch it was walked on) and a Function walk section on the printable patch sheet. A
walk taken before the light was re-patched is shown and marked **STALE**, and does not count,
by the same rule readiness uses. The pack only reads the saved results. Next to **Download
handoff pack** the summary line shows with **Open function walk**.

Readiness has a **Function walk** check. It warns, naming the fixtures and the functions
that failed for the patch as it is now, and suggests checking that the DMX mode set on each
unit matches the mode in the patch, then walking it again. With nothing walked, or nothing
failed, it is OK. A walk is optional, so this check never fails the rig.

## Check DMX mode

A failed step most often means the unit is set to a different DMX mode than the patch. As
soon as a light has a failed step (during the walk, step by step or one light at a time, and
on the summary) the panel offers **Check DMX mode** for it. Nothing is changed until you
confirm.

1. **The list.** The light's profile's other modes, most likely first. Each one gets one
   plain reason, with **Likely**, **Possible** or **Unlikely**. The evidence, strongest first:
   - the failed function's channel sits elsewhere in that mode ("Colour failed, and in this
     mode the red channel is channel 3, not 2");
   - the patched footprint runs into the next fixture and this mode's fits;
   - the mode has no channel for the failed function at all;
   - its channel count fills the gap to the next fixture exactly;
   - its channel count differs, so every later channel shifts.

   A mode whose footprint would overlap another fixture or run past channel 512 is listed
   last and marked **Would collide**, whatever else it explains. A profile with only one mode
   says so: the mode is not the cause, so check the address and the DMX line. With no failure
   on record for the patch as it is now, the modes are ranked by footprint only.
2. **Review change** answers a dry run: the mode now and after, each footprint
   ("1.001-007" to "1.001-008"), and every address collision the new footprint would make. A
   change that would collide is refused, with the reason, and **Change mode** stays off.
   Re-address first, or pick another mode. An overlap that is already there (the fixture
   before runs into this one) counts too, so every mode is refused until it is re-addressed.
3. **Change mode** writes `mode_id` only, through the same write as readiness **Set modes**
   (`write_modes`), and keeps one step of undo with a token. A walk that includes the light
   and has not been stopped (running, or finished but still able to step Back) is stopped
   first; the box refuses the change while it holds one. No DMX is sent: only the patch
   changes, so set the same mode on the unit itself.
4. **Undo** puts back exactly the mode the change replaced. It is refused, with nothing put
   back, if the light has been re-patched since (universe, address or mode) or another fix
   has replaced the undo. Readiness **Undo** takes it back too, as it does for Set modes.
5. The light's earlier walk no longer counts (its patch changed; the existing rule), so
   readiness stops warning about it and **Retry failed** leaves it out. The panel keeps a
   row for it ("now patched in 8ch") with **Undo** and **Re-walk this fixture**, after the
   dialog is closed too. Re-walk walks it again in full; from then on its answers, and any
   new failure, count as usual. Undo makes the earlier walk count again.

## API

All routes are under `/api` and need an operator token.

| Method | Path | |
| --- | --- | --- |
| POST | `/rigs/{rig}/function-walk/start` | `{fixture_id}` or `{fixture_ids}` or `{group}` or `{whole_rig: true}`, plus `others: "dark" \| "current"`, `order: "fixture" (default) \| "step"`, `retry_failed?: true` (only failed steps of fixtures with a failure that still counts, within the selection or the whole rig) |
| GET | `/rigs/{rig}/function-walk` | the current step, progress and results so far (not an answer); a step walk adds `stage` with the lit fixtures |
| POST | `/rigs/{rig}/function-walk/mark` | `{result: "pass" \| "fail" \| "skip", note?, walk_id?, fixtures?: [{fixture_id, result, note?}]}`: `result` for every light in the step except those listed; a listed light not lit in the step is refused (422) |
| POST | `/rigs/{rig}/function-walk/back`, `/next` | move without answering |
| POST | `/rigs/{rig}/function-walk/stop` | always safe; returns the stopped walk's summary |
| GET | `/rigs/{rig}/function-walk/results` | each fixture's last saved walk, and whether it still counts |
| GET | `/rigs/{rig}/function-walk/summary` | every fixture in patch order, per step, with notes |
| GET | `/rigs/{rig}/function-walk/summary.csv` | the same as CSV, one row per fixture per step |
| GET | `/rigs/{rig}/function-walk/mode-check/{fixture}` | Check DMX mode: `current`, `failed`, `next_fixture`, `candidates` (each `name`, `channel_count`, `likelihood`, `reason`, `evidence`, `collides`, `collisions`, `footprint`), `message`; reads only |
| POST | `/rigs/{rig}/function-walk/mode-check/{fixture}/apply?dry_run=` | `{mode_id}`: `before`, `after` (mode and footprint), `collisions`, `refused`, `walk_goes_stale`, `undo: {token}`. Dry run writes nothing; otherwise 409 on a collision or a running walk with the light, 422 for a mode not of its profile or the current one |
| POST | `/rigs/{rig}/function-walk/mode-check/undo` | `{undo_token}`: puts the mode back; 409 with nothing changed if the token is no longer the rig's undo or the light was re-patched since |
| WS | `/ws/function-walk/{rig}?walk_id=&token=` | liveness: closing it stops the walk |

Code: `backend/app/services/fixture_test/function_walk.py` (steps, runner, release),
`backend/app/services/fixture_test/walk_report.py` (the summary, CSV and handoff words),
`backend/app/services/fixture_test/walk_mode_fix.py` (Check DMX mode ranking and plan),
`frontend/src/components/rig/ModeCheckDialog.tsx`,
`backend/app/api/endpoints/function_walk.py`, `backend/app/services/rig/readiness.py`
(`check_function_walk`), `frontend/src/components/rig/FunctionWalkPanel.tsx`.
Tests: `backend/tests/integration/test_function_walk.py`,
`backend/tests/integration/test_walk_mode_fix.py`,
`frontend/src/__tests__/functionWalkPanel.test.tsx`.
