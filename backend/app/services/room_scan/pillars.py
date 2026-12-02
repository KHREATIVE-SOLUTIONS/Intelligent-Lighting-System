"""
Pillars in a stored room
========================

A club has columns standing in the room: they block beams and sightlines, and
a programming-ready model of the room needs them (docs/ROOM_SCAN.md, slice
45). They are one more list of the stored shell, `pillars`, read from a scan
(extract.find_pillars) and added, changed and deleted by hand here.

One pillar:

    { name, shape: "round" | "box", center_x, center_z,
      radius                      round only, metres to its face
      width, depth, heading_deg   box only: width along the heading, depth square to it
      base_height                 how far above the floor it starts (0: on the floor)
      height                      optional: how tall it is from its base. Left out,
                                  it reaches the ceiling, whatever the ceiling is
      suggested, basis, added_by_hand }

The rig's axes, as every item of the shell: metres, X across, Z in depth with
-Z upstage, Y up. So a pillar's place on the plan is `center_x` and
`center_z`, as a raised area's is.

Pure, as edit.py is: a shell goes in and a new one comes out, so the room's
own undo (edit_undo.py) takes a pillar edit back with the rest.

Pillars are kept out of edit.KINDS on purpose. Every reader that goes through
KINDS (a scan applied again, the carry-over of lost names, what a truss
carries) has rules for raised areas, lines and rings that do not fit a
pillar, and a pillar record shaped like a ring's would be matched as one.

Nothing moves a pillar but a person. Since slice 49 **adding or changing a
pillar slides a fixture standing inside it clear of it**, and so does a scan
applied with its fixtures (`fixtures_out_of_pillars`); deleting one moves
nothing. Since slice 46 a scan's suggested moves
(suggest.py) keep a template guess out of a pillar: `clear_of_pillars` here.
Since slice 47 every other way the server places a fixture (a drag saved
through the position route, a flash-and-tap tap, a truss carrying its
fixtures, a library patch, a duplicate) asks `place_clear_of_pillars`.
Since slice 48 so do flash-and-tap's row fit, mirror and trim height, a room
scan's undo, and a fixture added or typed through the generic fixture routes.
Batch-update does not: the editor's undo and redo must put back exactly what was.
"""

import copy
import math
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from app.services.room_scan.edit import (
    ADDED_BY_HAND, ANY_ROOM_HEIGHT_MAX_M, BASE_MAX_M, ITEMS_MAX, MOVED_BY_HAND, NAME_BY_HAND, RESIZED_BY_HAND,
    ShellEditError, _metres, _mm, _number, clean_heading, clean_name,
)

KIND = "pillars"
WHAT = "pillar"
SHAPES: Tuple[str, ...] = ("round", "box")

# Limits, in metres. A scan only reports a pillar 0.2 m to 1.5 m across
# (extract.PILLAR_MIN_ACROSS, PILLAR_MAX_ACROSS); by hand a little more either way.
RADIUS_MIN_M = 0.05
RADIUS_MAX_M = 1.5
SIDE_MIN_M = 0.1
SIDE_MAX_M = 3.0
HEIGHT_MIN_M = 0.5

# Points round a round pillar's face asked of the walls.
ROUND_SAMPLES = 16

# Scanned pillars a person deleted: one small record each, so a scan applied
# again leaves them out. Its own list, not edit.DELETED_KEY: a pillar's record
# would read as a ring's there (keep_edits.py).
DELETED_PILLARS_KEY = "deleted_pillars"
# A pillar of a new reading this near (centre to centre) to one of the old room
# is the same pillar.
SAME_PILLAR_M = 0.5


# ---------------------------------------------------------------------------
# Reading a pillar
# ---------------------------------------------------------------------------

def pillar_shape(item: Any) -> Optional[str]:
    """"round" or "box" for a pillar whose numbers are all there; None for one that cannot be drawn."""
    if not isinstance(item, dict):
        return None
    if not (_number(item.get("center_x")) and _number(item.get("center_z"))):
        return None
    shape = item.get("shape")
    if shape == "round":
        return "round" if _number(item.get("radius")) and item["radius"] > 0 else None
    if shape == "box":
        return "box" if all(_number(item.get(key)) and item[key] > 0 for key in ("width", "depth")) else None
    return None


def pillar_heading(item: Dict[str, Any]) -> float:
    stored = item.get("heading_deg")
    return clean_heading(float(stored)) if _number(stored) and abs(stored) <= 360.0 else 0.0


def pillar_points(item: Any) -> List[Tuple[float, float]]:
    """The middle of a pillar and points round its face on the plan; none when its numbers are missing."""
    shape = pillar_shape(item)
    if shape is None:
        return []
    cx, cz = float(item["center_x"]), float(item["center_z"])
    if shape == "round":
        r = float(item["radius"])
        return [(cx, cz)] + [
            (cx + r * math.cos(2 * math.pi * k / ROUND_SAMPLES), cz + r * math.sin(2 * math.pi * k / ROUND_SAMPLES))
            for k in range(ROUND_SAMPLES)
        ]
    half_w, half_d = float(item["width"]) / 2.0, float(item["depth"]) / 2.0
    radians = math.radians(pillar_heading(item))
    cos, sin = math.cos(radians), math.sin(radians)
    # Its four corners and the middle of each side, turned to its heading.
    around = [(-1, -1), (0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0)]
    return [(cx, cz)] + [
        (cx + u * half_w * cos - v * half_d * sin, cz + u * half_w * sin + v * half_d * cos) for u, v in around
    ]


def pillar_base(item: Dict[str, Any]) -> float:
    base = item.get("base_height")
    return float(base) if _number(base) and base > 0 else 0.0


def pillar_top(shell: Optional[Dict[str, Any]], item: Dict[str, Any]) -> Optional[float]:
    """How high its top is above the floor: its base and height, or the ceiling for one with no height."""
    if _number(item.get("height")) and item["height"] > 0:
        return pillar_base(item) + float(item["height"])
    room = shell.get("room") if isinstance(shell, dict) and isinstance(shell.get("room"), dict) else {}
    ceiling = room.get("height")
    return float(ceiling) if _number(ceiling) and ceiling > 0 else None


# ---------------------------------------------------------------------------
# Keeping a fixture's suggested place out of a pillar (slice 46)
# ---------------------------------------------------------------------------

# How far clear of a pillar's face a suggested place is kept: room for a clamp
# or a stand beside it. The frontend's palette click keeps the same
# (pillars.ts, PILLAR_CLEARANCE).
PILLAR_CLEARANCE_M = 0.15
# A nudge goes this little past the edge, so rounding to the millimetre cannot put it back.
PAST_EDGE_M = 0.002


def usable_pillars(shell: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The stored pillars whose numbers are all there."""
    if not isinstance(shell, dict):
        return []
    return [item for item in (shell.get(KIND) or []) if pillar_shape(item) is not None]


def _local(item: Dict[str, Any], x: float, z: float) -> Tuple[float, float, float, float]:
    """(u, v, cos, sin): a place in a box pillar's own frame, as pillar_points turns it."""
    radians = math.radians(pillar_heading(item))
    cos, sin = math.cos(radians), math.sin(radians)
    dx, dz = x - float(item["center_x"]), z - float(item["center_z"])
    return dx * cos + dz * sin, -dx * sin + dz * cos, cos, sin


def pillar_holding(
    shell: Optional[Dict[str, Any]], x: float, y: float, z: float, margin: float = PILLAR_CLEARANCE_M,
) -> Optional[Dict[str, Any]]:
    """The pillar whose footprint, grown by `margin`, holds (x, z) at height y; None for none.

    A place above a pillar's top or below its base is not in it: a fixture can
    hang over a short column.
    """
    for item in usable_pillars(shell):
        top = pillar_top(shell, item)
        if y < pillar_base(item) or (top is not None and y > top):
            continue
        if _in_footprint(item, x, z, margin):
            return item
    return None


def _in_footprint(item: Dict[str, Any], x: float, z: float, margin: float) -> bool:
    if item["shape"] == "round":
        return math.hypot(x - float(item["center_x"]), z - float(item["center_z"])) < float(item["radius"]) + margin
    u, v, _, _ = _local(item, x, z)
    return abs(u) < float(item["width"]) / 2.0 + margin and abs(v) < float(item["depth"]) / 2.0 + margin


def _across_span(item: Dict[str, Any], z: float, margin: float) -> Optional[Tuple[float, float]]:
    """Where, along X at this depth, the grown footprint is; None if the line misses it."""
    cx, cz = float(item["center_x"]), float(item["center_z"])
    if item["shape"] == "round":
        reach = float(item["radius"]) + margin
        if abs(z - cz) >= reach:
            return None
        half = math.sqrt(reach * reach - (z - cz) ** 2)
        return cx - half, cx + half
    # x = cx + s: u = s cos + dz sin, v = -s sin + dz cos, each held inside its half.
    _, _, cos, sin = _local(item, cx, z)
    dz = z - cz
    low, high = -math.inf, math.inf
    for along, offset, half in ((cos, dz * sin, float(item["width"]) / 2.0 + margin),
                                (-sin, dz * cos, float(item["depth"]) / 2.0 + margin)):
        if abs(along) < 1e-12:
            if abs(offset) >= half:
                return None
            continue
        a, b = (-half - offset) / along, (half - offset) / along
        low, high = max(low, min(a, b)), min(high, max(a, b))
    return (cx + low, cx + high) if low < high else None


def _nearest_outside(item: Dict[str, Any], x: float, z: float, margin: float) -> Tuple[float, float]:
    """The nearest place outside one pillar's grown footprint, any way round."""
    cx, cz = float(item["center_x"]), float(item["center_z"])
    if item["shape"] == "round":
        reach = float(item["radius"]) + margin + PAST_EDGE_M
        away = math.hypot(x - cx, z - cz)
        if away < 1e-9:
            return cx, cz + reach
        return cx + (x - cx) / away * reach, cz + (z - cz) / away * reach
    u, v, cos, sin = _local(item, x, z)
    half_u, half_v = float(item["width"]) / 2.0 + margin, float(item["depth"]) / 2.0 + margin
    if half_u - abs(u) <= half_v - abs(v):
        u = math.copysign(half_u + PAST_EDGE_M, u if u else 1.0)
    else:
        v = math.copysign(half_v + PAST_EDGE_M, v if v else 1.0)
    return cx + u * cos - v * sin, cz + u * sin + v * cos


def clear_of_pillars(
    shell: Optional[Dict[str, Any]], x: float, y: float, z: float,
    allowed: Callable[[float, float], bool], margin: float = PILLAR_CLEARANCE_M,
) -> Optional[Tuple[float, float]]:
    """A place for a fixture standing inside a pillar: (x, z) outside every pillar, or None for none.

    Slid along X first, at its own depth and height, the nearer way: a row
    across the room keeps its line and its depth, so the scan's next reading
    of the row finds it where it would put it and moves nothing. Only where
    `allowed` (the walls) refuses both ways is the nearest place any way round
    taken. Pillars standing close together are each stepped past in turn.
    """
    def free(px: float, pz: float) -> bool:
        return pillar_holding(shell, px, y, pz, margin) is None and allowed(px, pz)

    holding = pillar_holding(shell, x, y, z, margin)
    if holding is None:
        return None
    tries: List[Tuple[float, float]] = []
    for sense in (-1.0, 1.0):
        px = x
        for _ in range(8):
            item = pillar_holding(shell, px, y, z, margin)
            if item is None:
                break
            span = _across_span(item, z, margin)
            if span is None:
                break
            px = (span[0] - PAST_EDGE_M) if sense < 0 else (span[1] + PAST_EDGE_M)
        if free(px, z):
            tries.append((px, z))
    if tries:
        return min(tries, key=lambda spot: abs(spot[0] - x))
    px, pz = x, z
    for _ in range(8):
        item = pillar_holding(shell, px, y, pz, margin)
        if item is None:
            break
        px, pz = _nearest_outside(item, px, pz, margin)
    return (px, pz) if free(px, pz) else None


# ---------------------------------------------------------------------------
# Keeping any placed fixture out of a pillar (slice 47)
# ---------------------------------------------------------------------------

def inside_room_walls(shell: Optional[Dict[str, Any]]) -> Callable[[float, float], bool]:
    """Whether a place on the plan is inside the stored room's walls: its outline, or its box.

    A room with no walls stored allows anywhere: there is nothing to keep
    a place inside.
    """
    from app.services.room_scan.outline_edit import inside, room_corners  # outline_edit reads pillars too

    try:
        corners, _ = room_corners(shell)
    except ShellEditError:
        return lambda x, z: True
    return lambda x, z: inside(corners, x, z)


def place_clear_of_pillars(
    shell: Optional[Dict[str, Any]], x: float, y: float, z: float,
    allowed: Optional[Callable[[float, float], bool]] = None,
) -> Tuple[float, float, Optional[str], bool]:
    """(x, z, the pillar it stood in or None, whether it is clear) for one fixture put at (x, y, z).

    Slice 47: every way of placing a fixture asks this. A place outside
    every pillar comes back as it was, with no name, so a second run moves
    nothing. One inside a pillar (grown by PILLAR_CLEARANCE_M, between its
    base and its top) is slid clear of it by `clear_of_pillars`, inside the
    walls and wherever `allowed` lets it, and comes back to the millimetre
    with the pillar's name. Where there is no such place it comes back
    where it was, named, and `clear` is False.
    """
    holding = pillar_holding(shell, x, y, z)
    if holding is None:
        return x, z, None, True
    walls = inside_room_walls(shell)

    def free(px: float, pz: float) -> bool:
        return walls(px, pz) and (allowed is None or allowed(px, pz))

    clear = clear_of_pillars(shell, x, y, z, free)
    if clear is None:
        return x, z, pillar_name(holding), False
    return round(clear[0], 3) + 0.0, round(clear[1], 3) + 0.0, pillar_name(holding), True


def slide_fixture_clear_of_pillars(shell: Optional[Dict[str, Any]], fixture: Any) -> Optional[str]:
    """Slide one fixture record standing inside a pillar clear of it, inside the walls (slice 48).

    For the routes that add or change a single fixture and have no words of
    their own to say it with. Returns the pillar's name when it was slid; a
    place already clear, or one with no clear place, is left exactly as it is.
    """
    if not usable_pillars(shell):
        return None
    x, z, pillar, clear = place_clear_of_pillars(
        shell, float(fixture.position_x or 0.0), float(fixture.position_y or 0.0), float(fixture.position_z or 0.0),
    )
    if pillar is None or not clear:
        return None
    fixture.position_x, fixture.position_z = x, z
    return pillar


def _fixture_name(fixture: Any) -> str:
    fixture_id = getattr(fixture, "id", None)
    return getattr(fixture, "name", None) or f"Fixture {fixture_id}"


def fixtures_out_of_pillars(
    shell: Optional[Dict[str, Any]], fixtures: Sequence[Any], items: Optional[Sequence[Dict[str, Any]]] = None,
) -> Tuple[List[Dict[str, Any]], List[Tuple[str, str]]]:
    """Slice 49: (moves for the fixtures standing inside a pillar, (fixture, pillar) for any with nowhere to go).

    For a pillar added or changed by hand (`items`, the pillars just touched)
    or a room a scan stores (`items` None: every pillar of `shell`). A fixture
    whose place is inside one of them (its footprint grown by
    PILLAR_CLEARANCE_M, between its base and its top) is slid clear of every
    pillar of `shell` by `place_clear_of_pillars`, inside the walls: the same
    rule as every placement path since slice 47. Nothing is written.

    Each move is carry.py's shape, {rig_fixture_id, name, from, to,
    clear_of}, `from` the fixture's values exactly as stored and `to` the same
    but for X and Z, so `apply_moves` writes it and the room's Undo
    (`put_back`) takes it back exactly. A fixture already clear is not in
    either list, so a room with no pillars, or none in the way, gives nothing.
    """
    if not usable_pillars(shell):
        return [], []
    touched = shell if items is None else {**shell, KIND: list(items)}
    if not usable_pillars(touched):
        return [], []
    moves: List[Dict[str, Any]] = []
    stuck: List[Tuple[str, str]] = []
    for fixture in fixtures:
        x = float(getattr(fixture, "position_x", None) or 0.0)
        y = float(getattr(fixture, "position_y", None) or 0.0)
        z = float(getattr(fixture, "position_z", None) or 0.0)
        if pillar_holding(touched, x, y, z) is None:
            continue
        to_x, to_z, pillar, clear = place_clear_of_pillars(shell, x, y, z)
        if pillar is None:
            continue
        if not clear:
            stuck.append((_fixture_name(fixture), pillar))
            continue
        came_from = {
            "x": getattr(fixture, "position_x", None), "y": getattr(fixture, "position_y", None),
            "z": getattr(fixture, "position_z", None), "rotation_y": getattr(fixture, "rotation_y", None),
        }
        moves.append({
            "rig_fixture_id": getattr(fixture, "id", None),
            "name": _fixture_name(fixture),
            "from": came_from,
            "to": {**came_from, "x": to_x, "z": to_z},
            "clear_of": pillar,
        })
    return moves, stuck


def standing_notes(moves: Sequence[Dict[str, Any]], stuck: List[Tuple[str, str]]) -> List[str]:
    """Words for `fixtures_out_of_pillars`: "Pillar 1: 1 fixture standing inside it was slid clear of it: Spot 3."."""
    moved: Dict[str, List[str]] = {}
    for move in moves:
        moved.setdefault(move["clear_of"], []).append(move["name"])
    return pillar_notes(moved, stuck, stood="standing inside it")


def pillar_notes(
    moved: Dict[str, List[str]], stuck: List[Tuple[str, str]], stood: str = "that would have stood inside it",
) -> List[str]:
    """Words for what `place_clear_of_pillars` did across a set of fixtures.

    `moved` is pillar name to the fixtures slid clear of it; `stuck` is
    (fixture, pillar) for any left inside one with nowhere clear to go.
    `stood` says how they were in it: about to be, or already (slice 49).
    """
    notes = []
    for pillar, names in moved.items():
        if not names:
            continue
        shown = ", ".join(names[:6]) + (f" and {len(names) - 6} more" if len(names) > 6 else "")
        notes.append(
            f"{pillar}: {len(names)} fixture{'s' if len(names) != 1 else ''} {stood} "
            f"{'were' if len(names) != 1 else 'was'} slid clear of it: {shown}."
        )
    for name, pillar in stuck:
        notes.append(f"{name} is inside {pillar} and has no clear place inside the walls: it was left there.")
    return notes


def _ceiling(shell: Dict[str, Any]) -> Optional[float]:
    room = shell.get("room") if isinstance(shell.get("room"), dict) else {}
    value = room.get("height")
    return float(value) if _number(value) and value > 0 else None


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

def _scanned(shell: Optional[Dict[str, Any]]) -> None:
    if not isinstance(shell, dict) or shell.get("source") != "scan":
        raise ShellEditError(404, "This rig has no scanned room stored, so there is nothing to edit.")


def _find(shell: Optional[Dict[str, Any]], index: int) -> Dict[str, Any]:
    _scanned(shell)
    items = shell.get(KIND)
    count = len(items) if isinstance(items, list) else 0
    if index < 0 or index >= count or not isinstance(items[index], dict):
        raise ShellEditError(
            404,
            f"The stored room has no pillar number {index + 1} (it has {count}). "
            "It may have been changed elsewhere: load the rig again.",
        )
    return items[index]


def _numbers(given: Dict[str, Any]) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for key, value in given.items():
        if value is None:
            continue
        if not _number(value):
            words = "degrees" if key == "heading_deg" else "metres"
            raise ShellEditError(422, f"A pillar's {key.replace('_', ' ')} must be a number of {words}.")
        out[key] = float(value)
    return out


def _in_range(key: str, value: float, least: float, most: float) -> float:
    value = _mm(value)
    if value < least - 1e-9 or value > most + 1e-9:
        raise ShellEditError(
            422,
            f"A pillar's {key.replace('_', ' ')} must be between {_metres(least)} m and {_metres(most)} m; "
            f"{_metres(value)} m is not.",
        )
    return value


def _inside_walls(shell: Dict[str, Any], item: Dict[str, Any]) -> None:
    """Refuse a pillar any part of which is beyond a wall. Nothing is held: a pillar is where a person says."""
    from app.services.room_scan.outline_edit import room_corners, within_walls  # outline_edit reads pillars too

    try:
        corners, _ = room_corners(shell)
    except ShellEditError:
        # A room with no walls stored has nothing to keep a pillar inside.
        return
    out = [point for point in pillar_points(item) if not within_walls(corners, *point)]
    if out:
        raise ShellEditError(
            422,
            f"That would put {'the middle of the pillar' if out[0] == pillar_points(item)[0] else 'part of the pillar'} "
            "outside the walls. A pillar stands inside the room: move it in, or make it smaller.",
        )


def _top_under_ceiling(shell: Dict[str, Any], item: Dict[str, Any]) -> None:
    ceiling = _ceiling(shell)
    if ceiling is None:
        return
    base = pillar_base(item)
    if base > ceiling - HEIGHT_MIN_M + 1e-9:
        raise ShellEditError(
            422,
            f"A pillar starting {_metres(base)} m above the floor would leave less than {_metres(HEIGHT_MIN_M)} m "
            f"under the ceiling at {_metres(ceiling)} m. Give it a lower base.",
        )
    top = pillar_top(shell, item)
    if top is not None and top > ceiling + 1e-9:
        raise ShellEditError(
            422,
            f"That would put the top of the pillar {_metres(top)} m above the floor, and the ceiling is at "
            f"{_metres(ceiling)} m. Give it a lower base or a lower height, or leave the height out to reach the ceiling.",
        )


def _set_height(shell: Dict[str, Any], item: Dict[str, Any], value: float) -> None:
    """A height that reaches the ceiling (to the millimetre) is stored as none: it then follows the ceiling."""
    ceiling = _ceiling(shell)
    most = (ceiling - pillar_base(item)) if ceiling is not None else ANY_ROOM_HEIGHT_MAX_M
    value = _in_range("height", value, HEIGHT_MIN_M, max(HEIGHT_MIN_M, most))
    if ceiling is not None and abs(value - (ceiling - pillar_base(item))) < 0.0005:
        item.pop("height", None)
    else:
        item["height"] = value


def _shape_it(item: Dict[str, Any], shape: str, sizes: Dict[str, float]) -> None:
    """Write the size fields of one shape, taking over the other shape's size where none is given."""
    if shape == "round":
        if "radius" in sizes:
            radius = sizes["radius"]
        elif _number(item.get("radius")):
            radius = float(item["radius"])
        elif _number(item.get("width")) and _number(item.get("depth")):
            radius = max(float(item["width"]), float(item["depth"])) / 2.0
        else:
            raise ShellEditError(422, "A round pillar needs a radius, in metres.")
        item["radius"] = _in_range("radius", radius, RADIUS_MIN_M, RADIUS_MAX_M)
        for key in ("width", "depth", "heading_deg"):
            item.pop(key, None)
    else:
        had_radius = float(item["radius"]) if _number(item.get("radius")) else None
        for key in ("width", "depth"):
            if key in sizes:
                value = sizes[key]
            elif _number(item.get(key)):
                value = float(item[key])
            elif had_radius is not None:
                value = 2.0 * had_radius
            else:
                raise ShellEditError(422, "A box pillar needs a width and a depth, in metres.")
            item[key] = _in_range(key, value, SIDE_MIN_M, SIDE_MAX_M)
        heading = clean_heading(sizes["heading_deg"]) if "heading_deg" in sizes else pillar_heading(item)
        item["heading_deg"] = heading
        item.pop("radius", None)
    item["shape"] = shape


def _refuse_other_fields(extra: Dict[str, Any]) -> None:
    given = [key for key, value in extra.items() if value is not None]
    if given:
        raise ShellEditError(
            422,
            f"A pillar has no {given[0].replace('_', ' ')} to set. It takes: name, shape, center_x, center_z, "
            "radius (round), width, depth and heading (box), height and base height.",
        )


# ---------------------------------------------------------------------------
# Adding, changing and deleting
# ---------------------------------------------------------------------------

def add_pillar(
    shell: Optional[Dict[str, Any]],
    name: Optional[str] = None,
    shape: Optional[str] = None,
    center_x: Optional[float] = None,
    center_z: Optional[float] = None,
    radius: Optional[float] = None,
    width: Optional[float] = None,
    depth: Optional[float] = None,
    heading_deg: Optional[float] = None,
    height: Optional[float] = None,
    base_height: Optional[float] = None,
    **extra: Any,
) -> Tuple[Dict[str, Any], Dict[str, Any], int]:
    """(the shell with one more pillar, that pillar, its place in the list). The shell given is not changed.

    `shape` is "round" (with a `radius`) or "box" (with a `width` and a
    `depth`, and a `heading_deg` when it does not stand square to the room);
    round when left out. Its whole footprint must be inside the walls. It
    stands on the floor unless a `base_height` is given, and reaches the
    ceiling unless a `height` is given.
    """
    _scanned(shell)
    _refuse_other_fields(extra)
    shape = shape or "round"
    if shape not in SHAPES:
        raise ShellEditError(422, f"A pillar is one of: {', '.join(SHAPES)}.")
    if center_x is None or center_z is None:
        raise ShellEditError(422, "Say where its middle goes: center_x and center_z, in metres.")
    sizes = _numbers({
        "center_x": center_x, "center_z": center_z, "radius": radius, "width": width, "depth": depth,
        "heading_deg": heading_deg, "height": height, "base_height": base_height,
    })
    if shape == "round" and (width is not None or depth is not None):
        raise ShellEditError(422, "A round pillar takes a radius, not a width or a depth.")
    if shape == "box" and radius is not None:
        raise ShellEditError(422, "A box pillar takes a width and a depth, not a radius.")

    edited = copy.deepcopy(shell)
    stored = edited.get(KIND)
    items: List[Any] = list(stored) if isinstance(stored, list) else []
    if len(items) >= ITEMS_MAX:
        raise ShellEditError(
            409, f"The stored room already has {len(items)} pillars, which is as many as it can hold. Delete one first."
        )
    item: Dict[str, Any] = {
        "name": clean_name(name) if name is not None else f"Pillar {len(items) + 1}",
        "center_x": _mm(sizes["center_x"]), "center_z": _mm(sizes["center_z"]),
        "base_height": _in_range("base_height", sizes.get("base_height", 0.0), 0.0, BASE_MAX_M),
    }
    _shape_it(item, shape, sizes)
    if "height" in sizes:
        _set_height(edited, item, sizes["height"])
    _top_under_ceiling(edited, item)
    _inside_walls(edited, item)
    item.update({"suggested": False, "added_by_hand": True, "basis": ADDED_BY_HAND})
    items.append(item)
    edited[KIND] = items
    return edited, item, len(items) - 1


def _mark(item: Dict[str, Any], mark: str) -> None:
    item["suggested"] = False
    basis = str(item.get("basis") or "").strip()
    if mark not in basis:
        item["basis"] = f"{basis} {mark}".strip()


def edit_pillar(
    shell: Optional[Dict[str, Any]],
    index: int,
    name: Optional[str] = None,
    shape: Optional[str] = None,
    center_x: Optional[float] = None,
    center_z: Optional[float] = None,
    radius: Optional[float] = None,
    width: Optional[float] = None,
    depth: Optional[float] = None,
    heading_deg: Optional[float] = None,
    height: Optional[float] = None,
    base_height: Optional[float] = None,
    **extra: Any,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """(the shell with one pillar changed, that pillar). The shell given is not changed. Anything left out is kept.

    A shape changed with no size given takes its size from the other shape
    (a round pillar 0.3 m in radius becomes a box 0.6 m by 0.6 m). A height
    that reaches the ceiling is stored as none, so the pillar follows the
    ceiling. Whatever is changed, the whole footprint must still be inside
    the walls and its top under the ceiling, or nothing is.
    """
    _find(shell, index)
    _refuse_other_fields(extra)
    if shape is not None and shape not in SHAPES:
        raise ShellEditError(422, f"A pillar is one of: {', '.join(SHAPES)}.")
    sizes = _numbers({
        "center_x": center_x, "center_z": center_z, "radius": radius, "width": width, "depth": depth,
        "heading_deg": heading_deg, "height": height, "base_height": base_height,
    })
    if name is None and shape is None and not sizes:
        raise ShellEditError(422, "Nothing to change: give a name, a shape, a centre, a size, a height or a base height.")

    edited = copy.deepcopy(shell)
    item = edited[KIND][index]
    before = copy.deepcopy(item)
    now_shape = shape or pillar_shape(item) or ("box" if "width" in sizes or "depth" in sizes else "round")
    if now_shape == "round" and ("width" in sizes or "depth" in sizes):
        raise ShellEditError(422, "A round pillar takes a radius, not a width or a depth. Make it a box first.")
    if now_shape == "box" and "radius" in sizes:
        raise ShellEditError(422, "A box pillar takes a width and a depth, not a radius. Make it round first.")
    if now_shape == "round" and "heading_deg" in sizes:
        raise ShellEditError(422, "A round pillar has no heading to set.")

    if name is not None:
        item["name"] = clean_name(name)
        if item["name"] != before.get("name"):
            _mark(item, NAME_BY_HAND)
    for key in ("center_x", "center_z"):
        if key in sizes:
            item[key] = _mm(sizes[key])
    if "base_height" in sizes:
        item["base_height"] = _in_range("base_height", sizes["base_height"], 0.0, BASE_MAX_M)
    if shape is not None or any(key in sizes for key in ("radius", "width", "depth", "heading_deg")):
        _shape_it(item, now_shape, sizes)
    if "height" in sizes:
        _set_height(edited, item, sizes["height"])
    _top_under_ceiling(edited, item)
    _inside_walls(edited, item)

    moved = any(before.get(key) != item.get(key) for key in ("center_x", "center_z"))
    resized = any(
        before.get(key) != item.get(key)
        for key in ("shape", "radius", "width", "depth", "heading_deg", "height", "base_height")
    )
    if moved:
        _mark(item, MOVED_BY_HAND)
    if resized:
        _mark(item, RESIZED_BY_HAND)
    if not moved and not resized and item.get("name") == before.get("name"):
        # Nothing actually changed: what it had is kept to the last digit.
        return shell, before
    return edited, item


def delete_pillar(shell: Optional[Dict[str, Any]], index: int) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """(the shell without one pillar, the pillar taken out). The ones after it move up one place.

    A pillar the scan read leaves a record (`deleted_pillars`: its name and
    middle), so a scan applied again does not bring it back. One added by
    hand leaves none.
    """
    _find(shell, index)
    edited = copy.deepcopy(shell)
    removed = edited[KIND].pop(index)
    if removed.get("added_by_hand") is not True and pillar_shape(removed) is not None:
        had = edited.get(DELETED_PILLARS_KEY)
        records = [one for one in had if isinstance(one, dict)] if isinstance(had, list) else []
        records.append({
            "name": pillar_name(removed), "center_x": removed["center_x"], "center_z": removed["center_z"],
        })
        edited[DELETED_PILLARS_KEY] = records[-ITEMS_MAX:]
    return edited, removed


# ---------------------------------------------------------------------------
# Words
# ---------------------------------------------------------------------------

def pillar_name(item: Dict[str, Any]) -> str:
    name = item.get("name")
    return name if isinstance(name, str) and name.strip() else "The pillar"


def pillar_words(before: Dict[str, Any], after: Dict[str, Any]) -> Optional[str]:
    """What an edit did to a pillar, for the room's Undo ("Pillar 2 moved and resized"); None for no change."""
    if before == after:
        return None
    done: List[str] = []
    if before.get("name") != after.get("name"):
        done.append("renamed")
    if any(before.get(key) != after.get(key) for key in ("center_x", "center_z")):
        done.append("moved")
    if before.get("shape") != after.get("shape"):
        done.append(f"made {'round' if after.get('shape') == 'round' else 'a box'}")
    if any(before.get(key) != after.get(key) for key in ("radius", "width", "depth", "height", "base_height")):
        done.append("resized")
    if before.get("shape") == after.get("shape") == "box" and before.get("heading_deg") != after.get("heading_deg"):
        done.append("turned")
    if not done:
        done.append("changed")
    words = done[0] if len(done) == 1 else f"{', '.join(done[:-1])} and {done[-1]}"
    return f"{pillar_name(before)} {words}"


def describe(item: Dict[str, Any]) -> str:
    """A pillar in a few words: "round, 0.4 m across" or "a box 0.6 m by 0.4 m"."""
    if item.get("shape") == "round":
        return f"round, {_metres(2 * float(item['radius']))} m across"
    return f"a box {_metres(float(item['width']))} m by {_metres(float(item['depth']))} m"


# ---------------------------------------------------------------------------
# A scan applied again
# ---------------------------------------------------------------------------

def keep_hand_pillars(
    old_shell: Optional[Dict[str, Any]], new_shell: Dict[str, Any],
) -> Tuple[Dict[str, Any], List[str]]:
    """(the new reading with the pillars a person set kept, a sentence for each thing done). Pure.

    Of the room this reading replaces:

    - a pillar **added by hand** is kept, and a pillar of the reading within
      0.5 m of it is left out (it is the same one);
    - a scanned pillar **changed by hand** (moved, resized, renamed) is kept as
      the person left it, in place of the reading's within 0.5 m of where it
      now stands;
    - a scanned pillar a person **deleted** stays deleted: the reading's within
      0.5 m of its record is left out, and the record is kept;
    - one kept that the new walls leave outside is still kept, and said.

    Scanned pillars nobody touched are the new reading's.
    """
    if not isinstance(old_shell, dict) or old_shell.get("source") != "scan":
        return new_shell, []
    old = [item for item in (old_shell.get(KIND) or []) if pillar_shape(item) is not None]
    records = [one for one in (old_shell.get(DELETED_PILLARS_KEY) or []) if isinstance(one, dict)
               and _number(one.get("center_x")) and _number(one.get("center_z"))]
    hand = [item for item in old if item.get("added_by_hand") is True or item.get("suggested") is False]
    if not hand and not records:
        return new_shell, []

    def near(item: Dict[str, Any], x: float, z: float) -> bool:
        return math.hypot(float(item["center_x"]) - x, float(item["center_z"]) - z) <= SAME_PILLAR_M

    notes: List[str] = []
    found = [item for item in (new_shell.get(KIND) or []) if isinstance(item, dict)]
    kept: List[Dict[str, Any]] = []
    for item in found:
        if pillar_shape(item) is None:
            kept.append(item)
            continue
        if any(near(item, one["center_x"], one["center_z"]) for one in records):
            notes.append(f"{pillar_name(item)} of this reading was left out: a person deleted the pillar there.")
            continue
        if any(near(item, other["center_x"], other["center_z"]) for other in hand):
            continue
        kept.append(item)
    for item in hand:
        kept.append(copy.deepcopy(item))
        notes.append(
            f"{pillar_name(item)} ({describe(item)}) was "
            f"{'added' if item.get('added_by_hand') is True else 'set'} by hand and was kept."
        )
    shell = dict(new_shell)
    shell[KIND] = kept
    if records:
        shell[DELETED_PILLARS_KEY] = copy.deepcopy(records)
    try:
        from app.services.room_scan.outline_edit import room_corners, within_walls

        corners, _ = room_corners(shell)
        for item in hand:
            if any(not within_walls(corners, *point) for point in pillar_points(item)):
                notes.append(f"{pillar_name(item)} is outside the new walls. Move it in Edit Room, or delete it.")
    except ShellEditError:
        pass
    return shell, notes
