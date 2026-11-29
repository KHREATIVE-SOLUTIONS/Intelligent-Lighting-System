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

## Good to know

- A node on this same computer (previs) is tagged **this computer**.
- The chosen target lasts until the backend restarts, like the other output
  settings. After a restart output goes back to `ARTNET_IP` from the config.
- A fresh box that is still running the demo rig keeps output off the network
  until the venue's rig is patched and activated. Choosing a node then just
  sets where output will go.
- API: `GET /api/dmx/artnet/discover?timeout=2` (0.5-5 s) and
  `POST /api/dmx/artnet/use-node` with `{"ip": "2.0.0.50"}`.
