"""
Undoing a room scan's fixture moves
===================================

Applying a scan moves a rig's unconfirmed template guesses (suggest.py). The
endpoint records, for each fixture it moved, where it was and where it went, so
the move can be taken back.

An undo only ever takes back what the scan did. A fixture is put back only if
it is still exactly what the scan left: a template guess nobody has confirmed,
standing where the scan put it. Anything a person has done to it since (tapped
in flash-and-tap, confirmed, dragged, fitted between two taps, moved in the
layout view, or removed from the rig) is left alone and reported, with the
reason.

Backlog #74: the record also keeps the fixtures the scan slid out of its
pillars (`pillar_slides`). They are not template guesses, so they are not
planned here: the caller puts them back to exactly their `from` with
carry.put_back, the function the room's own Undo uses for a pillar's slides.

    record = record_moves(previous_record, moved, file)   # at apply
    plan   = plan_undo(rig.fixtures, record)              # read-only
    restore(plan)                                         # writes the fixtures

Pure apart from `restore`, which sets attributes on the fixtures it is given.
Nothing here touches the database session, the engine or a device.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services.venue_import.apply import position_source

from .pillars import pillar_notes, place_clear_of_pillars
from .suggest import TAG_SCAN_HINT, movable

# Two positions closer than this are the same position: stored values are
# rounded to the millimetre on their way through the API.
SAME_PLACE_M = 0.005

Point = Tuple[float, float, float]

# Kept in an entry only when the scan also turned the fixture (slice 27).
ROTATION_BEFORE = "rotation_y_before"
ROTATION_AFTER = "rotation_y_after"
# Two headings closer than this are the same heading.
SAME_TURN_DEG = 0.01

# Backlog #74: the fixtures an apply slid out of its pillars, beside `moves` in the record.
PILLAR_SLIDES = "pillar_slides"

SOURCE_WORDS = {
    "tap": "it was tapped or dragged into place since",
    "confirmed": "its position was confirmed since",
    "row_fit": "it was fitted between two tapped ends since",
}


def _point(p: Point) -> Dict[str, float]:
    return {"x": p[0], "y": p[1], "z": p[2]}


def _unpoint(value: Any) -> Optional[Point]:
    try:
        return (float(value["x"]), float(value["y"]), float(value["z"]))
    except (KeyError, TypeError, ValueError):
        return None


def _position(fixture: Any) -> Point:
    return (
        float(getattr(fixture, "position_x", 0.0) or 0.0),
        float(getattr(fixture, "position_y", 0.0) or 0.0),
        float(getattr(fixture, "position_z", 0.0) or 0.0),
    )


def _same_place(a: Point, b: Point) -> bool:
    return all(abs(x - y) <= SAME_PLACE_M for x, y in zip(a, b))


def _merged_slides(
    previous: Optional[Dict[str, Any]], slides: Optional[Sequence[Dict[str, Any]]],
) -> List[Dict[str, Any]]:
    """Backlog #74: the pillar slides of this apply over those an earlier one recorded.

    Each is the apply answer's `pillar_slides` entry (carry.py's shape:
    rig_fixture_id, name, from, to, clear_of). A fixture both slid keeps the
    place it stood before either (the earlier `from`) and where it stands now
    (the later `to`), so one undo takes it all the way back, but only where the
    second slide started where the first left it: one a person moved in
    between goes back only as far as where they put it.
    """
    def chained(before: Dict[str, Any], after: Dict[str, Any]) -> bool:
        left, started = _unpoint(before.get("to")), _unpoint(after.get("from"))
        return left is not None and started is not None and _same_place(left, started)

    earlier = {
        entry.get("rig_fixture_id"): entry
        for entry in ((previous or {}).get(PILLAR_SLIDES) or [])
        if isinstance(entry, dict)
    }
    entries: List[Dict[str, Any]] = []
    for slide in slides or []:
        before = earlier.pop(slide.get("rig_fixture_id"), None)
        entry = dict(slide)
        if before and isinstance(before.get("from"), dict) and chained(before, slide):
            entry["from"] = dict(before["from"])
        entries.append(entry)
    entries.extend(earlier.values())
    return entries


def record_moves(
    previous: Optional[Dict[str, Any]],
    moved: Sequence[Dict[str, Any]],
    file: str,
    slides: Optional[Sequence[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """The undo record after an apply that moved `moved`.

    Each entry of `moved` is {rig_fixture_id, name, from, to, tags_before},
    with from and to as (x, y, z).

    A second scan applied over the first does not forget the first: a fixture
    both moved keeps the place it stood before any scan, so one undo takes it
    all the way back, and a fixture only the first moved keeps its entry. An
    apply that moved nothing leaves the record as it was.

    `slides` (backlog #74) are the fixtures the apply slid out of its pillars
    (`pillar_slides`): kept under their own key, as they are not template
    guesses and are put back as the room's own Undo puts them (carry.put_back).
    A record with none has no such key, so it is what it was before #74.
    """
    if not moved and not slides:
        return previous
    merged_slides = _merged_slides(previous, slides)
    earlier = {
        entry.get("rig_fixture_id"): entry
        for entry in ((previous or {}).get("moves") or [])
        if isinstance(entry, dict)
    }
    entries: List[Dict[str, Any]] = []
    for move in moved:
        before = earlier.pop(move["rig_fixture_id"], None)
        entry = {
            "rig_fixture_id": move["rig_fixture_id"],
            "name": move.get("name") or "",
            "from": before["from"] if before and _unpoint(before.get("from")) else _point(move["from"]),
            "to": _point(move["to"]),
            "tags_before": (
                list(before.get("tags_before") or []) if before else list(move.get("tags_before") or [])
            ),
        }
        # A fixture turned with a stage that stands at a heading: what its
        # `rotation_y` was before any scan turned it, and what it is now. Only
        # a move that turned has these, so every other entry is as it was.
        for turned in (before, move):
            if turned and ROTATION_BEFORE in turned:
                entry[ROTATION_BEFORE] = turned[ROTATION_BEFORE]
                break
        if ROTATION_BEFORE in entry:
            entry[ROTATION_AFTER] = move.get(ROTATION_AFTER, (before or {}).get(ROTATION_AFTER))
        entries.append(entry)
    entries.extend(earlier.values())
    record: Dict[str, Any] = {
        "file": file,
        "applied_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "moves": entries,
    }
    if merged_slides:
        record[PILLAR_SLIDES] = merged_slides
    return record


def recorded_slides(record: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The pillar slides a record holds (backlog #74): none for a record from before #74."""
    slides = (record or {}).get(PILLAR_SLIDES)
    return [entry for entry in slides if isinstance(entry, dict)] if isinstance(slides, list) else []


def undo_count(record: Optional[Dict[str, Any]]) -> int:
    """How many fixture moves a record holds, pillar slides (backlog #74) among them."""
    return len((record or {}).get("moves") or []) + len(recorded_slides(record))


@dataclass
class Restore:
    fixture: Any
    name: str
    from_position: Point  # where it stands now: where the scan put it
    to_position: Point    # where it goes back to
    tags: List[str]
    # Whether the scan turned it and it still faces the way the scan left it,
    # and the `rotation_y` it then goes back to (which may be none at all).
    turn_back: bool = False
    rotation_y: Optional[float] = None
    # Slice 48: the pillar its old place now stands inside, and whether it was slid clear of it.
    pillar: Optional[str] = None
    clear: bool = True

    def to_dict(self) -> Dict[str, Any]:
        answer = {
            "rig_fixture_id": self.fixture.id,
            "name": self.name,
            "from": _point(self.from_position),
            "to": _point(self.to_position),
        }
        if self.pillar is not None:
            answer["clear_of" if self.clear else "inside_pillar"] = self.pillar
        return answer


@dataclass
class UndoPlan:
    restores: List[Restore] = field(default_factory=list)
    skipped: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "would_restore": len(self.restores),
            "would_skip": len(self.skipped),
            "restores": [r.to_dict() for r in self.restores],
            "skipped": list(self.skipped),
        }


def _tags_restored(fixture: Any, tags_before: Sequence[str]) -> List[str]:
    """The tags the fixture had before the scan, keeping any tag added since.

    Its position tags go back to what they were; the scan's hint comes off
    unless the fixture carried one before (a second scan over a first that was
    not recorded). A tag unrelated to position that was added after the scan,
    a group say, is kept.
    """
    before = [tag for tag in tags_before if isinstance(tag, str)]
    current = [tag for tag in (getattr(fixture, "tags", None) or []) if isinstance(tag, str)]
    added_since = [tag for tag in current if tag not in before and tag != TAG_SCAN_HINT]
    if not before:
        # A record with no tags kept: take the hint off and leave the rest.
        return [tag for tag in current if tag != TAG_SCAN_HINT]
    return [*before, *added_since]


def _still_turned(fixture: Any, entry: Dict[str, Any]) -> bool:
    """Whether a scan turned this fixture and it still faces the way the scan left it.

    One somebody has turned since keeps the way it faces: an undo takes back
    the scan, not what was done after it.
    """
    if ROTATION_BEFORE not in entry:
        return False
    after, now = entry.get(ROTATION_AFTER), getattr(fixture, "rotation_y", None)
    if not isinstance(after, (int, float)) or isinstance(after, bool):
        return False
    here = float(now) if isinstance(now, (int, float)) and not isinstance(now, bool) else 0.0
    return abs(here - float(after)) <= SAME_TURN_DEG


def plan_undo(
    fixtures: Sequence[Any], record: Optional[Dict[str, Any]], shell: Optional[Dict[str, Any]] = None,
) -> UndoPlan:
    """What an undo would put back, and what it would leave alone and why.

    With the rig's stored room as `shell` (slice 48), a place to go back to
    that now stands inside one of its pillars (one added since, or read by
    the very scan being undone) is slid clear of it, as every other way of
    placing a fixture is, and the restore names the pillar. Without one (the
    room is being taken off the rig) every place is put back exactly.
    """
    plan = UndoPlan()
    by_id = {getattr(f, "id", None): f for f in fixtures}
    for entry in (record or {}).get("moves") or []:
        if not isinstance(entry, dict):
            continue
        fixture_id = entry.get("rig_fixture_id")
        name = entry.get("name") or f"Fixture {fixture_id}"
        fixture = by_id.get(fixture_id)

        def skip(reason: str) -> None:
            plan.skipped.append({"rig_fixture_id": fixture_id, "name": name, "reason": reason})

        if fixture is None:
            skip("it is no longer in the rig")
            continue
        name = getattr(fixture, "name", None) or name
        came_from, went_to = _unpoint(entry.get("from")), _unpoint(entry.get("to"))
        if came_from is None or went_to is None:
            skip("the record of its move cannot be read")
            continue
        if not movable(fixture):
            source = position_source(getattr(fixture, "tags", None))
            skip(SOURCE_WORDS.get(source or "", "its position was set by something else since"))
            continue
        here = _position(fixture)
        if not _same_place(here, went_to):
            skip("it was moved since the scan")
            continue
        pillar, clear = None, True
        if shell is not None:
            x, z, pillar, clear = place_clear_of_pillars(shell, *came_from)
            came_from = (x, came_from[1], z)
        plan.restores.append(Restore(
            fixture=fixture,
            name=name,
            from_position=here,
            to_position=came_from,
            tags=_tags_restored(fixture, entry.get("tags_before") or []),
            turn_back=_still_turned(fixture, entry),
            rotation_y=entry.get(ROTATION_BEFORE),
            pillar=pillar,
            clear=clear,
        ))
    return plan


def pillar_words(plan: UndoPlan) -> List[str]:
    """What the pillars did to an undo (slice 48), in the words every placing path uses."""
    moved: Dict[str, List[str]] = {}
    stuck: List[Tuple[str, str]] = []
    for item in plan.restores:
        if item.pillar is None:
            continue
        if item.clear:
            moved.setdefault(item.pillar, []).append(item.name)
        else:
            stuck.append((item.name, item.pillar))
    return pillar_notes(moved, stuck)


def restore(plan: UndoPlan) -> int:
    """Put the planned fixtures back. Returns how many."""
    for item in plan.restores:
        fixture = item.fixture
        fixture.position_x, fixture.position_y, fixture.position_z = item.to_position
        if item.turn_back:
            fixture.rotation_y = item.rotation_y
        # A new list: the column is plain JSON, so a change in place is never written.
        fixture.tags = list(item.tags)
    return len(plan.restores)


def slides_put_back_words(restored: int, skipped: int) -> str:
    """One sentence on the fixtures the scan slid out of its pillars, for its undo (backlog #74)."""
    def lights(n: int) -> str:
        return f"{n} fixture{'' if n == 1 else 's'}"

    parts = []
    if restored:
        parts.append(
            f"{lights(restored)} the scan slid out of a pillar put back where "
            f"{'it' if restored == 1 else 'they'} stood before it."
        )
    if skipped:
        parts.append(
            f"{lights(skipped)} the scan slid out of a pillar left alone, because "
            f"{'it has' if skipped == 1 else 'they have'} been moved since."
        )
    return " ".join(parts)


def slides_kept_words(kept: int) -> str:
    """For taking the room off with its fixtures: the pillar slides it leaves to the scan's Undo (backlog #74)."""
    lights = f"{kept} fixture{'' if kept == 1 else 's'}"
    return (
        f"{lights} the scan slid out of a pillar {'was' if kept == 1 else 'were'} left where "
        f"{'it was' if kept == 1 else 'they were'} slid; Undo room scan moves still puts "
        f"{'it' if kept == 1 else 'them'} back."
    )


def undo_message(restored: int, skipped: int) -> str:
    """One sentence for the operator on what an undo did."""
    def lights(n: int) -> str:
        return f"{n} fixture{'' if n == 1 else 's'}"

    if restored == 0 and skipped == 0:
        return "There were no room scan moves to undo."
    parts = []
    if restored:
        parts.append(f"{lights(restored)} put back where {'it' if restored == 1 else 'they'} stood before the scan.")
    else:
        parts.append("No fixture was put back.")
    if skipped:
        parts.append(
            f"{lights(skipped)} left alone, because {'it has' if skipped == 1 else 'they have'} "
            "been placed, confirmed or moved since."
        )
    return " ".join(parts)
