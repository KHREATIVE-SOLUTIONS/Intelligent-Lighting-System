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
- the old `/test/stop` route is called for that fixture;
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

Readiness has a **Function walk** check. It warns, naming the fixtures and the functions
that failed for the patch as it is now, and suggests checking that the DMX mode set on each
unit matches the mode in the patch, then walking it again. With nothing walked, or nothing
failed, it is OK. A walk is optional, so this check never fails the rig.

## API

All routes are under `/api` and need an operator token.

| Method | Path | |
| --- | --- | --- |
| POST | `/rigs/{rig}/function-walk/start` | `{fixture_id}` or `{fixture_ids}` or `{group}`, plus `others: "dark" \| "current"` |
| GET | `/rigs/{rig}/function-walk` | the current step, progress and results so far (not an answer) |
| POST | `/rigs/{rig}/function-walk/mark` | `{result: "pass" \| "fail" \| "skip", note?, walk_id?}`, then the next step |
| POST | `/rigs/{rig}/function-walk/back`, `/next` | move without answering |
| POST | `/rigs/{rig}/function-walk/stop` | always safe; returns the stopped walk's summary |
| GET | `/rigs/{rig}/function-walk/results` | each fixture's last saved walk, and whether it still counts |
| WS | `/ws/function-walk/{rig}?walk_id=&token=` | liveness: closing it stops the walk |

Code: `backend/app/services/fixture_test/function_walk.py` (steps, runner, release),
`backend/app/api/endpoints/function_walk.py`, `backend/app/services/rig/readiness.py`
(`check_function_walk`), `frontend/src/components/rig/FunctionWalkPanel.tsx`.
Tests: `backend/tests/integration/test_function_walk.py`,
`frontend/src/__tests__/functionWalkPanel.test.tsx`.
