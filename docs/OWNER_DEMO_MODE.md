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
