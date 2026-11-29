"""
Universe routing check
======================

The most common reason no light comes on at a new venue: the rig is patched
on universes the chosen Art-Net node does not output, or the app's numbering
is one off from the node's. This compares the two.

- The patch: universe -> number of fixtures, in this app's universe numbers.
- The node: the output ports of every ArtPollReply the last discovery scan
  heard from the output target's IP (a node with more than four ports answers
  once per BindIndex, so all its replies count), mapped to this app's numbers
  with ``artnet_discovery.app_universe_for`` against the engine's Net/Sub-Net
  as they are now, not as they were at scan time.

Pure: no socket, no clock. The endpoint passes in what the last scan found.
Nothing here sends anything; the only packet this feature ever causes is the
existing ArtPoll, when the operator asks for a fresh scan.

Universe numbers in every sentence are this app's numbers (counted from 0,
as the Discover nodes dialog shows them), each with the Art-Net
Net:Sub-Net:Universe it goes out as, so a tech can hold it against the node's
own screen.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from app.services.dmx.artnet_discovery import ArtNetNode, app_universe_for
from app.services.dmx.dmx_controller import ArtNetProtocol

STATUS_OK = "ok"                 # every patched universe goes out of the node
STATUS_MISMATCH = "mismatch"     # at least one patched universe does not
STATUS_UNKNOWN = "unknown"       # nothing to compare with (broadcast, no reply)
STATUS_NO_PATCH = "no_patch"     # nothing patched, so nothing can be missing

ROW_OK = "ok"
ROW_NOT_OUTPUT = "not_output_by_node"
ROW_NODE_ONLY = "node_only"
ROW_UNKNOWN = "unknown"

NUMBERING = (
    "Universe numbers are this app's (counted from 0, as Discover nodes shows them); "
    "art_net is the Net:Sub-Net:Universe each one goes out as."
)


def art_net_label(app_universe: int, net: int, subnet: int, offset: int = 0) -> str:
    """The Net:Sub-Net:Universe an app universe goes out as (the engine's own rule)."""
    address = ArtNetProtocol.wire_port_address(app_universe, net, subnet, offset)
    if address is None:
        return "none"
    return f"{address >> 8}:{(address >> 4) & 0x0F}:{address & 0x0F}"


def app_universe_on(port_address: int, net: int, subnet: int, offset: int = 0) -> Optional[int]:
    """The app universe that lands on a node's ``port_address``: the inverse of the sender.

    The sender adds ``offset`` after encoding, so take it off first.
    """
    unshifted = int(port_address) - int(offset or 0)
    if unshifted < 0:
        return None
    return app_universe_for(unshifted, net, subnet)


def is_broadcast(ip: Optional[str]) -> bool:
    """The controller's rule: any x.x.x.255 goes out as a broadcast."""
    return bool(ip) and ip.strip().endswith(".255")


def patched_counts(universes: Iterable[Any]) -> Dict[int, int]:
    """universe -> fixtures, from one universe value per patched fixture."""
    counts: Dict[int, int] = {}
    for value in universes:
        try:
            universe = int(value or 0)
        except (TypeError, ValueError):
            universe = 0
        universe = max(0, universe)
        counts[universe] = counts.get(universe, 0) + 1
    return dict(sorted(counts.items()))


def _list(universes: Sequence[int]) -> str:
    items = [str(u) for u in universes]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _universe_word(universes: Sequence[int]) -> str:
    return "universe" if len(universes) == 1 else "universes"


def node_outputs(nodes: Sequence[ArtNetNode], net: int, subnet: int, offset: int = 0) -> Dict[str, Any]:
    """What a set of replies from one node output, in app numbers.

    ``universes``: app universe -> the node's Net:Sub-Net:Universe label.
    ``unreachable``: output ports the engine cannot reach from its Net/Sub-Net
    (and universe offset).
    """
    universes: Dict[int, str] = {}
    unreachable: List[str] = []
    for node in nodes:
        for port in node.output_ports:
            app = app_universe_on(port.port_address, net, subnet, offset)
            if app is None:
                if port.label not in unreachable:
                    unreachable.append(port.label)
            else:
                universes.setdefault(app, port.label)
    return {"universes": dict(sorted(universes.items())), "unreachable": unreachable}


def off_by_one(
    patched: Sequence[int], node_set: Iterable[int], net: int, subnet: int, offset: int = 0,
) -> Optional[Dict[str, Any]]:
    """The hint when every patched universe sits exactly one away from a node universe.

    Only asked when something is missing. The shift must be the same for every
    patched universe (all one up, or all one down); a patch that is merely a
    subset of the node's universes is not off by one. ``offset_after`` is the
    output universe offset the Offset output fix would set.
    """
    nodes = set(node_set)
    if not patched or not nodes:
        return None
    if all(u in nodes for u in patched):
        return None
    shifts = [s for s in (1, -1) if all((u + s) in nodes and u + s >= 0 for u in patched)]
    if not shifts:
        return None
    shift = shifts[0]
    moved = [u + shift for u in patched]
    direction = "below" if shift == 1 else "above"
    labels = ", ".join(art_net_label(u, net, subnet, offset) for u in patched)
    way = "up" if shift == 1 else "down"
    message = (
        f"Probably off by one: the rig is patched on {_universe_word(patched)} {_list(patched)} and the node "
        f"outputs {_list(moved)}, so every patched universe is exactly one {direction} one the node outputs. "
        "One side is counting universes from 1 and the other from 0. Fix it one of three ways: move the rig's "
        f"patch one universe {way} (Shift patch), send this app's Art-Net output one universe {way} and keep "
        f"the patch (Offset output), or set the node's output ports to Art-Net {labels}."
    )
    if len(shifts) == 2:
        message += " (The node's universes are one away in both directions, so check which way.)"
    return {
        "shift": shift, "both_ways": len(shifts) == 2, "suggested_universes": moved, "message": message,
        "offset_before": offset, "offset_after": offset + shift,
    }


def compare_universes(
    patched: Mapping[int, int],
    *,
    target_ip: Optional[str],
    nodes: Optional[Sequence[ArtNetNode]],
    net: int = 0,
    subnet: int = 0,
    offset: int = 0,
) -> Dict[str, Any]:
    """Compare the patch with the output target's node.

    ``patched``: universe -> fixtures. ``nodes``: every node the last scan
    heard, or None when no scan has run. ``offset``: the output's universe
    offset, added after Net/Sub-Net on the way out. Returns ``status`` (ok,
    mismatch, unknown, no_patch), a ``reason`` in a sentence, and one row per
    universe that is patched or that the node outputs.
    """
    patched = {int(u): int(n) for u, n in sorted(patched.items()) if int(n) > 0}
    patched_list = list(patched)
    target = target_ip.strip() if isinstance(target_ip, str) and target_ip.strip() else None

    base: Dict[str, Any] = {
        "target": target,
        "target_mode": None if target is None else ("broadcast" if is_broadcast(target) else "unicast"),
        "node": None,
        "patched_universes": patched_list,
        "node_universes": [],
        "missing": [],
        "node_only": [],
        "off_by_one": None,
        "engine_net": net,
        "engine_subnet": subnet,
        "universe_offset": offset,
        "numbering": NUMBERING,
    }

    def unknown_rows() -> List[Dict[str, Any]]:
        return [
            {"universe": u, "fixtures": patched[u], "node_outputs": None, "status": ROW_UNKNOWN,
             "art_net": art_net_label(u, net, subnet, offset)}
            for u in patched_list
        ]

    def answer(status: str, reason: str, rows: List[Dict[str, Any]], **extra) -> Dict[str, Any]:
        return {**base, **extra, "status": status, "reason": reason, "universes": rows}

    replies: List[ArtNetNode] = []
    if target is not None and not is_broadcast(target) and nodes is not None:
        replies = [n for n in nodes if n.ip == target]

    node_info: Optional[Dict[str, Any]] = None
    node_map: Dict[int, str] = {}
    if replies:
        outputs = node_outputs(replies, net, subnet, offset)
        node_map = outputs["universes"]
        first = replies[0]
        node_info = {
            "ip": first.ip,
            "short_name": next((r.short_name for r in replies if r.short_name), ""),
            "long_name": next((r.long_name for r in replies if r.long_name), ""),
            "replies": len(replies),
            "universes_out": list(node_map),
            "unreachable_ports": outputs["unreachable"],
        }
        base["node"] = node_info
        base["node_universes"] = list(node_map)

    if not patched:
        rows = [
            {"universe": u, "fixtures": 0, "node_outputs": True, "status": ROW_NODE_ONLY, "art_net": label}
            for u, label in node_map.items()
        ]
        return answer(
            STATUS_NO_PATCH,
            "Nothing is patched in the rig, so no universe can be missing from the node.",
            rows, node_only=list(node_map),
        )

    if target is None:
        return answer(STATUS_UNKNOWN, "There is no Art-Net output target to compare with.", unknown_rows())
    if is_broadcast(target):
        return answer(
            STATUS_UNKNOWN,
            f"Output is a broadcast ({target}), so every node on the network hears every universe and there "
            "is no single node to compare with. Pick the venue's node in Discover nodes to check it.",
            unknown_rows(),
        )
    if nodes is None:
        return answer(
            STATUS_UNKNOWN,
            f"No Art-Net scan has run yet, so what {target} outputs is not known. Press Re-check to ask it.",
            unknown_rows(),
        )
    if not replies:
        return answer(
            STATUS_UNKNOWN,
            f"{target} did not answer the last Art-Net scan, so what it outputs is not known. It may be a "
            "previs computer or a node that does not reply to ArtPoll; press Re-check to scan again.",
            unknown_rows(),
        )

    name = node_info["short_name"] or target
    all_universes = sorted(set(patched) | set(node_map))
    rows = []
    for u in all_universes:
        if u in patched and u in node_map:
            status = ROW_OK
        elif u in patched:
            status = ROW_NOT_OUTPUT
        else:
            status = ROW_NODE_ONLY
        rows.append({
            "universe": u,
            "fixtures": patched.get(u, 0),
            "node_outputs": u in node_map,
            "status": status,
            "art_net": node_map.get(u) or art_net_label(u, net, subnet, offset),
        })
    missing = [u for u in patched_list if u not in node_map]
    node_only = [u for u in node_map if u not in patched]
    extra = {"missing": missing, "node_only": node_only}

    if not missing:
        reason = f"Every patched universe ({_list(patched_list)}) goes out of {name}."
        if node_only:
            reason += f" It also outputs {_list(node_only)}, where nothing is patched."
        return answer(STATUS_OK, reason, rows, **extra)

    hint = off_by_one(patched_list, node_map, net, subnet, offset)
    fixtures_dark = sum(patched[u] for u in missing)
    if node_map:
        outs = f"it outputs {_universe_word(list(node_map))} {_list(list(node_map))}"
    else:
        outs = "it outputs no universe this app can reach"
    reason = (
        f"{name} does not output {_universe_word(missing)} {_list(missing)}, where "
        f"{fixtures_dark} fixture{'s are' if fixtures_dark != 1 else ' is'} patched: {outs}. "
        "Those fixtures will stay dark."
    )
    if node_info["unreachable_ports"]:
        reason += (
            f" Its ports {', '.join(node_info['unreachable_ports'])} are on another Art-Net Net/Sub-Net "
            f"than this app's {net}:{subnet}."
        )
    return answer(STATUS_MISMATCH, reason, rows, off_by_one=hint, **extra)
