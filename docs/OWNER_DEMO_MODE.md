# Owner demo mode

A full-window view of the rig moving to the music, for showing a venue owner
on a laptop. No editing panels, just the 3D room and a small overlay.

## Open it

1. Start the backend and the frontend as usual and log in.
2. Pick **Demo mode** in the main navigation, or go to `/demo`. It draws the same rig the
   3D visualizer opens with.

The overlay in the top left shows the rig and venue name, the section the
show is in (Intro, Build, Drop and so on), the BPM and the input level.

## Keys and buttons

| Key / button      | What it does                                                    |
|-------------------|-----------------------------------------------------------------|
| **F**             | Fullscreen on and off (also the Fullscreen button, top right). |
| **Esc**           | Leaves fullscreen first; pressed again, leaves demo mode.      |
| **Exit**          | Back to the page you came from (the dashboard if none).        |

## Auto-hide controls

While the camera tour runs, leave the pointer and keys alone for 4 seconds
and the overlay and the Fullscreen/Exit buttons fade down to 15% (600 ms
ease), so the rig is unobstructed (on Movers close the overlay otherwise
sits over a head). Move the pointer, touch the screen, press a key, or tab
into a control and they come back at once. They never fade with **Camera
tour** off. They only fade: every control stays in place and reachable from
the keyboard. With the system's reduced-motion setting on, they switch
without the ease.

Switch **Auto-hide controls** off to keep them up. The choice is remembered
in the browser (`localStorage` key `ownerDemo.autoHideControls`, default on).
The fade is written straight onto the two boxes by `IdleFade.tsx`, not React
state, so it re-renders nothing, the 3D view included. A clip recording's REC
dot and time left (not on this branch yet) must mount beside those two boxes,
not inside them, to stay fully visible.

Tests: "Owner demo: auto-hide controls" in `src/__tests__/OwnerDemoPage.test.tsx`
(fake timers). Written without being run (the session could not run shell
commands). Run `cd frontend; npx vitest run OwnerDemo` and `npx tsc --noEmit -p .`.

## Play demo track

No DJ plugged in yet? Switch on **Play demo track**. The backend plays a
built-in 128 BPM track (intro, build, drop) through the same analysis the
live input uses, so the lights behave exactly as they would with real music.
The switch label shows which part of the track is playing.

Switch it off, or leave demo mode, and the analysis goes back to the live
input device. Nothing extra is sent to the lights: the engine reacts to the
demo track the way it reacts to a live feed. (API: `GET /api/audio/demo/status`,
`POST /api/audio/demo/start`, `POST /api/audio/demo/stop`.)

## Camera tour

**Camera tour** is on by default. The camera moves slowly between five
views of the rig (front of house, close on the moving heads, side, DJ
booth, overhead), about 12 seconds on each, with a gentle orbit.

Drag or zoom the view yourself and the tour pauses. Leave it alone for
10 seconds and it picks up again from where you left the camera. Switch
**Camera tour** off to keep the camera where you put it.

### The views in a room

A rig with a room shell (the LIV Miami demo rig has one: dome, balcony,
DJ booth, rear stage, LED walls), shown with the venue on, gets views
placed in that room. The camera stays at least 35 cm clear of every wall,
the floor, the ceiling or dome, the booth, the risers and the balcony, and
nothing solid stands between it and what it looks at. It never stands over
or under the balcony at any height, so the soffit or the deck never fills
the frame.

| View | Where the camera is | What it looks at |
| --- | --- | --- |
| Front of house | Over the crowd, 1.5 m downstage of the movers (at least 8 m from the booth, a metre clear of the wall) | The booth front, at half the trim height, so the rows over the floor are in the top of the frame |
| Movers close | 2 m under the movers' trim, 5 m to the left of their middle on the plan (between the rows; about 5.4 m from the middle of the heads) | A metre under the middle of the heads, about 11 degrees up: the nearest heads in the top corners, the rows running in towards the middle, their beams hanging down through the bottom half |
| Side | 2 m under the trim, towards the wall to the booth's right | The middle of the rig at half the trim: floor and truss both in frame |
| DJ booth | Just behind the DJ and to their right, 2.4 m over the booth floor (smaller sway) | Out over the room nearly level, so the rows are in frame |
| Overhead | Just under the ceiling or dome, out from the middle by 0.8 of the height (smaller sway) | The floor under the rig, about 50 degrees down |

In a room the tour runs front of house, side, DJ booth, overhead, movers
close, then back to front of house (see Lap check below). The camera keeps
a metre clear of every truss on its way from one view to the next; where the
straight way is not clear, it goes round.

Where a room view can't fit, the camera moves up or down a little, then
closer to its target, until it does. Failing that, the tour uses the
fixture-based view for that slot. A rig with no room shell, or one shown
with the venue hidden, keeps the fixture-based views: those are worked out
from where the fixtures hang, so they can sit outside walls the view
doesn't draw. The view currently on screen is written on the 3D canvas as
`data-tour-view`.

The maths is in `frontend/src/components/demo/tourViews.ts` and
`roomForTour.ts`, tested in `src/__tests__/roomTourViews.test.ts` with a
LIV-shaped room.

**Screen check:** the first stills were reviewed by eye and the views
changed (see Still review below). The changed views were then shot with the
demo track playing (see On-screen check below).

## Showcase looks

**Showcase looks** steps through the looks in the look library (the same
looks the autopilot picks from), one after another, so the owner sees the
range of the system without anyone touching it. Each look runs for 8 bars at
the detected BPM (15 s at 128 BPM), or 16 s while there is no BPM. The overlay
shows the name of the look on now.

- It comes on by itself when **Play demo track** starts and goes off when the
  track stops. In between you can switch it either way.
- It stops when you switch it off, when the demo track stops, or when you
  leave demo mode, and the look that was running before it began comes back.
- Choosing a look is only choosing a look: the live renderer runs it exactly
  as if the library had picked it. It switches no output on (no DMX, Art-Net
  or sACN), changes no mode, and does not touch the auto mode or the layers.
- Each look is held on the backend for a little over two steps. If the laptop
  closes or the tab dies mid-showcase, the hold lapses by itself (never more
  than 10 minutes) and the autopilot takes over again.

API: `GET /api/effects/looks` lists the library and the look running now;
`POST /api/effects/look` with `{"name": "<look>", "seconds": 35}` holds a look,
and with `{"name": null}` releases the hold and puts back the look from before.
Both need an operator login when auth is on.

## Performance

The overlay's readings update four times a second. Only the small readings
box re-renders on a tick; the 3D view is memoized and is not re-rendered by
the overlay (a test counts visualizer renders across ticks).

## Tips

- Turn the laptop's sleep and screen saver off before a long demo.
- If the BPM shows `—`, no audio is reaching the analysis: check the input
  device, or use **Play demo track**.


## Screen check (Nov 28 2026, ~6:50 PM ET)

- How: a scratch backend on port 8100 (no auth, scratch database, DMX output off, Art-Net only to 127.0.0.1:16454) and Vite on port 5190, then headless Chrome at 1920x1080 on http://127.0.0.1:5190/demo. The LIV Miami approximate rig is the default demo rig, so an empty database shows it.
- Dev-only pin: in a dev build, ?tourView=<id> holds the camera on one view with no orbit (ids: front-of-house, movers-close, side, dj-booth, overhead). Production builds ignore it.
- Result: /demo renders the LIV room (side walls, truss, crowd, stage/booth) with the overlay top left (rig name, section and BPM, Camera tour, Play demo track, Showcase looks) and Fullscreen/Exit top right; the overlay does not cover the room. With no audio input and no demo track the rig sits in Breakdown and the beams are dark, so a demo should start with Play demo track on.
- Stills of all five pinned views were taken (each a different, non-empty frame by file size); they are reviewed below.

## Still review (Nov 28 2026)

The six stills from the screen check (`.grok-team-shots/`, LIV Miami
approximate rig, 1920x1080, no audio so the beams are dark) were looked at
one by one for framing. Each fix is locked in by a test in
`src/__tests__/roomTourViews.test.ts`, which also gained `frameOf`, a pure
helper that says where a point lands on a 50 degree 16:9 screen.

| Still | What it showed | What changed |
| --- | --- | --- |
| front-of-house | Camera at the far wall *under the balcony*: the balcony's edge and soffit cut a dark band across the middle of the frame, and the booth was a speck 24 m away. | No camera stands over or under the balcony at any height. Front of house now stands 1.5 m downstage of the movers (z about 9 in LIV, over the open floor, about 21 m from the booth) and looks at half the trim height, so the booth is in the middle and the rows over the floor fill the top. |
| movers-close | Camera level with the truss (6.8 m, chords at 6.7 m) from the back: the nearest truss lay across the top third, the rows edge on, the booth and LED walls the main subject. | Camera 2 m under the trim, 1.5 m off the left end of the rows and a little upstage, looking along the rows at the middle of the movers. The movers' middle is centred across and in the upper half; no truss on screen is nearer than 2.5 m. |
| side | Camera fitted up *over the balcony* at truss height: the balcony deck filled the bottom left, and it looked down at the floor, so the rig was off the top. | Kept off the balcony's plan, it is brought in to about 9.3 m from the middle, 2 m under the trim, looking at half the trim: floor and movers both on screen. |
| dj-booth | Behind the DJ looking down at the crowd: crowd filled the frame, the rows were cut off at the top, the decks not in frame. | Camera at 2.4 m over the booth floor, just behind the front face, looking out nearly level: the movers' middle is on screen (was on the top edge). The decks are still not in frame (below). |
| overhead | Straight down from 1.2 m over the truss: two trusses filled the frame with a strip of floor between. | Out from the middle by 0.8 of the height (6.6 m in LIV), looking down at about 50 degrees: the floor 6 m past the middle and 6 m to each side is on screen, and the trusses are above the top of the frame. Half the sway, as the truss is still close under it. |
| overlay | Not a tour view: the visualizer's default camera (outside the back wall) before the tour eased in. The overlay sat top left over dark wall and did not cover the rig. The black band at the bottom is past the end of the floor, seen from outside the room. | Nothing: the tour eases in from there in 3.5 s. |

What the stills could not settle, or what is still open:

- The new views were worked out from the room's numbers and the tests, not
  shot. Retake the five `?tourView=` stills to confirm them.
- **DJ booth:** the booth is 1.3 m deep against the back wall. From behind
  the DJ the decks are always under the bottom of the frame, and from the
  end of the booth the speaker stacks are in the way. The view shows the
  room and the rig from the booth, not the decks.
- **Overhead:** under a 9.1 m dome with the truss at 6.7 m, no camera in the
  room is high enough to look down on the whole rig. The view is of the floor
  under it, where the beams land, so it needs the beams on (Play demo track).
- Light output, colour and beams could not be judged: the rig was in
  Breakdown with no audio.

### On-screen check (Nov 28 2026, demo track playing)

The five views shot again after the reframe (`.grok-team-shots/`, 1920x1080,
LIV rig; the old stills are in `before/`). The demo track toggle reads
"(Drop)" on four stills and "(Build)" on front-of-house; the overlay's
detected section was Buildup, Drop, Drop, Chorus, Chorus in tour order.

- **front-of-house:** worked: over the open floor, no balcony, the rig and coloured beams fill the frame over the booth. The 3.5 m wash truss lies across the DJ's head (the DJ shows between two wash heads); accepted, because lowering the camera to clear it (4.25 m to 3.75 m) puts the two nearest row C heads on the top edge (frame y 0.86 to 0.97). No change.
- **movers-close:** failed: inside the room with no truss across the lens, but the camera is 1.5 m off the end of the rows and 11.4 m from their middle, so the 22 spots are a thin band in the top third and the frame's middle is wash truss, crowd and far wall. No fixture was lit in this frame. No change: the camera may not look up (`maxPolar` 90 degrees in the visualizer), so from under the trim the heads stay in the top of the frame. The fix needs the tour camera allowed to tilt up, outside `tourViews.ts`. Re-shoot with beams on in any case.
- **side:** framing worked (inside, no balcony, rig centred), but the frame is near white in Figure8 wide chorus, so colour is not readable. That is the look and beam rendering, not the camera. No change.
- **dj-booth:** worked: level over the DJ's shoulder, rig centred over the crowd, rows in the top half, beams readable. No change.
- **overhead:** worked: angled down between the two wash trusses, beam pools on the floor, no truss across the lens. No change.
- **Overlay:** top left in every still, over dark truss or wall, covering none of the rig.

The LIV-shaped test room in `roomTourViews.test.ts` now has the two wash
trusses the scene builds (chord 3.5 m at z = +/-1.5 m), and a test locks front
of house's nearest heads inside the frame (y under 0.92), which is why the
wash truss over the DJ is kept.

**Nov 28 2026, late evening: stills after the Lap check change.** New pinned
stills (`.grok-team-shots/`, headless Chrome 1920x1080, LIV rig, demo track
playing). This answers the Lap check's "re-take `?tourView=movers-close`"
item. The unpinned lap has still not been watched. No code changed.

- **movers-close** (`movers-close-1.png`, Drop, look "Beams only drop";
  `movers-close-2.png`, Breakdown, "Washes only breathe"): passes. The heads
  read clearly: two large heads mid-frame on rows B and C, the rows running in
  from the top corners towards the middle, and the pixel bars along them. In
  -1 well over six beams are lit and hang down through the frame. No truss
  or wall cuts across the lens. The two wash trusses come in from the bottom
  corners as a V over the crowd and fill about the bottom fifth, which is
  consistent with the expected 3.2 m (a still can't measure it). The dark
  dome is a wedge at the top middle, not most of the frame. -2 is dark because
  that look lights no beams, not because of the camera. Minor: the nearest
  right head is clipped in the top-right corner beside Fullscreen/Exit, and
  the overlay panel top left sits where the matching left head and the start
  of row B's truss fall. So for this view the overlay does cover a little of
  the rig, unlike the earlier "covering none". Not fixed (that is the
  overlay, not `tourViews.ts`).
- **front-of-house** (Breakdown, "Floor wash verse"): framing holds: inside,
  over the open floor, no balcony, booth and rows centred, and the wash truss
  across the DJ as accepted above. No beams are lit in this look, so beams
  were not judged here.
- **side** (Build, "Beams strobes drop"): passes. Inside, no balcony, the
  wash trusses and their heads centred over the crowd, and warm beams that
  read clearly (not the near-white frame of the earlier still). The mover
  rows sit at the top edge.
- **dj-booth** (Drop, "Chase forward verse"): passes. Level over the crowd,
  rows centred in the top half, beams faint but readable.
- **overhead** (Drop, "Chase bounce chorus"): framing holds. Angled down
  between the two wash trusses, which run along the view and not across the
  lens. Only one beam pool is lit in this chase, so beams were barely judged.

### Movers close: the tour camera may look up (Nov 28 2026)

The fix for the failed movers-close still above. *Partly superseded by Lap
check below: Movers close now aims a metre under the heads, not at them (so
the wash truss is no longer off the bottom of the frame), and no longer eases
into Side.*

- **Tilt up during the tour only.** The 3D view's orbit controls stop the
  camera at level (`maxPolarAngle` 90 degrees in the default preset). While
  the camera tour drives the camera, or a `?tourView` pin holds it, and one
  of its views looks up, `CameraTour.tsx` lifts that clamp on the controls
  (to 180 degrees). It puts the scene's own value back as soon as you grab the
  camera (drag or zoom), while the tour waits its 10 s to resume, and when
  **Camera tour** is switched off. The visualizer's `maxPolar` prop and the
  camera presets are unchanged, so the normal 3D view and the editor behave
  as before. Grabbing the camera while it looks up lets the controls pull it
  back to level at once; that is the normal clamp coming back.
- **The view.** In a room, Movers close now stands 2 m under the trim, 5 m
  to the booth's left of the movers' middle on the plan (in LIV: x = -5,
  between rows B and C, 4.5 m up), about 5.4 m from the middle of the heads
  (was 11.4 m), and aims at that middle. The fixture-based view (no room
  shell, or the venue hidden) is unchanged and does not look up, so the
  clamp is not lifted for those rigs.
- **Tests** (`roomTourViews.test.ts`): 4 to 7 m from the movers' middle,
  which sits within 0.1 of the frame's centre; inside the room, under the
  truss, nothing solid in the way; at least 6 of the 22 heads on screen,
  spread up and down the frame; no truss on screen nearer than 2.5 m (the
  wash truss below the camera is off the bottom of the frame); and the
  clamp helpers (`stepPolarClamp`, `releasePolarClamp`) lift the clamp only
  while the tour drives and put back the scene's own value afterwards.
- **Not yet shot.** The view was worked out from the room's numbers.
  Re-take the `?tourView=movers-close` still with the demo track playing,
  and watch one unpinned lap: grab the camera on Movers close (it should
  lift to level at once and the tour resume 10 s later), switch **Camera
  tour** off there, and watch the ease from Movers close to Side, which
  passes close under the movers' middle with a fast turn (the old view did
  too).

### Lap check (Nov 28 2026)

**Movers close still** (`.grok-team-shots/movers-close.png`, after the tilt;
`movers-close-reshoot1.png` before). Better than before but not right yet.
The camera is inside the room, with no balcony in frame and no truss nearer
than about 3 m, and the heads are much nearer than the thin band at the top
of the earlier still. But it aimed at the middle of the movers, which is the
empty gap between rows B and C. So the middle of the frame was dark dome,
the two row trusses made a big X from the top corners, and the nearest heads
were cut off at the corners. The heads point down, so tilted up 22 degrees
their beams went off the bottom of the frame. No beam was lit in that still
anyway (Verse, a strobe look), so beams could not be judged. **Change:**
Movers close now aims a metre under the heads (about 11 degrees up, same
camera). By the numbers, the nearest heads sit in the top corners, the rows
run in towards the middle, and at least six beams (a point 3 m under a head)
are on screen. Aimed at the heads, none were. The lower aim brings the two
wash trusses (3.5 m, just under the camera) into the bottom of the frame:
they come in at the bottom edge about 3.2 m off and run in towards the
middle, over the same area where the beams hang. That is past the 2.5 m rule,
but it is the first thing to look at in the re-shoot. Not yet shot.

**Unpinned lap**, worked out from the code (`tourPose`) against the
LIV-shaped test room, not in a browser. Between two views the camera moves in
a straight line while the look point eases across, and the next view's orbit
is already running. In the old order (worked by hand; the tests pin the whip
and the DJ booth → Overhead crossing):

| Ease | Result |
| --- | --- |
| Front of house → Movers close | Failed: 0.63 m over the wash truss at z = +1.5 |
| Movers close → Side | Failed: ran alongside the wash truss at z = +1.5, 0.92 m from it, and the camera passed under its own look point: the view swung half a turn in about a third of a second (peak about 600 degrees a second) |
| Side → DJ booth | Passed |
| DJ booth → Overhead | Failed: crossed row B 0.1 to 0.3 m over its chord, beside a head |
| Overhead → Front of house | Failed: went through row C at chord height, through a moving head |

**Fix**, with no view moved (only Movers close's aim changed, above):

- **Order.** In a room the tour now runs Front of house, Side, DJ booth,
  Overhead, Movers close. Movers close sits between Overhead and Front of
  house, both on its side of the movers, so no ease passes under its own look
  point. The fixture-based tour keeps its order.
- **A way round the truss.** For each ease, `planVia` in `tourViews.ts`
  tries the straight way, then a corner (across at the lower camera's
  height, then straight up or down at the higher one), then a lift (up to a
  metre under the trim half way), and keeps the first that stays in the room,
  off the balcony's plan and 1 m from every truss. It checks every 10 cm, at
  both ends of the next view's orbit swing. `tourPose` takes the camera along
  those points by length.
- **The way in from the live camera** (tour start, or resuming 10 s after
  you let go) is planned the same way, when the tour (re)starts
  (`planTourEntry`). A camera left outside the room (the default camera sits
  outside the house wall), on the balcony or within 1 m of a truss first cuts
  to the nearest clear point (`nearestClearPoint`: straight up first, then
  towards the view, then round the plan), with the look point moved the same
  amount so it still looks the same way. The way is then planned from there
  (`planEntryVia`: `planVia`'s three, then the other corner, a lift where it
  stands, or down under the low truss). If none is clear, it starts from the
  view before's end, where the lap's own way applies. The fixture-only tour
  (no room) still eases straight in over 3.5 s.
- **Pan cap.** No ease turns the view faster than 90 degrees a second
  (`MAX_TURN_DEG_S`). `planMove` samples the turn and lengthens that ease
  (up to 9 s, `MAX_EASE_MS`) instead of whipping. DJ booth → Overhead, about
  150 degrees a second at its corner over 3.5 s, now has a longer ease. No
  view moved.

The new lap, sampled at 121 points per ease (`sampleTourPath`):

| Ease | Way | Nearest truss | Fastest turn |
| --- | --- | --- | --- |
| Front of house → Side | Straight | over 2 m | about 70 degrees a second |
| Side → DJ booth | Straight | over 2 m | about 70 degrees a second |
| DJ booth → Overhead | Corner: across at 2.7 m, then up between rows B and C (19 m in 3.5 s, the right-angle corner taken at about 10 m/s; watch it) | about 1.3 m (row B) | about 150 degrees a second |
| Overhead → Movers close | Straight, down through the same gap | about 1.25 m (wash truss end) | about 50 degrees a second |
| Movers close → Front of house | Lift to 5.5 m half way, over the wash truss | about 1.09 m (wash truss) | about 65 degrees a second |

The turn figures are hand estimates from before the pan cap. The tests now
hold every ease, and every entry and resume, at or under 90 degrees a second.
They also check that DJ booth → Overhead at the old 3.5 s would break that,
and that the old Movers close → Side went over 400.

**Polar clamp.** The camera looks up only in the ease into Movers close, its
hold, and the ease out. A test checks every other ease stays at or below
level. The clamp is lifted for the whole driven lap, not just those 20 s:
`tourMaxPolar` lifts it while the tour drives any lap that has a view
looking up. That is harmless, because any drag or zoom puts the scene's own
clamp back before the camera moves. It is put back when you grab the camera,
kept down while the tour waits to resume, and put back when **Camera tour**
is switched off. A test walks one lap of that.

**Tests** (`src/__tests__/roomTourViews.test.ts`, "one unpinned lap"): each
ease sampled through `tourPose` at 121 points, checked with `insideRoom`
(walls, lid, floor, booth, fixtures), off the balcony's plan, and 1 m from
the six truss rows by the test's own distance sum. Also: which eases go round
and how, the turn speed, and where the camera looks up. They and `tsc` were
written without being run (no `node_modules` in the worktree). Run
`cd frontend; npx vitest run src --reporter=dot -t tour` and
`npx tsc --noEmit -p .`.

"The way in from the live camera" tests the same checks at 121 points for
the first ease from the default camera (`cameraPreset('iso')`) and for
resumes into every view from seven left positions: outside the house wall,
on the balcony, touching a mover truss, just over a wash truss, between the
rows, in the crowd and by the LED wall. It also checks the pan cap on all of
them, and that the fixture-only tour's entry is unchanged.

**Not covered:**
- The cut to the nearest clear point is a jump, not an ease. It is small
  from the positions tested (under 6 m), but it is visible from the default
  camera.
- Not shot. Re-take `?tourView=movers-close` with the demo track on a
  section with beams lit, and watch one lap.
