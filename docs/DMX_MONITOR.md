# DMX Monitor

A live view of what the box is sending on each Art-Net universe, and which
fixture owns each channel. Like the DMX sheet on a grandMA2. It is read-only:
opening it, switching universe or freezing it never changes the output.

## Opening it

- Side menu: **DMX Monitor**, or go to `/dmx-monitor`.
- Dashboard: the **Light output** step of the setup checklist has a
  **DMX monitor** button. It shows in every state, including when output is fine.

## Reading it

- **Universe**: pick one. The list shows universes the rig patches and
  universes that have been sent, marked `live` (sending now) or `idle`.
- **Grid**: 32 x 16 = 512 channels. The row label is the first channel of the row.
  Each cell shows its value and is shaded brighter the higher it is.
- **Fixture blocks**: every fixture gets its own colour along the top of its
  channels, with a stronger left edge on its first channel. Unpatched
  channels are dimmed.
- **Hover or click** a channel to see the fixture, its mode and the attribute
  (Dimmer, Pan, Red, ...), plus the value in both 0-255 and percent. A click
  keeps it selected. Click it again to clear it.
- **0-255 / %**: switches what the cells show.
- **Fixture filter**: fades everything except one fixture's channels.
- **Freeze display**: stops the grid updating so you can read it. The output
  carries on.
- **Rate chip**: frames per second actually leaving on this universe, or
  `not sending` / `never sent`. A `BLACKOUT` chip and the grand master level
  show when either is pulling light down. The values update up to 10 times a
  second. The patch map, blackout and grand master are re-read every 5 seconds,
  or at once with **Refresh patch**.

Warnings above the grid:

- **past 512**: a fixture's footprint runs off the end of the universe. The
  channels it loses do not exist on the wire, so that fixture will not work
  fully. Repatch it lower or onto the next universe.
- **patched to more than one fixture**: a double patch, outlined red. The
  fixture with the lower address is shown as owning the cell. Hover the cell
  to see the other fixture.
- **held off the wire**: the loaded rig is the demo rig, which is not sent.
  The map is the demo's, not what is plugged in.

## What the values are

The values are copied from the exact packets sent, at the one place a packet
leaves the app. They come after the grand master, the blackout latch, the
strobe switch, the flash limiter and the watchdog. So during a blackout the
monitor shows the dimmers at 0, even though the show is still rendering
underneath. A send that failed is not shown. The channel names come from the
mode each fixture was patched in.

## API

- `GET /api/dmx/monitor?universe=N`: the 512 values, `fps`, `frame_count`,
  `last_send_time`, `live`, blackout and grand master, and `patch`
  (`fixtures` with start/end/mode/overflow, and `channels`, 512 entries,
  `null` when unpatched).
- `GET /api/dmx/monitor/universes`: patched and sent universes.
- Websocket `/ws/dmx`: send `{"type": "monitor_subscribe", "universe": N}` to
  receive `{"type": "dmx_monitor", "data": {...}}` frames, at most 10 a second
  (and once a second when nothing new is sent). Send
  `{"type": "monitor_unsubscribe"}` to stop. Nothing is pushed to a client
  that has not subscribed, and the subscription ends with the socket.
