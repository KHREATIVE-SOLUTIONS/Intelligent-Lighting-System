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
| Movers close | 2 m under the movers' trim, 5 m to the left of their middle on the plan (between the rows; about 5.4 m from the middle of the heads) | Up at the middle of the movers, about 22 degrees up, so they fill the middle of the frame |
| Side | 2 m under the trim, towards the wall to the booth's right | The middle of the rig at half the trim: floor and truss both in frame |
| DJ booth | Just behind the DJ and to their right, 2.4 m over the booth floor (smaller sway) | Out over the room nearly level, so the rows are in frame |
| Overhead | Just under the ceiling or dome, out from the middle by 0.8 of the height (smaller sway) | The floor under the rig, about 50 degrees down |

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

## Record a clip

To send a venue owner a taste before a visit, record a short clip of the
demo view and send them the file.

1. Switch **Play demo track** on (or have live music coming in), so the beams
   are lit. Leave **Camera tour** on for a moving camera.
2. Pick the length under the overlay: **15 s**, **30 s** (the default) or **60 s**,
   and the format next to it: **MP4 (plays on iPhone)** or **WebM** (see
   "Format" below). The format you pick is remembered in this browser.
3. Leave **Show overlay in clip** ticked to have the rig and venue name, the
   section, the BPM and the look written into the top left of the clip.
   Untick it for the bare 3D view.
4. Press **Record clip**. A red **REC** dot shows the time left. It stops by
   itself at the chosen length; **Stop** or **Esc** ends it early.
5. Press **Download clip** to save it. The file is named
   `ils-demo-<rig name>-<YYYYMMDD-HHMM>.mp4` or `.webm` (letters, digits,
   `-` and `_` only, local time). **Discard** throws it away. Recording again replaces it.

What to know:

- **Video only.** The demo track plays on the PC running the backend, not in
  the browser, so the browser has no sound to record. The control says
  "Video only - the demo track plays on the PC". Add music in a video editor
  if the owner should hear it. (The recorder can mix in a sound track the
  browser plays itself; nothing on this page does yet.)
- **Format.** 30 frames a second, in one of two formats:
  - **MP4 (plays on iPhone)**: H.264 (with AAC when there is sound), which
    plays on every iPhone, iPad and Mac as well as Windows and Android. It
    is the default wherever the browser can record it: recent Chrome and Edge
    (version 126 and later) and Safari on a Mac. The recorder asks for
    `video/mp4;codecs=avc1.42E01E,mp4a.40.2`, then `video/mp4;codecs=avc1`,
    then plain `video/mp4`.
  - **WebM**: VP9 where the browser has it, else VP8, else whatever WebM it
    offers. Chrome, Edge and Firefox play it; **Safari on a Mac or iPhone may
    not**, so do not send a WebM to an owner on Apple devices. Firefox records
    WebM only, so there the format is WebM and MP4 is greyed out.

  A format this browser cannot record is greyed out in the list with
  "not in this browser". A remembered format the browser cannot record
  falls back to the default. The file extension follows the type the
  browser really recorded, which it may change from the one asked for, so a
  `.mp4` file is always MP4 inside and a `.webm` always WebM.
- **Nothing is uploaded.** The clip stays in this browser tab until you
  download it. No backend call is made, and no light output is touched.
- **When it stops.** At the chosen length, on Stop, on Esc (Esc while
  recording stops the clip and stays on the page so it can be downloaded;
  press Esc again to leave), when the 3D view loses its WebGL context or
  leaves the page, and when the tab is hidden (the browser stops drawing
  frames then). Leaving demo mode while recording stops the recorder and
  throws the clip away. In fullscreen the browser keeps Esc to itself, so
  leaving fullscreen (Esc or F) while recording stops the clip too; the
  frame size would change otherwise.
- **Overlay in clip.** The 3D frame is copied onto a 2D canvas just after
  each frame is drawn (three-fiber's `addAfterEffect`), the overlay text is
  drawn over it, and that canvas is what is recorded, scaled to at most
  1920 px wide. The buttons and the REC dot are not in the clip. If the
  browser has no 2D canvas, the clip is the bare 3D view and the REC line
  says "Overlay not in clip".
- **Disabled.** A browser with no MediaRecorder, no canvas capture or
  neither MP4 nor WebM recording shows the control greyed out with the
  reason under it.
- **Performance.** The REC countdown ticks in its own small component; the
  page re-renders only when recording starts and stops, and the memoized 3D
  view not at all (a test counts visualizer renders across REC ticks).

The logic is in `frontend/src/components/demo/clipRecorder.ts` (MP4 and
WebM types, file name and extension, support check and one recording session with every way it can
end), `useClipRecorder.ts` (React state) and `ClipRecorderControl.tsx`,
tested in `src/__tests__/clipRecorder.test.ts` and
`src/__tests__/OwnerDemoClipRecord.test.tsx` with stand-in recorders.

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

### Movers close: the tour camera may look up (Nov 28 2026)

The fix for the failed movers-close still above.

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
