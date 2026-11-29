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
5. **No response** (next to Fail) is for a light that does not respond at all: wrong
   address, no DMX, no power. It marks that light as no response for the whole walk: its
   remaining steps are skipped and the walk moves on to the next light. You can add a note
   ("no DMX light on the unit"). No response is not a fail and not a skip: it is counted on
   its own everywhere. **Back** onto that step and another answer there takes it back, and
   the light's remaining steps are asked again.
6. At the end, a summary lists every step's answer and names the functions that failed.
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
   passed**, or **Pass all** if nothing is ticked. A light that does not respond at all gets
   **No response** beside its tick ("Save: 1 failed, 1 no response, the rest passed"): it is
   not lit or listed for any later step, and a step left with no light (its own strobe
   step) is passed over. A note typed with lights named goes with those lights. **Skip
   step** skips it for every light.
4. At the end, a table lists each light with its passes, failures and skips, and what failed,
   with notes. A light that did not respond reads **No response** (with the note), and its
   row offers **Find address** first, **Check DMX mode** second and **Re-walk this
   fixture**. Two buttons sit under it:
   - **Retry failed** walks again only the lights that failed, and only the steps they failed,
     in the same order as before. A light that passed is left out, and so is a light that did
     not respond (a step walked again will not light it: find its address, then re-walk it).
     A step the retry did not reach (because you pressed Stop) keeps its earlier failure.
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
  is lit; every light the walk holds goes back), even straight after Start or after Back from
  the summary: the walk's task has begun before either call returns, and one stopped before it
  could begin is released there, so the release never depends on the task having run;
- **two minutes pass with no answer**. Only Pass, Fail, No response, Skip, Back and Next count
  as answers.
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

No response is saved as the step's result `no_response`, on the step it was given on, with
its note. The light's later steps have no answer (any this walk had given them are dropped).
The record also says `no_response: true`, but everything reads it from the steps, so a
record saved before No response existed loads as it always did. **Re-walk this fixture**
clears it: the re-walk's first answer replaces the record. A no response walk taken before
the light was re-addressed or its mode changed is stale, by the same rule as any other walk:
shown, marked STALE, and not counted.

## The handoff summary and CSV

`GET /rigs/{rig}/function-walk/summary` lists every light in the rig in patch order. For each
one it gives the mode, when it was walked, and whether the patch is unchanged since then. It
gives every saved step's result and note, the counts, and the failures that still count.
Lights never walked are listed as well.

**Download CSV** (`/summary.csv`) has one row per light per step, with these columns:
Fixture, Group, Universe, Address, Mode, Walked at, Patch unchanged since walk, Step, Result,
Note. A light never walked gets one row that reads "not walked". A light that did not
respond has rows only for the steps it was asked, and its Result reads "no response". A cell that starts with `=`,
`+`, `-` or `@` gets a leading `'`, so a spreadsheet shows a note as text and never runs it as
a formula. The file is fetched with the operator's token, like every walk route.

The summary also gives, per light, `outcome` (no response, fail, pass, skipped, not walked;
in that order of precedence, so a light with a failed step that then did not respond is no
response), `no_response` (the step and note, or null), `stale` and `taken_on` (the universe,
address and mode id it was walked on), and for the rig `total`, `not_walked`, `stale`,
`failed_fixtures`, `no_response`, `no_response_fixtures` and `line` ("Walked X of Y, N
failed, M no response, K not walked", plus how many are stale; or "No function walk was done
on this rig."). A light that did not respond was walked, so it is in X; it is in M and never
in N, and its `failed` is empty.

### In the venue handoff pack

The [handoff pack](HANDOFF_PACK.md#function-walk) carries the walk: a FUNCTION WALK section
in README.txt (the line, then every failed, no response or stale light), `function-walk.md` (one line per
light), `function-walk.csv` (one row per light per step, console fixture ids, universes from
1, the patch it was walked on) and a Function walk section on the printable patch sheet. A
walk taken before the light was re-patched is shown and marked **STALE**, and does not count,
by the same rule readiness uses. The pack only reads the saved results. Next to **Download
handoff pack** the summary line shows with **Open function walk**.

Readiness has a **Function walk** check. It warns, naming the fixtures and the functions
that failed for the patch as it is now, and suggests checking that the DMX mode set on each
unit matches the mode in the patch, then walking it again. A light that did not respond is
named apart, in its own sentence ("did not respond at all ... no response"), with Find
address first, then the DMX cable and power, then the mode. With nothing walked, or nothing
failed and nothing silent, it is OK. A walk is optional, so this check never fails the rig.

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

## Find address

At a new venue a unit often sits at a different start address than the patch says, so it
stays dark through the walk. Next to **Check DMX mode**, on a failed step and on the summary,
the panel offers **Find address** for the light. On a light marked **No response** it comes
first, before Check DMX mode, in the panel and in its summary row. Nothing is lit until you press **Light the
first address**, and nothing in the patch changes until you confirm.

1. **The candidates.** Every start address where the light's channels (its present mode's
   footprint) fit without overlapping any other patched fixture and without passing channel
   512, most likely first. Each one comes with one plain reason:
   - **Off by one**: one above, then one below, the patched address;
   - **Digits swapped**: the patched address with its three digits in another order
     (123 to 132, 021 to 012), nearest first;
   - **Next to its twin**: straight after, or straight before, the light of the same type
     patched just before or just after it (a unit set as if it were its neighbour);
   - **Round number**: 1 (where units come from the factory), 101, 201 ... 501, then 100,
     200 ... 500;
   - **Other universe**: if you typed another universe, the patched address there first,
     then the same guesses there;
   - then every other free address, in order (the fixture's own universe, then the other).

   The address it already has is not a candidate on its own universe (the walk tried it).
   The light's own channels do not count as taken, so one above is still a candidate. The
   list uses the same overlap rule as the readiness addresses check and as the change
   itself, so a candidate is never refused for a collision. A light with no DMX mode cannot
   be looked for (how many channels it takes is unknown): set its mode first.
2. **Stepping.** The room goes dark (the show parked, as the walk does in dark mode) and the
   candidate's channels hold one steady look: the walk's **Intensity: full** (dimmer at the
   venue limit, white where it can be, shutter open, strobe at rest, pan and tilt at
   centre). Nothing moves, pulses or steps by itself; **Next** and **Back** are the only
   changes, and the old candidate goes dark before the new one lights. Every value goes
   through the output stage, so the grand master, blackout and the flash limiter apply:
   however fast Next is pressed, no slot flashes faster than the flash limit. The dialog
   shows the address ("1.002"), the channels lit ("1.002-008"), why it is a candidate, and
   how far down the list it is.
3. **That one lit** lets go of the light at once and answers a dry run: the address now and
   after, each footprint, and any collision. A light whose address is locked is refused
   here, with the reason; unlock it in the patch first.
4. **Change address** writes `universe` and `dmx_address` only, through the same write as
   readiness **Re-address** (`write_addresses`), and keeps one step of undo with a token.
   It is refused on a collision, on a locked address, and while a walk with the light has
   not been stopped (the dialog stops it first). No DMX is sent: the patch moves to where the
   unit already answers, so nothing changes on the unit.
5. **Undo** puts back exactly the address the change replaced, with the same rules as Check
   DMX mode: refused, with nothing put back, if the light was re-patched since (universe,
   address or mode) or another fix replaced the undo. A Check DMX mode token does not undo
   an address change, nor the other way round. Readiness **Undo** takes it back too, as it
   does for Re-address.
6. The light's earlier walk no longer counts (its patch changed), so the panel keeps a row
   for it ("now patched at 1.002") with **Undo** and **Re-walk this fixture**.

**Release.** As the walk: **Stop**, **That one lit**, closing the dialog, the dialog's socket
closing, `/test/stop` on the light, another test taking the lights (a walk, a setup check,
the walkthrough), and two minutes with no Next, Back or answer all let go of the light and
give the show back. A `/test/stop` straight after Start, or already queued ahead of it, still
lets go, as it does for the walk and for a setup check that has just lit a fixture. Reading where it is does not count as an answer. Start refuses, as the
walk does, while blackout is on or the grand master or venue limit is at zero.

**What it cannot see.** A candidate that does not line up with the lost unit's start puts
some of the look's bytes on the unit's other channels. The look's only high bytes are
dimmer, colour and shutter-open, so a unit whose strobe sits where the look has one could
strobe on its own clock, which no limiter can see. You are there watching it; press Next or
Stop. A light sitting on top of another patched fixture's channels is not found (those
addresses are not tried): re-address the other fixture first, or check its address on the
unit.

## From the 3D view

At a new venue you look at the light, not at a list. In the 3D preview of a saved rig
(`/rigs/{id}/visualizer`, or the live view while a patched rig is on), **click or tap a
fixture** to open its card. It shows the name, the model and type, `universe.address`, the
mode, and the latest walk in plain words: passed, failed, no response, not walked, walked
with every step skipped, or stale (re-addressed or re-moded since the walk, walk it again).
It is read from the same summary the handoff pack and readiness use
(`GET /function-walk/summary`), when the view opens and again whenever a card opens. Nothing
polls. Until the summary has been read the card says "reading…", or "could not be read" if
the read failed, and offers no fix.

The card's buttons open what already exists. Nothing new is sent:

| Button | Shown when | Opens |
|---|---|---|
| **Identify** | always | The fixture test's identify (`POST /rigs/{id}/fixtures/{fid}/test`, `test_type=identify`), the same request the fixture test panel sends. It gives 3 s of white on that light, at the venue intensity limit, and then hands the light back to the show, through the same DMX controller and output stage as the flash-and-tap flash, and well inside that flash's 90 s limit. It follows the walk's safety rules (below). If the box refuses, its reason is shown on the card. |
| **Walk this fixture** | always | This walk panel, on that light. Press Start to light it. |
| **Find address** | failed or no response | The Find address dialog on that light. |
| **Check DMX mode** | failed | The Check DMX mode dialog on that light. |

**Identify follows the walk's output-safety rules.** This covers the card's Identify, the
fixture test panel's tests (Identify, Colors, Movement, Full) and Test all. The box refuses
them (409, in plain words) for the same reasons it refuses a walk, through the same check
(`setup_check.output_block_reason`): blackout is on, the grand master is at zero, the watchdog
has faded the rig to black (that check now covers the walk, Find address and the setup checks
too), or the light is a strobe held off. It also refuses while another test path holds the
output: a walk, Find address, a setup check or Identify Lights (`output_holder_reason`). Those
take the wire from each other. Identify does not, because it is a quick look and must not end a
setup step someone is in the middle of. Check DMX mode holds no output, so it does not block.
A second Identify on the same light replaces the first and restarts its 3 s, as a second walk
replaces the first. However the hold ends (done, `/test/stop`, an error, or a blackout pressed
during it), the light goes back to the show, as a walked light does with the show left on
(backlog #46). The hold checks again every 0.1 s, so blackout does not just
darken the wire (the latch does that at once). It ends the Identify, and releasing the
blackout inside the 3 s does not bring the white back. The fixture test panel and the card
both show the refusal. Where the UI already knows the blackout, the button is off and says
why, with no extra polling. The panel reads it from the Blackout control's own poll
(`dmxStore.isBlackout`). The card reads the 3D view's output feed. The box still refuses on
its own for what the UI cannot see (the watchdog, another test holding the output).

**Identify lights no brighter than the walk, and hands the light back as the walk does
(backlog #46).** The same tests and Test all light the dimmer and colour at the walk's level,
the venue intensity limit as a byte (`rig_identify._venue_intensity_cap`). The colour cycle
and movement levels are scaled to it. The shutter and strobe stay at their open values. A
limit of zero refuses the test, with the walk's words. A test takes its light's slots off the
show through the walk's own `ShowOverlay`, which all the service's tests share, so the show
keeps running around it and cannot paint over it. However the test ends, the slots go back by
the walk's rule: what the show was sending before, zero only on a universe made for the test.
Never the test's white. Everything that parks the show stops the fixture tests first
(`setup_check.stop_fixture_tests`): the walk's start and each light it takes, a setup check,
Find address and Identify Lights. So none of them parks the room with an Identify's white in
it and puts that white back when it finishes. A walk started during or right after an
Identify hands back the show, not white.
Tests cover the setup check, Find address and Identify Lights too, with the Identify on the same light or another (`test_fixture_test_park_order.py`, backlog #47).

A stale walk offers only Walk this fixture: its old answer no longer counts, so walk it again
before fixing anything. After any of these closes, the rig and the walk are read again, so
the card and the overlay show the new address, mode and result. Escape, the close button,
or a click on empty space in the view closes the card. Escape is left to a dialog while one
is open on top. Dragging to turn the camera does not count as a click. In **Move fixtures**
mode a click is the drag layer's, so no card opens. The demo rig has no walks: its card
only describes the light.

**Walk status** (a toggle in the view's toolbar, off by default, saved rigs only) draws a
see-through shell round each housing in the colour of its walk: green passed, red failed,
amber no response, grey not walked (and all skipped), dim grey stale. A legend sits in the
corner. The shells are one instanced mesh with a per-instance colour and one unlit material,
mounted only while the toggle is on. The fixtures' own materials, lenses and beams are not
touched, so the beams still show only what the console sends, and toggling sends nothing.

Opening a card or toggling the overlay sends no DMX. A click is tested in plain arithmetic
against one point per fixture (`previs/fixturePick.ts`); the fixtures have no pointer
handlers to raycast on every move. Code: `FixtureActions3d.tsx`, `FixtureCard3d.tsx`, and
in `previs/`: `walkTint.ts`, `WalkStatusMarkers.tsx`, `FixturePicker.tsx`,
`fixtureCardStore.ts` and `useWalkStatuses.ts`.

## API

All routes are under `/api` and need an operator token.

| Method | Path | |
| --- | --- | --- |
| POST | `/rigs/{rig}/function-walk/start` | `{fixture_id}` or `{fixture_ids}` or `{group}` or `{whole_rig: true}`, plus `others: "dark" \| "current"`, `order: "fixture" (default) \| "step"`, `retry_failed?: true` (only failed steps of fixtures with a failure that still counts, within the selection or the whole rig) |
| GET | `/rigs/{rig}/function-walk` | the current step, progress and results so far (not an answer); a step walk adds `stage` with the lit fixtures |
| POST | `/rigs/{rig}/function-walk/mark` | `{result: "pass" \| "fail" \| "skip" \| "no_response", note?, walk_id?, fixtures?: [{fixture_id, result, note?}]}`: `result` for every light in the step except those listed; a listed light not lit in the step is refused (422). `no_response`: that light's later steps are not lit or asked (the state's `no_response_fixtures`, and each result's `no_response`) |
| POST | `/rigs/{rig}/function-walk/back`, `/next` | move without answering |
| POST | `/rigs/{rig}/function-walk/stop` | always safe; returns the stopped walk's summary |
| GET | `/rigs/{rig}/function-walk/results` | each fixture's last saved walk, whether it still counts, and `no_response` (for the patch as it is now) |
| GET | `/rigs/{rig}/function-walk/summary` | every fixture in patch order, per step, with notes |
| GET | `/rigs/{rig}/function-walk/summary.csv` | the same as CSV, one row per fixture per step |
| GET | `/rigs/{rig}/function-walk/mode-check/{fixture}` | Check DMX mode: `current`, `failed`, `next_fixture`, `candidates` (each `name`, `channel_count`, `likelihood`, `reason`, `evidence`, `collides`, `collisions`, `footprint`), `message`; reads only |
| POST | `/rigs/{rig}/function-walk/mode-check/{fixture}/apply?dry_run=` | `{mode_id}`: `before`, `after` (mode and footprint), `collisions`, `refused`, `walk_goes_stale`, `undo: {token}`. Dry run writes nothing; otherwise 409 on a collision or a running walk with the light, 422 for a mode not of its profile or the current one |
| POST | `/rigs/{rig}/function-walk/mode-check/undo` | `{undo_token}`: puts the mode back; 409 with nothing changed if the token is no longer the rig's undo or the light was re-patched since |
| POST | `/rigs/{rig}/function-walk/address-find/start` | `{fixture_id, other_universe?}` (universe counted from 0): Find address; lights the first candidate, the room dark. 409 on blackout, a zero master or venue limit, a light with no mode, or no free address |
| GET | `/rigs/{rig}/function-walk/address-find` | `find`: `find_id`, `status`, `released_reason`, `holding`, `patched`, `index`, `count`, `likely_count`, `candidate` (`universe`, `dmx_address`, `address_label`, `footprint`, `kind`, `likely`, `reason`), `chosen`, `idle_seconds_left`; plus `output_blocked_reason`. Not an answer |
| POST | `/rigs/{rig}/function-walk/address-find/next`, `/back` | `{find_id?}`: the next or previous candidate (stays at the ends); 409 once let go |
| POST | `/rigs/{rig}/function-walk/address-find/stop` | always safe; `stopped` |
| POST | `/rigs/{rig}/function-walk/address-find/lit` | `{find_id?}`: "That one lit"; lets go and answers `plan` (a dry run, as below) |
| POST | `/rigs/{rig}/function-walk/address-find/{fixture}/apply?dry_run=` | `{universe, dmx_address}`: `before`, `after` (address and footprint), `collisions`, `refused`, `locked`, `walk_goes_stale`, `undo: {token}`. Dry run writes nothing; otherwise 409 on a collision, a locked address or a walk with the light not stopped, 422 for the address it already has |
| POST | `/rigs/{rig}/function-walk/address-find/undo` | `{undo_token}`: puts the address back; 409 with nothing changed if the token is no longer the rig's undo (or is a mode change's) or the light was re-patched since |
| WS | `/ws/function-walk/{rig}?walk_id=&token=` | liveness: closing it stops the walk |
| WS | `/ws/function-walk/{rig}/address-find?find_id=&token=` | liveness: closing it lets go of the Find address light (only the session it names) |

Code: `backend/app/services/fixture_test/function_walk.py` (steps, runner, release),
`backend/app/services/fixture_test/walk_report.py` (the summary, CSV and handoff words),
`backend/app/services/fixture_test/walk_mode_fix.py` (Check DMX mode ranking and plan),
`backend/app/services/fixture_test/walk_address_find.py` (Find address candidates, plan and hold),
`frontend/src/components/rig/ModeCheckDialog.tsx`, `frontend/src/components/rig/AddressFindDialog.tsx`,
`backend/app/api/endpoints/function_walk.py`, `backend/app/services/rig/readiness.py`
(`check_function_walk`), `frontend/src/components/rig/FunctionWalkPanel.tsx`.
Tests: `backend/tests/integration/test_function_walk.py`,
`backend/tests/integration/test_walk_mode_fix.py`,
`backend/tests/integration/test_walk_address_find.py`,
`frontend/src/__tests__/functionWalkPanel.test.tsx`, `frontend/src/__tests__/AddressFindDialog.test.tsx`.
