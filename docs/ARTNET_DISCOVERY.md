# Finding the venue's Art-Net node

When you walk into a venue, the lights are usually reached through an Art-Net
node: the house grandMA2 NODE, an Enttec ODE, a DMXking box, or previs
software on another computer. Discovery finds them for you, so you pick one
with a tap instead of typing its IP.

## How to use it

1. Plug the lighting box into the venue's lighting network (a cable beats Wi-Fi).
2. On the Dashboard, in **Before the show**, press **Discover nodes** on the
   light output step. (If the checklist is folded up, press **Details** first.)
3. Wait about two seconds while it scans. Each node that answers is listed with
   its name, IP, the universes it outputs, its ports, firmware and status report.
4. Press **Use this node** on the one you want. Art-Net now goes to that IP
   only (unicast). The node you are sending to is marked **Current target**.

Scanning only asks "who is there?" (an ArtPoll) and listens. It never sends
DMX to a node, and it never changes a node's address, name or settings.

## What "Universes out" means

The numbers are this app's universe numbers, the same ones the rig is patched
with, so you can check at a glance that the node outputs the universes your
rig uses.

Each node port carries an Art-Net Port-Address written `Net:Sub-Net:Universe`
(hover the cell to see them). The app numbers universes like this:

| Node port (Art-Net)                         | App universe          |
|---------------------------------------------|-----------------------|
| On the engine's Net/Sub-Net, universe 0-15  | 0-15                  |
| Any other Port-Address above 15             | that Port-Address     |
| Port-Address 0-15 while the engine's Net/Sub-Net is not 0:0 | out of reach (a warning says so) |

With the default Net 0 / Sub-Net 0, app universe 0 is Art-Net `0:0:0`, app
universe 1 is `0:0:1`, and so on. Many consoles count universes from 1, so a
grandMA2 "universe 1" is usually app universe 0. Check the node's own
Port-Addresses in the hover text when in doubt.

## When no node answers

- Same network and subnet: the box and the node must be on the same LAN.
  Art-Net normally uses 2.x.x.x or 10.x.x.x addresses with a 255.0.0.0 mask.
  Give the box an address in that range (for example 2.0.0.100).
- Windows Firewall: allow UDP port 6454 in and out for the app. The first time
  it runs, Windows may ask; say yes for private networks.
- Wi-Fi often drops broadcasts. Use a cable.
- Some nodes only answer after they finish booting. Scan again.

## If it says port 6454 is in use

Another Art-Net program on the same computer (previs software, onPC) holds
port 6454. Discovery then listens on a spare port. The Art-Net spec asks nodes
to reply to port 6454, so nodes that follow it strictly will not show up;
nodes that reply to the sender will. Close the other program and scan again to
see everything.

## The chosen target is remembered

**Use this node**, `configure-unicast` and `configure-broadcast` save the
choice. After a restart or a power cut, output goes back to the same place
before the first frame is sent.

- **File:** `artnet_target.json` in the app's data folder, the same folder as
  the database and `audio_capture.json` (`backend/data/` by default).
- **What it holds:** the target IP, `unicast` or `broadcast`, the node's short
  name when it was picked from discovery, and the save time. Nothing secret
  is stored.
- **How it is written:** to a temporary file in the same folder, which then
  replaces the old one. A crash in the middle leaves the previous file whole.

### Which target wins at startup

Rules in order; the first that applies wins.

| Source    | When                                                                              |
|-----------|-----------------------------------------------------------------------------------|
| `saved`   | `artnet_target.json` exists and is valid                                          |
| `env`     | No valid saved file, and `ARTNET_IP` is set in the environment or `backend/.env`  |
| `default` | Neither: the built-in `255.255.255.255` broadcast                                 |

So setting `ARTNET_IP` only takes effect while no target is saved. To make
`ARTNET_IP` apply again, press **Forget saved target**.

A saved file that cannot be used is ignored and the next rule applies. That
covers a file that is not JSON, is not an object, names an address that is
not IPv4, or has a mode that does not fit its address (a unicast to an
x.x.x.255 address, for example). The backend logs a warning and shows the
same warning in the API and in the dialog. It never crashes over this, and it
never sends to the bad address.

Output changed through `PUT /api/dmx/config` is not saved. It reports the
source `session`, which means a restart goes back to the saved target (or to
env/default). A save that fails, for example on a read-only disk, still
switches output. The response then says `"remembered": false`, the error is
shown, and the source reads `session`.

### Forget saved target

The Discover nodes dialog shows where the current target came from. When a
target is saved (or a bad file was ignored), it also shows **Forget saved
target**. Pressing it:

- deletes the file;
- sends output straight back to `ARTNET_IP`, or to the default broadcast when
  `ARTNET_IP` is not set;
- keeps the rig's Net/Sub-Net and universes;
- sets the universe offset back to 0 (see [Fixing an off-by-one](#fixing-an-off-by-one)).

The default is a broadcast to the whole network, so check the target the
dialog shows after forgetting.

## Universe check

The usual reason no light comes on at a new venue is that the rig is patched
on universes the chosen node does not output, or the app's numbering is one
off from the node's. The **Universe check** table on the setup checklist's
Light output step (and in the Discover nodes dialog once you pick a node)
lists, for each universe:

- the universe in this app's numbers (counted from 0, as Discover nodes shows
  them) and the Art-Net Net:Sub-Net:Universe it goes out as;
- how many fixtures of the live rig are patched on it;
- whether the node outputs it;
- **OK**, **Not output** (those fixtures stay dark) or **Nothing patched**
  (the node outputs it, nothing is patched there).

When every patched universe is exactly one away from a universe the node
outputs, it says **Probably off by one**: one side counts universes from 1,
the other from 0. You can set the node's ports to the Art-Net addresses the
hint names, or press **Fix…** next to the hint (see below).

### Fixing an off-by-one

**Fix…** opens a dialog with two fixes. Nothing changes until you press one
of them, and neither fix sends DMX itself.

- **Shift patch** moves every switched-on fixture of the rig on stage one
  universe up or down, keeping its DMX address. Opening the dialog runs a dry
  run, and the dialog lists each fixture with its address, its universe now
  and its universe after the shift. The button is disabled, with the reason,
  when the shift would:
  - put a fixture below universe 0;
  - put a fixture past universe 15;
  - land a fixture's channels on a switched-off fixture. Switched-off
    fixtures do not move.

  The shift goes through the same write, rebuild and check that **Activate**
  uses. So groups, positions, the 3D view and the MA2/MVR exports follow it,
  and a rig that would not run is refused with nothing changed. Afterwards
  the notice has an **Undo** that puts every fixture back on its old
  universe. Undo only works for the last shift, only once, and only while
  the patch is unchanged since. If you moved, added, removed or switched a
  fixture since the shift, Undo is refused.
- **Offset output** keeps the patch and adds a universe offset (-16 to 16) to
  every Art-Net Port-Address on the way out. With +1, app universe 0 goes out
  as Art-Net 0:0:1. Use it when the patch has to match the venue's
  paperwork. Net/Sub-Net cannot do this, because one Sub-Net step moves 16
  universes.
  - The offset is added in the single ArtDmx sender, behind the output
    stage, and taken off again when the check and Discover nodes map a
    node's ports.
  - An offset that would put a driven universe below 0:0:0 is refused. It is
    never wrapped round onto universe 15.
  - While the show is running, the transmitter makes the switch in one
    frame. It sends that frame dark on the old mapping, then dark on the new
    mapping, and the next frame is the show. A node is never handed another
    universe's levels straight from a lit frame.
  - The offset is saved with the remembered Art-Net target in
    `artnet_target.json` (`universe_offset`, 0 when missing). Choosing
    another node keeps it, and the check tells you if the new node needs a
    different one. **Forget saved target** sets it back to 0.

After either fix the universe check runs again and shows the new answer.

The check reads what the last discovery scan heard from the output target's
IP (every reply from it, for nodes with more than four ports), mapped with
the engine's Net/Sub-Net as they are now. It sends nothing. **Re-check** runs
a fresh ArtPoll (1 s, at most 2 s) first; that poll is the only packet this
feature ever sends, and it never sends DMX. The answer is **unknown**, with
the reason, when output is a broadcast (every node hears everything), when no
scan has run yet, or when the target did not answer the scan (a previs
computer, or a node that does not reply to ArtPoll).

Venue readiness adds an **Art-Net universes** warning when the check, from
the last scan, finds a patched universe the node does not output. It never
scans, and an unknown answer adds nothing.

## Good to know

- A node on this same computer (previs) is tagged **this computer**.
- A fresh box that is still running the demo rig keeps output off the network
  until the venue's rig is patched and activated. Choosing a node then just
  sets where output will go. The choice is still saved.
- A saved directed broadcast (for example `192.168.1.255` from
  configure-unicast) keeps its address after a restart. It is not widened to
  `255.255.255.255`.
- IPv6 targets given to configure-unicast are applied but not saved.

## API

- `GET /api/dmx/artnet/discover?timeout=2` (0.5-5 s). Includes `target_info`.
- `POST /api/dmx/artnet/use-node` with `{"ip": "2.0.0.50", "name": "MA NODE4"}`.
  `name` is optional. Returns `remembered`, `remember_error` and `target_info`.
- `GET /api/dmx/artnet/target` returns `target`, `mode`, `source`
  (`saved` | `env` | `default` | `session`), `node_name`, `saved` (the file's
  contents, or null), `fallback` (where Forget would send output), `warnings`
  and `rule`.
- `DELETE /api/dmx/artnet/saved-target` forgets the saved target. Returns
  `status` (`forgotten` or `nothing_saved`) and the new target info.
- `GET /api/dmx/universe-check` (`?scan=true&timeout=1` to ArtPoll first,
  0.5-2 s) returns `status` (`ok` | `mismatch` | `unknown` | `no_patch`),
  `reason`, `universes` (rows of `universe`, `fixtures`, `node_outputs`,
  `status`, `art_net`), `missing`, `node_only`, `off_by_one` (null, or
  `shift`, `suggested_universes`, `message`, `offset_before`,
  `offset_after`), `universe_offset`, `node`, `target`, `rig` and
  `scanned_at`.
- `POST /api/dmx/universe-check/shift-patch` with
  `{"shift": 1, "dry_run": true}`. `shift` must be exactly 1 or -1, otherwise
  the answer is 422.
  - Returns `moves`: rows of `id`, `name`, `dmx_address`, `old_universe`,
    `new_universe`, `problem` (`below_minimum`, `above_maximum`,
    `collision` or null) and `detail`. Also `problems`, `ok` and `rig`.
  - With `dry_run: false` it answers 409 while a problem stands, or when the
    rig on stage is the demo rig. Otherwise it applies the shift and adds
    `applied`, `undo_token`, `live_rig_version` and `check` (the universe
    check after the shift).
- `POST /api/dmx/universe-check/undo-shift` with `{"token": "..."}` restores
  the universes from before the last shift. It answers 409 for any other
  token, for a token already used, or when the patch has changed since.
- `POST /api/dmx/universe-check/offset-output` with `{"shift": 1}` (added to
  the current offset) or `{"offset": 0}` (set outright, -16 to 16).
  - Send exactly one of the two. Anything else is a 422.
  - It answers 409 when the new offset would put a driven universe out of
    range.
  - Returns `universe_offset`, `previous_offset`, `switching` (true while the
    switch waits for the next frame), `remembered`, `remember_error`,
    `target_info` and `check`.
- `ArtNetConfig` (`GET`/`PUT /api/dmx/config`) has `universe_offset`. A PUT
  that leaves it out keeps the current offset. `GET /api/dmx/transmit-status`
  reports it too.
- `GET /api/dmx/status` has `target_source`. `GET /api/dmx/previs/status`
  has `target_info`.
