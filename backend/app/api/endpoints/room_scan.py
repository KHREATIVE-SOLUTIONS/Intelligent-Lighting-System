"""
Room Scan Endpoint
==================

POST /api/rigs/{rig_id}/room-scan takes a phone scan of the room (OBJ, PLY,
glTF, a USDZ, USD as text or binary, RoomPlan JSON, or a zip of one of those
with its .bin, .mtl and textures) and answers with a preview: the
room shell it suggests, the guesses it made on the way, and where it would move
the rig's unconfirmed fixtures. Nothing is written.

The same request with apply=true stores that shell on the rig and moves those
fixtures. They stay tagged as guesses: a scan suggests, flash-and-tap and
dragging decide.

The file is sent again to apply. Nothing is kept on the server between the two
requests, so a preview can never be applied against a different file.

Nothing here reaches a device. The shell is scenery for the 3D view and is not
read by the engine; a fixture's stored position changes, its DMX does not.

Applying records where each fixture it moved stood before, on the rig
(rigs.room_scan_undo). POST /api/rigs/{rig_id}/room-scan/undo puts them back;
GET on the same path says what that would do. Only a fixture that is still the
guess the scan left is put back: one a person has tapped, confirmed, dragged or
moved since is left alone and reported (services/room_scan/undo.py).

DELETE /api/rigs/{rig_id}/room-shell takes the shell off again. It leaves moved
fixtures where they are unless asked to put them back (restore_fixtures=true).

PATCH and DELETE on /api/rigs/{rig_id}/room-shell/{kind}/{index} rename, move,
resize, raise, turn or take out one raised area, overhead line or ring of the
stored shell, and POST /api/rigs/{rig_id}/room-shell/{kind} adds one: the scan
suggested a room, and a person who can see it corrects it
(services/room_scan/edit.py). The fixtures hung on a line or ring that is
moved, raised, turned or resized go with it unless the request says not
(`carry_fixtures`, services/room_scan/carry.py): their positions and headings
only, never a patch or a tag. So do the fixtures standing on a raised area
that is moved, raised, resized or given a quarter turn. Nothing else moves a
fixture: not a rename, a change of what a raised area is, an added item or a
deleted one.

Each of those edits leaves the room as it was on the rig, with what it
carried (rigs.room_shell_undo), and POST /api/rigs/{rig_id}/room-shell/undo
takes the latest one back, fixtures included; GET on the same path says what
that would be
(services/room_scan/edit_undo.py). The record is emptied when a scan is
applied again and when the room is taken off. All of them are refused while a
locate walkthrough is running on the rig.

A scan applied over a room with a raised area marked as the DJ's booth keeps
the mark on the raised area of the new reading that is the same kind and
stands in the same place, and says so in `applied` (`dj_booth`,
`dj_booth_dropped`); with none that does, the mark is dropped and the answer
says that (services/room_scan/keep_mark.py). A kind set by hand on the marked
raised area is kept with the mark, whatever the scan reads there. The preview
says the same beforehand in `dj_booth_mark` (kept, on which raised area, or
dropped), and its `room_shell` is the room apply would store, mark included.

The same apply keeps what a person set on a raised area of the room it
replaces, matched the same way (services/room_scan/keep_edits.py): a name, a
height and a base height set by hand go onto the raised area of the new
reading that stands there, whose place and size stay the scan's; a raised
area added by hand that the scan has nothing in the place of is kept as it
is, and one the scan now overlaps is replaced. `hand_edits`, in a preview and
in `applied`, lists them, and is sent only where there is something to list.
An overhead line and a ring keep a name and a hanging height set by hand the
same way (`overhead_kept`, `overhead_added_kept`, `overhead_added_replaced`).
A scanned raised area, overhead line or ring deleted by hand (DELETE
.../room-shell/{kind}/{index}) is remembered in the room (`deleted_areas`)
and left out of a scan applied again (`deleted_left_out`, each with its
`kind`); the room's Undo putting it back, or taking the room off the rig,
forgets it. A line or ring is matched by where it hangs as well as where it
is on the plan (within 1.0 m of where the scan read it). Something kept that is above the new ceiling,
or added by hand and now outside the new walls, is still kept and is listed
in `warnings`. Each of those keys is sent only when it has something in it.
`items` lists the same one thing at a time: what it is ("raised area", "line",
"ring"), its name and what happened to it. `warnings` also names what was
lost: a line's or ring's name or trim where the scan read a truss there at
another height or to one side, and a record of a deleted item that was
dropped because the scan did not see it (each with its own `message`).
Since slice 36 it also names a raised area read to one side, a line or ring
no longer read at all, and of two stored items that pick one new one the one
that loses; `carry_over` gives each warning with a new item behind it in a
form POST /api/rigs/{rig_id}/room-scan/carry-over takes as it is, to put the
old name and trim onto that item as one step of the room's Undo
(services/room_scan/carry_over.py). Slice 37: POST .../room-scan/carry-over/all
keeps several at once, all or none, as one step; the entries still open are
kept with the stored room (`room_shell.pending_carry_over`, GET
.../room-scan/carry-over) until carried, made stale in Edit Room, or replaced
with the room (services/room_scan/pending_carry.py).

PATCH /api/rigs/{rig_id}/room-shell/outline redraws the room's walls (every
corner of its floor) and sets its height; PATCH, POST and DELETE under
.../room-shell/outline/corners move, add and take out one corner; GET
.../room-shell/outline reads them (services/room_scan/outline_edit.py). They
go through the same undo and the same refusal. No fixture and nothing in the
room is moved to suit new walls: each answer lists what they leave outside.
"""

import asyncio
import logging
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import delete as sa_delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.database import get_db
from app.models.rig import Rig, RigFixture
from app.models.room_mesh import RigRoomMesh
from app.services.room_scan import (
    RoomScanError, ScanOptions, extract_room, read_scan_files, suggest_positions,
)
from app.services.room_scan.carry import (
    apply_areas, apply_moves, areas_report, carried_area_moves, carried_areas, carried_moves, carried_words,
    put_back, put_back_words, refuse_areas_outside, refuse_outside,
)
from app.services.room_scan.carry_over import carry_all, carry_over
from app.services.room_scan.pending_carry import (
    after_delete, pending, prune, to_store, with_pending, without_targets,
)
from app.services.room_scan.edit import (
    KINDS, ShellEditError, add_item, delete_item, dj_booth_place, edit_item, edit_words, first_stage, item_name,
    one_dj_booth,
)
from app.services.room_scan.display_mesh import build_display_mesh
from app.services.room_scan.edit_undo import pop_step, push_step, undo_summary
from app.services.room_scan.keep_edits import keep_hand_edits
from app.services.room_scan.keep_mark import keep_dj_booth
from app.services.room_scan.mesh import MAX_UPLOAD_BYTES
from app.services.room_scan.pillars import (
    KIND as PILLARS, add_pillar, delete_pillar, edit_pillar, fixtures_out_of_pillars, keep_hand_pillars, pillar_name,
    pillar_notes, pillar_words, place_clear_of_pillars, standing_notes,
)
from app.services.room_scan.outline_edit import (
    corner_points, delete_corner, insert_corner, move_corner, outside_report, outside_words, room_corners, set_outline,
)
from app.services.room_scan.suggest import TAG_SCAN_HINT, turned_rotation
from app.services.room_scan.undo import (
    PILLAR_SLIDES, pillar_words as undo_pillar_words, plan_undo, record_moves, recorded_slides, restore,
    slides_kept_words, slides_put_back_words, undo_count, undo_message,
)
from app.services.venue_import.apply import SOURCE_TEMPLATE, is_unconfirmed, with_position_source

logger = logging.getLogger(__name__)
router = APIRouter()

# MAX_UPLOAD_BYTES is the scan reader's (mesh.py): a zip may not unpack to more than a file may be.
DOC ="docs/ROOM_SCAN.md"


def _read_and_extract(sent: List[Tuple[str, bytes]], options: ScanOptions, display: bool = False):
    """Parse and extract in one call, so both run off the event loop together.

    `sent` is (name, bytes) for each file uploaded: one is read as it always was,
    several as the files of one scan (slice 41). Gives the room read, its display
    copy, and the name the scan goes by: the file's own, or for several files the
    model that was read among them.

    With `display` (an apply), also the display copy of the scan in the room's frame
    (display_mesh.py): a mesh, or points for a point cloud (slice 39). A display copy
    that cannot be made never stops the room being stored.
    """
    mesh = read_scan_files(sent)
    filename = sent[0][0] if len(sent) == 1 else mesh.source_file
    found = extract_room(mesh, options)
    copy = None
    if display:
        try:
            copy = build_display_mesh(mesh, found.frame)
        except Exception:  # noqa: BLE001 - scenery only: the room is stored without it
            logger.exception("Room scan: the display copy of %s could not be made", filename)
    return found, copy, filename


async def _read_uploads(uploads: List[UploadFile]) -> List[Tuple[str, bytes]]:
    """Each upload's name and bytes, refused with a 413 once they come to more than MAX_UPLOAD_BYTES together."""
    sent: List[Tuple[str, bytes]] = []
    left = MAX_UPLOAD_BYTES
    for upload in uploads:
        content = await upload.read(left + 1)
        if len(content) > left:
            limit = MAX_UPLOAD_BYTES // (1024 * 1024)
            raise HTTPException(
                status_code=413,
                detail=(
                    f"The file is larger than {limit} MB. Export the scan at a lower detail." if len(uploads) == 1
                    else f"The files sent are larger than {limit} MB together. Export the scan at a lower detail."
                ),
            )
        left -= len(content)
        sent.append((upload.filename or "", content))
    return sent


LOCATE_RUNNING = "A locate walkthrough is running on this rig. Finish or end it, then {then}."


def locate_running(rig_id: int) -> bool:
    """Whether a flash-and-tap walkthrough holds this rig's fixtures right now."""
    from app.api.endpoints import rig_identify

    return any(
        session.rig_id == rig_id and not session.released
        for session in rig_identify._sessions.values()
    )


async def _rig_with_fixtures(db: AsyncSession, rig_id: int) -> Rig:
    result = await db.execute(
        select(Rig).where(Rig.id == rig_id).options(selectinload(Rig.fixtures))
    )
    rig = result.scalar_one_or_none()
    if rig is None:
        raise HTTPException(status_code=404, detail="Rig not found")
    return rig


@router.post("/rigs/{rig_id}/room-scan")
async def import_room_scan(
    rig_id: int,
    file: Optional[UploadFile] = File(None, description=(
        "A scan export: .obj, .ply, .glb, .gltf, .usdz, .usda, .usdc or RoomPlan .json, "
        "or a .zip of one with its .bin, .mtl and textures"
    )),
    # Not Optional[...]: FastAPI 0.109 reads an Optional list of files as one file and refuses it.
    files: List[UploadFile] = File(None, description=(
        "Slice 41: the files of one scan sent together, not zipped (an .obj, its .mtl and its texture "
        "image; slice 42: a .gltf, its .bin and its textures). Read as a zip of them would be. "
        "Slice 43: a .zip among them is unpacked with them. One file here is read as `file` is."
    )),
    apply: bool = Query(False, description="Store the suggested shell on the rig and move its unconfirmed fixtures"),
    units: str = Query("auto", pattern="^(auto|m|cm|mm)$", description="The scan's units, when the guess is wrong"),
    up_axis: str = Query("auto", pattern="^(auto|y|z)$", description="The scan's up axis, when the guess is wrong"),
    rotate: int = Query(0, description="A further 0, 90, 180 or 270 degrees clockwise seen from above"),
    move_fixtures: bool = Query(True, description="With apply: also move the unconfirmed fixtures as previewed"),
    db: AsyncSession = Depends(get_db),
):
    """Preview a room scan against a rig, or with apply=true store it."""
    if rotate not in (0, 90, 180, 270):
        raise HTTPException(status_code=400, detail="rotate must be 0, 90, 180 or 270.")
    uploads = ([file] if file is not None else []) + list(files or [])
    if not uploads:
        raise HTTPException(status_code=422, detail="Send a scan file (`file`), or the files of one scan (`files`).")
    rig = await _rig_with_fixtures(db, rig_id)

    sent = await _read_uploads(uploads)

    # Parsing a mesh is CPU work; keep it off the loop the show runs on.
    try:
        found, display, filename = await asyncio.to_thread(
            _read_and_extract, sent, ScanOptions(units=units, up_axis=up_axis, rotate=rotate), apply
        )
    except RoomScanError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # The raised area a person marked as the DJ's booth in the room this would replace keeps the mark
    # where the new reading has the same one standing in the same place, and a kind set by hand with
    # it (keep_mark.py). Worked out once, here, for a preview and an apply alike, and before the
    # fixtures are looked at: a kept kind can change which raised area is the first stage, and the
    # moves suggested must be for the room that would be stored. Pure: nothing is written.
    #
    # Before the mark, what else a person set on the raised areas of that room is carried onto the
    # reading by the same matching (keep_edits.py): a name, a height, a base height, and a raised area
    # added by hand that the scan has nothing in the place of. The mark is then asked of that room, so
    # a marked booth added by hand keeps its mark and the mark's sentence uses a kept name.
    #
    # Slice 33, in the same call: an overhead line or ring keeps a name and a hanging height set by
    # hand, a scanned raised area a person deleted is left out of the reading (and stays remembered in
    # the new room), and what is kept is flagged where the new ceiling or walls do not hold it.
    edits = keep_hand_edits(rig.room_shell, found.shell)
    mark = keep_dj_booth(rig.room_shell, edits.shell)
    # Slice 45: the pillars a person added, changed or deleted in the room this replaces are kept so.
    shell, pillar_notes = keep_hand_pillars(rig.room_shell, mark.shell)
    moves, move_notes = suggest_positions(rig.fixtures, shell)
    # Slice 49: a fixture the suggestion does not move (a confirmed or tapped one, say) that stands
    # inside a pillar of this room is slid clear of it, inside the walls, as a pillar added by hand
    # slides one. The suggestion already keeps its own moves clear. Worked out here for a preview and
    # an apply alike, from places nothing else changes, so both say the same; none with move_fixtures
    # false, which moves nothing. A room with no pillars, or none in the way, gives nothing.
    suggested_ids = {move.rig_fixture_id for move in moves}
    slides, slide_stuck = (
        fixtures_out_of_pillars(shell, [rf for rf in rig.fixtures if rf.id not in suggested_ids])
        if move_fixtures else ([], [])
    )
    slide_notes = standing_notes(slides, slide_stuck)
    unconfirmed = sum(1 for rf in rig.fixtures if is_unconfirmed(rf.tags))
    preview: Dict[str, Any] = {
        "rig_id": rig.id,
        "rig_name": rig.name,
        "file": filename,
        "format": shell["scan"]["format"],
        "room_shell": shell,
        "replaces_existing_shell": rig.room_shell is not None,
        "summary": {
            "width": shell["room"]["width"],
            "depth": shell["room"]["depth"],
            "height": shell["room"]["height"],
            "raised_areas": len(shell["risers"]),
            "overhead_lines": len(shell["truss_lines"]),
            "overhead_rings": len(shell.get("truss_rings") or []),
            "pillars": len(shell.get(PILLARS) or []),
            # 4 for a box; the number of outline segments for a room that is not one.
            "walls": len(shell["room"].get("outline") or []) or 4,
            "hanging_heights": [band["height"] for band in shell["hanging_bands"]],
            "units": shell["scan"]["units"],
            "up_axis": shell["scan"]["up_axis"],
        },
        "assumptions": found.assumptions + pillar_notes,
        "warnings": found.warnings + move_notes,
        "fixtures": {
            "total": len(rig.fixtures),
            "unconfirmed": unconfirmed,
            "would_move": len(moves),
            "moves": [move.to_dict() for move in moves],
        },
        "operator_guide": DOC,
        "applied": None,
    }
    # Said only where a fixture stands inside a pillar of this room, so every other answer is as it was.
    if slides or slide_stuck:
        preview["fixtures"]["pillar_slides"] = slides
        preview["warnings"] = preview["warnings"] + slide_notes
    if not apply:
        # What applying this would do to the DJ booth mark, said only where the stored room has one,
        # so every other preview is what it was. Apply says the same in `applied`.
        if mark.was_marked:
            preview["dj_booth_mark"] = mark.preview()
        # What applying would keep of the edits made by hand, said only where there is something to say.
        if edits.any:
            preview["hand_edits"] = edits.report(shell)
        return preview

    moved: List[Dict[str, Any]] = []
    if move_fixtures and moves:
        if locate_running(rig.id):
            raise HTTPException(status_code=409, detail=LOCATE_RUNNING.format(then="apply the scan"))
        by_id = {rf.id: rf for rf in rig.fixtures}
        for move in moves:
            rf = by_id.get(move.rig_fixture_id)
            if rf is None:
                continue
            tags_before = list(rf.tags or [])
            rf.position_x, rf.position_y, rf.position_z = move.to_position
            # Still a template guess, and still unconfirmed: flash-and-tap's
            # row fit and mirror go on treating it as one. The hint records
            # that a scan has shifted it.
            tags = with_position_source(rf.tags, SOURCE_TEMPLATE, confirmed=False)
            if TAG_SCAN_HINT not in tags:
                tags.append(TAG_SCAN_HINT)
            rf.tags = tags
            entry: Dict[str, Any] = {
                "rig_fixture_id": rf.id, "name": move.name,
                "from": move.from_position, "to": move.to_position, "tags_before": tags_before,
            }
            # A row put onto a stage that stands at a heading is turned with
            # it, each fixture as far. What it was is kept for the undo.
            if move.turn_deg:
                entry["rotation_y_before"] = rf.rotation_y
                rf.rotation_y = turned_rotation(rf.rotation_y, move.turn_deg)
                entry["rotation_y_after"] = rf.rotation_y
            moved.append(entry)

    # Slice 49: the fixtures standing inside a pillar of this room, slid clear of it. Places only: no
    # tag is changed (a confirmed fixture stays confirmed). Each is listed, with where it was, in
    # `pillar_slides`. Backlog #74: they are kept in the scan's undo record under their own key (not
    # among its `moves`, which only ever put back a template guess, undo.movable), and the scan's
    # Undo puts them back to `from` as the room's own Undo puts back a pillar's slides (put_back).
    if slides:
        if locate_running(rig.id):
            raise HTTPException(status_code=409, detail=LOCATE_RUNNING.format(then="apply the scan"))
        apply_moves(rig.fixtures, slides)

    # Worked out before the room is stored: what was lost that can be put back is kept with it (slice 37).
    hand = edits.report(shell, applied=True) if edits.any else None
    # The entries still open, with the room, so the dialog opened again shows the same buttons. In the
    # answer's `room_shell` too: the answer is the room as stored. Left out where there are none.
    shell = with_pending(shell, to_store(hand))
    preview["room_shell"] = shell
    # The shell already carries the kept DJ booth mark (worked out above, against the room as it is
    # stored now: one edited since the preview was read is matched as it stands at apply).
    # A new dict: the column is plain JSON, so a change made in place is never written.
    rig.room_shell = dict(shell)
    # The room as it looks (slice 38): this scan's display copy, a mesh or (slice 39) points. Never the
    # last scan's: a copy of another room would stand where this one's walls are not.
    await _store_room_mesh(db, rig, display)
    # The edits made by hand were to the room this one replaces: there is nothing of it to go back to.
    # That includes a DJ booth mark this reading dropped: the room's Undo does not bring it back.
    rig.room_shell_undo = None
    # Where each moved fixture stood, so the move can be undone. An apply that
    # moved nothing leaves an earlier record standing.
    rig.room_scan_undo = record_moves(rig.room_scan_undo, moved, filename, slides)
    await db.flush()

    preview["applied"] = {
        "room_shell_stored": True,
        "fixtures_moved": len(moved),
        "fixtures_still_unconfirmed": unconfirmed,
        "undo_available": undo_count(rig.room_scan_undo),
        "message": (
            "The room is stored on the rig as a suggestion. "
            + (f"{len(moved)} unconfirmed fixtures were moved and are still unconfirmed: "
               "check them with Identify Lights, or drag them in the 3D view. "
               "Undo room scan moves puts them back." if moved
               else "No fixture was moved.")
        ),
    }
    # Said only where a fixture was slid out of a pillar (or left in one), so every other answer is as it was.
    if slides or slide_stuck:
        preview["applied"]["pillar_slides"] = slides
        preview["applied"]["message"] += " " + " ".join(slide_notes)
    # Said only where an edit made by hand was kept, something added by hand kept or replaced, a
    # raised area a person deleted left out, or (slice 35) a name, a trim or a record of a deleted
    # item lost.
    if hand is not None:
        preview["applied"]["hand_edits"] = hand
        logger.info(
            "Room scan: rig %s hand edits kept on %d raised areas, %d added by hand kept, %d replaced; "
            "overhead: %d kept, %d added kept, %d replaced; %d deleted areas left out; %d to check; %d lost",
            rig.id, len(edits.kept), len(edits.added_kept), len(edits.added_replaced),
            len(edits.overhead_kept), len(edits.overhead_added_kept), len(edits.overhead_added_replaced),
            len(edits.left_out), len(edits.warnings), len(edits.lost),
        )
    # Said only where the room this replaced had a marked booth, so every other answer is what it was.
    if mark.was_marked:
        preview["applied"].update({
            "dj_booth": mark.place,
            "dj_booth_dropped": mark.dropped,
            "dj_booth_overlap": mark.overlap,
            "dj_booth_message": mark.message,
        })
        # Only where a kind set by hand was kept against the reading, so every other answer is what it was.
        if mark.kind_kept is not None:
            preview["applied"]["dj_booth_kind_kept"] = mark.kind_kept
        logger.info(
            "Room scan: rig %s DJ booth mark %s", rig.id,
            f"kept on raised area {mark.place} (overlap {mark.overlap})" if not mark.dropped else "dropped: no match",
        )
    logger.info(
        "Room scan: rig %s '%s' from %s (%s): %.1f x %.1f x %.1f m, %d raised, %d overhead lines, %d fixtures moved",
        rig.id, rig.name, filename, shell["scan"]["format"],
        shell["room"]["width"], shell["room"]["depth"], shell["room"]["height"],
        len(shell["risers"]), len(shell["truss_lines"]), len(moved),
    )
    return preview


def _undo_moves(rig: Rig, keep_clear_of_pillars: bool = True, put_back_slides: bool = True) -> Dict[str, Any]:
    """Put back what the rig's undo record says a scan moved, and spend the record.

    A place to go back to inside a pillar of the stored room is slid clear of
    it (slice 48), unless the room is on its way off the rig.

    Backlog #74: with `put_back_slides`, the fixtures the scan slid out of its
    pillars go back to exactly where they stood before it (`from`), as the
    room's own Undo puts back a pillar's slides (carry.put_back), unless one has
    been moved since. They go back first: a template guess an earlier scan moved
    and a later one slid then stands where the earlier scan left it again.
    Taking the room off with its fixtures (DELETE .../room-shell) does not ask
    for this, so that answer is what it was before #74.
    """
    shell = rig.room_shell if keep_clear_of_pillars else None
    slides = recorded_slides(rig.room_scan_undo) if put_back_slides else []
    if (slides or plan_undo(rig.fixtures, rig.room_scan_undo, shell).restores) and locate_running(rig.id):
        raise HTTPException(status_code=409, detail=LOCATE_RUNNING.format(then="undo the room scan moves"))
    slid_back, slides_skipped = put_back(rig.fixtures, slides)
    plan = plan_undo(rig.fixtures, rig.room_scan_undo, shell)
    restored = [item.to_dict() for item in plan.restores]
    restore(plan)
    # Spent whether or not anything was skipped: what was skipped is what a
    # person has placed since, and that is not the scan's to take back later.
    # Backlog #74: slides this call was not asked to put back stay in the record, so the scan's
    # Undo can still put them back afterwards (their `from` is kept nowhere else).
    kept = recorded_slides(rig.room_scan_undo) if not put_back_slides else []
    previous = rig.room_scan_undo or {}
    rig.room_scan_undo = (
        {"file": previous.get("file"), "applied_at": previous.get("applied_at"), "moves": [], PILLAR_SLIDES: kept}
        if kept else None
    )
    words = [*undo_pillar_words(plan)]
    if kept:
        words.append(slides_kept_words(len(kept)))
    if slides:
        # A record of pillar slides alone is not "no room scan moves to undo".
        if restored or plan.skipped:
            words.insert(0, undo_message(len(restored), len(plan.skipped)))
        words.append(slides_put_back_words(len(slid_back), len(slides_skipped)))
    elif not kept or restored or plan.skipped:
        words.insert(0, undo_message(len(restored), len(plan.skipped)))
    answer: Dict[str, Any] = {
        "rig_id": rig.id,
        "restored": len(restored),
        "skipped": len(plan.skipped),
        "restored_fixtures": restored,
        "skipped_fixtures": plan.skipped,
        "message": " ".join(words),
    }
    # Said only where the record held pillar slides, so every other answer is as it was.
    if slides:
        answer["pillar_slides_restored"] = slid_back
        answer["pillar_slides_skipped"] = slides_skipped
    return answer


@router.get("/rigs/{rig_id}/room-scan/undo")
async def preview_room_scan_undo(rig_id: int, db: AsyncSession = Depends(get_db)):
    """What undoing the room scan's moves would put back and leave alone. Writes nothing."""
    rig = await _rig_with_fixtures(db, rig_id)
    plan = plan_undo(rig.fixtures, rig.room_scan_undo, rig.room_shell)
    record = rig.room_scan_undo or {}
    answer = {
        "rig_id": rig.id,
        "available": undo_count(rig.room_scan_undo),
        "file": record.get("file"),
        "applied_at": record.get("applied_at"),
        **plan.to_dict(),
    }
    # Backlog #74: the fixtures the scan slid out of its pillars, which the undo puts back to `from`.
    # Said only where the record holds some, so every other answer is as it was.
    slides = recorded_slides(rig.room_scan_undo)
    if slides:
        answer["pillar_slides"] = slides
    return answer


@router.post("/rigs/{rig_id}/room-scan/undo")
async def undo_room_scan_moves(rig_id: int, db: AsyncSession = Depends(get_db)):
    """Put the fixtures a room scan moved back where they stood before it.

    A fixture a person has tapped, confirmed, dragged or moved since is not
    touched; it comes back in `skipped_fixtures` with the reason. The stored
    room stays. Nothing reaches a device.

    Backlog #74: a fixture the scan slid out of one of its pillars goes back
    to exactly where it stood (`pillar_slides_restored`), confirmed or not,
    unless it has been moved since (`pillar_slides_skipped`).
    """
    rig = await _rig_with_fixtures(db, rig_id)
    answer = _undo_moves(rig)
    await db.flush()
    logger.info(
        "Room scan undo: rig %s '%s': %d fixtures put back, %d left alone",
        rig.id, rig.name, answer["restored"], answer["skipped"],
    )
    return answer


@router.delete("/rigs/{rig_id}/room-shell")
async def remove_room_shell(
    rig_id: int,
    restore_fixtures: bool = Query(False, description="Also put back the fixtures the scan moved"),
    db: AsyncSession = Depends(get_db),
):
    """Take the stored room off a rig.

    Fixtures are left where they are unless restore_fixtures is set, which
    also undoes the scan's moves (as POST .../room-scan/undo does). Left alone,
    the moves can still be undone afterwards.
    """
    rig = await _rig_with_fixtures(db, rig_id)
    had = rig.room_shell is not None
    answer: Dict[str, Any] = {"rig_id": rig.id, "removed": had}
    if restore_fixtures:
        # The room is going, and its pillars with it: every place is put back exactly.
        undone = _undo_moves(rig, keep_clear_of_pillars=False, put_back_slides=False)
        answer.update({
            "fixtures_restored": undone["restored"],
            "fixtures_skipped": undone["skipped"],
            "skipped_fixtures": undone["skipped_fixtures"],
            "message": undone["message"],
        })
    rig.room_shell = None
    # The scanned room's display copy goes with it.
    await _store_room_mesh(db, rig, None)
    # With the room gone, so are the edits to it that could be undone.
    rig.room_shell_undo = None
    await db.flush()
    answer["undo_available"] = undo_count(rig.room_scan_undo)
    return answer


@router.get("/rigs/{rig_id}/room-scan/mesh")
async def get_room_scan_mesh(rig_id: int, db: AsyncSession = Depends(get_db)):
    """The applied scan's display copy as a GLB (slice 38), or 404 where the rig has none.

    A mesh scan's is one triangle primitive; a point cloud's (slice 39) is one primitive of
    mode 0 (POINTS) with no indices, and the rig's `room_mesh_info.kind` is "points".

    Served only where the row's stamp is the rig's `room_mesh_info` stamp, so a row left
    behind (a rig deleted without its copy, its id used again) is never shown as this rig's.
    """
    rig = (await db.execute(select(Rig.id, Rig.room_mesh_info).where(Rig.id == rig_id))).first()
    if rig is None:
        raise HTTPException(status_code=404, detail="Rig not found")
    row = (await db.execute(
        select(RigRoomMesh.stamp, RigRoomMesh.data).where(RigRoomMesh.rig_id == rig_id)
    )).first()
    stamp = (rig.room_mesh_info or {}).get("stamp")
    if row is None or not stamp or row.stamp != stamp:
        raise HTTPException(status_code=404, detail=NO_ROOM_MESH)
    return Response(content=bytes(row.data), media_type="model/gltf-binary", headers={"Cache-Control": "no-store"})


NO_ROOM_MESH = "This rig has no scanned room to show. Apply a scan."


async def _store_room_mesh(db: AsyncSession, rig: Rig, display) -> None:
    """The rig's display copy made this one, or none: the old row always goes first."""
    await db.execute(sa_delete(RigRoomMesh).where(RigRoomMesh.rig_id == rig.id))
    if display is None:
        rig.room_mesh_info = None
        return
    db.add(RigRoomMesh(rig_id=rig.id, stamp=display.info["stamp"], data=display.glb))
    rig.room_mesh_info = display.info


class ShellItemEdit(BaseModel):
    """What to change on one raised area, overhead line or ring. Anything left out is kept."""
    name: Optional[str] = Field(default=None, max_length=200)
    # The numbers are not held to finite ones here. JSON has no infinity, but a
    # client can send one all the same, and FastAPI's own refusal then fails to
    # answer (it cannot write the value back, and the request ends as a 500).
    # edit.py refuses anything that is not a finite number, in a sentence.
    #
    # Where the middle of it goes, in the rig's axes: metres, X across, -Z upstage.
    center_x: Optional[float] = None
    center_z: Optional[float] = None
    # A raised area's size on the plan: along X and along Z, or along its heading and square to it.
    width: Optional[float] = None
    depth: Optional[float] = None
    # A line's, end to end.
    length: Optional[float] = None
    # A ring's, to the middle of the truss.
    radius: Optional[float] = None
    # A raised area's deck above its base; the underside of a line or ring.
    height: Optional[float] = None
    # Which way a line runs, or a raised area's width does: degrees clockwise from across the room,
    # seen from above. A raised area that stores none stands square to the room.
    heading_deg: Optional[float] = None
    # A raised area's underside above the floor: 0 stands on it, more floats (a balcony, a mezzanine).
    base_height: Optional[float] = None
    # What a raised area is: "stage", "riser" or "booth". Added, it is a riser when left out;
    # edited, it keeps what it is.
    riser_kind: Optional[str] = Field(default=None, max_length=20)
    # Whether a raised area is the DJ's booth: the one the 3D view puts the decks and the DJ on and
    # aims its DJ and Floor cameras at. True marks it and takes the mark off any other; false takes
    # it off this one. Not held to true or false here, for the reason given above: edit.py refuses
    # anything else in a sentence.
    is_dj_booth: Optional[Any] = None
    # A pillar's (slice 45): "round" (with a radius) or "box" (with a width, a depth and a heading).
    shape: Optional[str] = Field(default=None, max_length=20)

    def for_kind(self, kind: str, exclude: Optional[set] = None) -> Dict[str, Any]:
        """The fields as the edit functions take them. `shape` is a pillar's alone, and refused for the rest."""
        fields = self.model_dump(exclude=exclude or set())
        if kind != PILLARS:
            if fields.pop("shape", None) is not None:
                raise HTTPException(status_code=422, detail="Only a pillar has a shape to set.")
        return fields


class ShellItemPatch(ShellItemEdit):
    """A change to one item, and whether the fixtures hung on it or standing on it go with it."""
    # Left out (or null), they do. False leaves every fixture where it is.
    carry_fixtures: Optional[bool] = True


class ShellItemAdd(ShellItemEdit):
    """A raised area, overhead line or ring to put into the stored room by hand."""


async def _rig(db: AsyncSession, rig_id: int) -> Rig:
    rig = (await db.execute(select(Rig).where(Rig.id == rig_id))).scalar_one_or_none()
    if rig is None:
        raise HTTPException(status_code=404, detail="Rig not found")
    return rig


def _not_during_locate(rig: Rig, then: str) -> None:
    """Refuse a change to the room while a flash-and-tap walkthrough is running on the rig.

    The walkthrough places fixtures against the room as it stands (its truss
    lines and hanging heights) and holds its own copy of each position, which
    a truss carrying its fixtures would go behind; and its operator is looking
    at the lights, not at this.
    """
    if locate_running(rig.id):
        raise HTTPException(status_code=409, detail=LOCATE_RUNNING.format(then=then))


# ---------------------------------------------------------------------------
# The walls: the floor outline and the room's height
# ---------------------------------------------------------------------------

class OutlineEdit(BaseModel):
    """The room's walls, its height, or both. Anything left out is kept."""
    # Every corner of the floor in order, each [x, z] in metres in the rig's
    # axes (X across, -Z upstage); the last is joined back to the first. Not
    # held to numbers here, for the reason given on ShellItemEdit: a raw
    # Infinity must be refused in a sentence by outline_edit.py, not by a
    # FastAPI refusal that cannot write it back. Not held to a list either:
    # `"corners": Infinity` would be refused here, and end the same way.
    corners: Optional[Any] = None
    # Floor to ceiling, in metres.
    height: Optional[float] = None


class CornerMove(BaseModel):
    """Where one corner of the walls goes. One of x and z given alone keeps the other."""
    x: Optional[float] = None
    z: Optional[float] = None


class CornerInsert(BaseModel):
    """A new corner on the wall that leaves corner `after` (from 0). With no place given, half way along it."""
    after: int
    x: Optional[float] = None
    z: Optional[float] = None


def _walls(shell: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The walls of a stored room as an answer carries them: its corners, whether it is a box, its height."""
    corners, is_box = room_corners(shell)
    return {
        "outline": corner_points(corners),
        "box": is_box,
        "height": shell["room"].get("height"),
        "width": shell["room"].get("width"),
        "depth": shell["room"].get("depth"),
    }


def _walls_changed(rig: Rig, before: Dict[str, Any], shell: Dict[str, Any], done: Optional[str]) -> Dict[str, Any]:
    """Store a change to the walls with its undo step, and answer with what the walls now leave outside.

    No fixture and no item of the room is moved to suit the new walls: what
    they leave outside is listed for a person to deal with. A change that
    changes nothing is not written and leaves no step.
    """
    was = outside_report(before, rig.fixtures)
    if done is not None:
        # A new object throughout: the column is plain JSON, so a change made in place is never written.
        rig.room_shell = shell
        rig.room_shell_undo = push_step(rig.room_shell_undo, before, done)
        logger.info("Room shell: rig %s '%s': %s", rig.id, rig.name, done)
    stored = shell if done is not None else before
    outside = outside_report(stored, rig.fixtures, before=was)
    return {
        "rig_id": rig.id,
        "room_shell": stored,
        **_walls(stored),
        "changed": done is not None,
        "undo": undo_summary(rig.room_shell_undo),
        "outside": outside,
        "message": (f"{done}. " if done else "The walls are as they were. ") + outside_words(outside),
    }


@router.get("/rigs/{rig_id}/room-shell/outline")
async def read_room_outline(rig_id: int, db: AsyncSession = Depends(get_db)):
    """The stored room's walls as corners, and what they leave outside. Writes nothing.

    A box room answers its four corners, clockwise seen from above from
    upstage stage right, with `box` true. `outside` lists the raised areas,
    lines, rings and fixtures beyond a wall or above the ceiling as the room
    now stands.
    """
    rig = await _rig_with_fixtures(db, rig_id)
    try:
        walls = _walls(rig.room_shell)
    except ShellEditError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)
    return {"rig_id": rig.id, **walls, "outside": outside_report(rig.room_shell, rig.fixtures)}


@router.patch("/rigs/{rig_id}/room-shell/outline")
async def edit_room_outline(rig_id: int, body: OutlineEdit, db: AsyncSession = Depends(get_db)):
    """Redraw the stored room's walls, set its height, or both.

    `corners` replaces every corner of the floor. The room's box (`width`,
    `depth`) is worked out again from them, about the origin, which does not
    move. No fixture, raised area, truss or ring is moved: `outside` lists
    what the new walls and ceiling leave outside. One undo step
    (POST .../room-shell/undo). Nothing reaches a device
    (services/room_scan/outline_edit.py).
    """
    rig = await _rig_with_fixtures(db, rig_id)
    _not_during_locate(rig, "edit the room")
    before = rig.room_shell
    try:
        shell, done = set_outline(before, corners=body.corners, height=body.height)
    except ShellEditError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)
    answer = _walls_changed(rig, before, shell, done)
    await db.flush()
    return answer


@router.post("/rigs/{rig_id}/room-shell/outline/corners", status_code=201)
async def add_room_outline_corner(rig_id: int, body: CornerInsert, db: AsyncSession = Depends(get_db)):
    """Add a corner on the wall that leaves corner `after`: half way along it, or at `x`, `z`.

    Half way along, it changes no wall until it is moved. The corners after
    it move down one place; `index` is where the new one is.
    """
    rig = await _rig_with_fixtures(db, rig_id)
    _not_during_locate(rig, "edit the room")
    before = rig.room_shell
    try:
        shell, done, index = insert_corner(before, body.after, x=body.x, z=body.z)
    except ShellEditError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)
    answer = _walls_changed(rig, before, shell, done)
    await db.flush()
    return {**answer, "index": index}


@router.patch("/rigs/{rig_id}/room-shell/outline/corners/{index}")
async def move_room_outline_corner(
    rig_id: int, index: int, body: CornerMove, db: AsyncSession = Depends(get_db),
):
    """Move one corner of the stored room's walls. `index` is its place in the outline, from 0.

    A box room's corners are its four, from upstage stage right clockwise
    seen from above; moving one makes the room an outline. `index` in the
    answer is where the corner is afterwards, which differs only when the
    move turned the walls inside out and they were numbered clockwise again.
    """
    rig = await _rig_with_fixtures(db, rig_id)
    _not_during_locate(rig, "edit the room")
    before = rig.room_shell
    try:
        shell, done, at = move_corner(before, index, x=body.x, z=body.z)
    except ShellEditError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)
    answer = _walls_changed(rig, before, shell, done)
    await db.flush()
    return {**answer, "index": at}


@router.delete("/rigs/{rig_id}/room-shell/outline/corners/{index}")
async def delete_room_outline_corner(rig_id: int, index: int, db: AsyncSession = Depends(get_db)):
    """Take one corner out of the stored room's walls: its two walls become one. A room keeps at least three."""
    rig = await _rig_with_fixtures(db, rig_id)
    _not_during_locate(rig, "edit the room")
    before = rig.room_shell
    try:
        shell, done = delete_corner(before, index)
    except ShellEditError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)
    answer = _walls_changed(rig, before, shell, done)
    await db.flush()
    return {**answer, "index": index}


def _clear_of_pillars(shell: Dict[str, Any], moves: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Slice 47: a carried fixture whose move ends inside a pillar is slid clear of it, inside the walls.

    Done to the move itself, before anything is checked or written, so the
    room's Undo puts back exactly what was stored. A slid move carries
    `clear_of` (the pillar's name); one with nowhere clear to go carries
    `inside_pillar` and is left where the carry put it.
    """
    out = []
    for move in moves:
        to = move["to"]
        x, z, pillar, clear = place_clear_of_pillars(shell, to["x"], to["y"], to["z"])
        if pillar is None:
            out.append(move)
        elif clear:
            out.append({**move, "to": {**to, "x": x, "z": z}, "clear_of": pillar})
        else:
            out.append({**move, "inside_pillar": pillar})
    return out


def pillar_words_for(moves: List[Dict[str, Any]]) -> str:
    """What `_clear_of_pillars` did, as a sentence to add to a message (with a leading space); "" for nothing."""
    moved: Dict[str, List[str]] = {}
    stuck: List[Tuple[str, str]] = []
    for move in moves:
        if move.get("clear_of"):
            moved.setdefault(move["clear_of"], []).append(move.get("name") or "A fixture")
        elif move.get("inside_pillar"):
            stuck.append((move.get("name") or "A fixture", move["inside_pillar"]))
    notes = pillar_notes(moved, stuck)
    return (" " + " ".join(notes)) if notes else ""


def _with_what_it_carries(
    rig: Rig, before: Dict[str, Any], kind: str, index: int, shell: Dict[str, Any], item: Dict[str, Any],
    carry: bool,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """(the shell with what stood on the item moved, the fixture moves, the raised areas carried).

    Edit Room's rules for one edited item, shared by its PATCH and by a
    carry-over (slice 36): the fixtures hung on a line or ring, or standing on
    a raised area, go with it, and so do the raised areas standing on a raised
    area. Worked out from the room as it was and checked before anything is
    written: one that would leave the room refuses the whole edit
    (ShellEditError). `carry` false moves nothing.
    """
    moves = _clear_of_pillars(shell, carried_moves(before, kind, index, item, rig.fixtures) if carry else [])
    refuse_outside(shell, kind, item, moves)
    stacked = carried_areas(before, index, item) if kind == "risers" and carry else []
    refuse_areas_outside(shell, item, stacked)
    for entry, theirs in zip(stacked, carried_area_moves(before, stacked, rig.fixtures)):
        theirs = _clear_of_pillars(shell, theirs)
        refuse_outside(shell, kind, entry["item"], theirs)
        moves = moves + theirs
    shell = apply_areas(shell, stacked)
    if kind == "risers":
        # A carried area is written from the room as it was, where it may still have been the booth.
        shell = one_dj_booth(shell, index)
    return shell, moves, stacked


def _store_edit(
    rig: Rig, before: Dict[str, Any], shell: Dict[str, Any], kind: str,
    moves: List[Dict[str, Any]], stacked: List[Dict[str, Any]], done: str,
) -> Dict[str, Any]:
    """Write one edit and what it carried as one step of the room's Undo. Answers the room as stored.

    The scan's carry-over entries still open whose item this renamed,
    re-trimmed or raised are dropped (slice 37): they would be stale. The
    step keeps the room as it was, entries and all, so the undo brings them
    back. `kind` None for a step of more than one list (a "Keep all").
    """
    apply_moves(rig.fixtures, moves)
    carried = [f"{len(stacked)} raised area{'' if len(stacked) == 1 else 's'}"] if stacked else []
    if moves:
        carried.append(f"{len(moves)} fixture{'' if len(moves) == 1 else 's'}")
    label = f"{done}, with {' and '.join(carried)}" if carried else done
    # A new object throughout: the column is plain JSON, so a change made in place is never written.
    rig.room_shell = prune(before, shell)
    # One step for the item and what it carried: one undo takes both back.
    rig.room_shell_undo = push_step(rig.room_shell_undo, before, label, fixtures=moves, kind=kind)
    return rig.room_shell


# ---------------------------------------------------------------------------
# Pillars (slice 45): the same three routes, through services/room_scan/pillars.py
# ---------------------------------------------------------------------------
#
# A pillar carries nothing. Since slice 49 a pillar added, moved or resized
# slides a fixture standing inside it clear of it (`fixtures_moved`, each with
# `clear_of`), in the same step of the room's Undo, which puts it back. One
# with nowhere clear to go is left and named in the message. A deletion moves
# nothing. Each change is one step of the room's Undo, as any other edit is.

def _pillar_fields(body: ShellItemEdit) -> Dict[str, Any]:
    # Every field, `riser_kind` and the rest included: pillars.py refuses the ones a pillar has not, in a sentence.
    return body.model_dump(exclude={"carry_fixtures"})


def _pillar_answer(rig: Rig, index: int, shell: Dict[str, Any], **more: Any) -> Dict[str, Any]:
    return {
        "rig_id": rig.id, "kind": PILLARS, "index": index, "room_shell": shell,
        "undo": undo_summary(rig.room_shell_undo), "fixtures_moved": [], **more,
    }


def _pillar_slides(rig: Rig, shell: Dict[str, Any], item: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], str]:
    """Slice 49: (the moves for the fixtures standing inside the pillar as it now is, the words for them).

    Each is slid clear of every pillar, inside the walls (pillars.py,
    `fixtures_out_of_pillars`). Nothing in the way: no moves and the words
    are " No fixture was moved.", as before this slice.
    """
    moves, stuck = fixtures_out_of_pillars(shell, rig.fixtures, [item])
    notes = standing_notes(moves, stuck)
    return moves, (" " + " ".join(notes)) if notes else " No fixture was moved."


def _pillar_step_label(done: str, moves: List[Dict[str, Any]]) -> str:
    return f"{done}, with {len(moves)} fixture{'' if len(moves) == 1 else 's'}" if moves else done


async def _edit_pillar(db: AsyncSession, rig: Rig, index: int, body: ShellItemPatch) -> Dict[str, Any]:
    before = rig.room_shell
    try:
        shell, item = edit_pillar(before, index, **_pillar_fields(body))
    except ShellEditError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)
    done = pillar_words(before[PILLARS][index], item)
    moves: List[Dict[str, Any]] = []
    words = ""
    if done is not None:
        moves, words = _pillar_slides(rig, shell, item)
        # The fixtures it slid are part of the same step: one undo takes back the pillar and them.
        apply_moves(rig.fixtures, moves)
        rig.room_shell = shell
        rig.room_shell_undo = push_step(
            rig.room_shell_undo, before, _pillar_step_label(done, moves), fixtures=moves, kind=PILLARS,
        )
        await db.flush()
        logger.info(
            "Room shell: rig %s '%s': pillar %d: %s (%d fixtures slid clear)", rig.id, rig.name, index, done, len(moves),
        )
    answer = _pillar_answer(
        rig, index, rig.room_shell, item=item, changed=done is not None,
        message=f"{done}.{words}" if done is not None else "Nothing was changed.",
    )
    answer["fixtures_moved"] = moves
    return answer


async def _delete_pillar(db: AsyncSession, rig: Rig, index: int) -> Dict[str, Any]:
    before = rig.room_shell
    try:
        shell, removed = delete_pillar(before, index)
    except ShellEditError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)
    name = pillar_name(removed)
    rig.room_shell = shell
    rig.room_shell_undo = push_step(rig.room_shell_undo, before, f"{name} deleted")
    await db.flush()
    logger.info("Room shell: rig %s '%s': pillar %d deleted (%s)", rig.id, rig.name, index, name)
    return _pillar_answer(
        rig, index, shell, removed=removed,
        message=f"{name} was taken out of the stored room. No fixture was moved.",
    )


async def _add_pillar(db: AsyncSession, rig: Rig, body: ShellItemAdd) -> Dict[str, Any]:
    before = rig.room_shell
    try:
        shell, item, index = add_pillar(before, **_pillar_fields(body))
    except ShellEditError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)
    name = pillar_name(item)
    moves, words = _pillar_slides(rig, shell, item)
    apply_moves(rig.fixtures, moves)
    rig.room_shell = shell
    rig.room_shell_undo = push_step(
        rig.room_shell_undo, before, _pillar_step_label(f"{name} added", moves), fixtures=moves, kind=PILLARS,
    )
    await db.flush()
    logger.info(
        "Room shell: rig %s '%s': pillar %d added (%s), %d fixtures slid clear", rig.id, rig.name, index, name,
        len(moves),
    )
    answer = _pillar_answer(
        rig, index, shell, item=item,
        message=f"{name} was added to the stored room as a pillar.{words}",
    )
    answer["fixtures_moved"] = moves
    return answer


@router.patch("/rigs/{rig_id}/room-shell/{kind}/{index}")
async def edit_room_shell_item(
    rig_id: int,
    kind: str,
    index: int,
    body: ShellItemPatch,
    db: AsyncSession = Depends(get_db),
):
    """Rename, move, resize, raise or turn one raised area, overhead line or ring of the stored room.

    `kind` is the list it is stored in (`risers`, `truss_lines`, `truss_rings`)
    and `index` its place in that list, from 0. A moved line keeps its length
    and heading (services/room_scan/edit.py).

    The fixtures hung on a line or ring go with it unless `carry_fixtures` is
    false: shifted with a move, raised with a height, swung about a line's
    middle with a turn, spread along it with a length, moved out or in with a
    ring's radius (services/room_scan/carry.py). `fixtures_moved` lists them.
    Only their positions and headings change: no patch, mode or tag. An edit
    that would carry one out of the room and the 2 m round it is refused whole
    (422).

    A raised area takes the fixtures standing on it in the same way: shifted
    with a move, raised with its height or its `base_height`, kept at the
    same share of a footprint made bigger or smaller, and swung a quarter
    turn when its width and depth change places. `heading_deg` stands it at
    any heading (its width along it, its depth square to it), and swings what
    stands on it about its middle by the turn. `riser_kind` makes it a
    stage, a riser or a booth where it is in its list; `first_stage` in the
    answer is the place of the stage a suggestion would put floor lights on.
    `is_dj_booth` true marks it, whatever kind it is, as the DJ's booth and
    takes the mark off any other raised area; false takes it off this one;
    and one made another kind loses the mark unless the same request sets
    it. `dj_booth` in the answer is the place of the marked raised area, or
    null. The mark moves nothing: it says where the 3D view puts the decks
    and the DJ, and what its DJ and Floor cameras look at.

    A raised area that is moved, raised, turned or given a quarter turn also takes
    the other raised areas standing on it (the middle of the footprint inside
    its footprint, the base within 0.1 m of its top), and the fixtures
    standing on those, as one piece. `items_moved` lists those areas, each
    with where it was and where it went. One that would end up outside the
    room and the 2 m round it, or above the ceiling, refuses the whole edit
    (422), as a fixture does. `carry_fixtures` false leaves them all.

    The scan's undo record is left alone, and nothing reaches a device. The
    room as it was is kept with what the edit carried, so both are undone
    together (POST .../room-shell/undo); an edit that changes nothing leaves
    no step behind.
    """
    rig = await _rig_with_fixtures(db, rig_id)
    _not_during_locate(rig, "edit the room")
    before = rig.room_shell
    if kind == PILLARS:
        return await _edit_pillar(db, rig, index, body)
    carry = body.carry_fixtures is not False
    try:
        shell, item = edit_item(before, kind, index, **body.for_kind(kind, exclude={"carry_fixtures"}))
        done = edit_words(kind, before[kind][index], item)
        shell, moves, stacked = _with_what_it_carries(rig, before, kind, index, shell, item, carry and done is not None)
    except ShellEditError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)
    if done is not None:
        shell = _store_edit(rig, before, shell, kind, moves, stacked, done)
        await db.flush()
        logger.info(
            "Room shell: rig %s '%s': %s %d: %s (%d fixtures and %d raised areas carried)",
            rig.id, rig.name, kind, index, done, len(moves), len(stacked),
        )
    return {
        "rig_id": rig.id, "kind": kind, "index": index, "item": item, "room_shell": shell,
        # For a raised area: what it now is, and which raised area is the room's first stage (or null).
        "riser_kind": item.get("kind") if kind == "risers" else None,
        "first_stage": first_stage(shell),
        # The place of the raised area marked as the DJ's booth, or null when none is.
        "dj_booth": dj_booth_place(shell),
        "changed": done is not None,
        "undo": undo_summary(rig.room_shell_undo),
        "carry_fixtures": carry,
        "fixtures_moved": moves,
        # The other raised areas that stood on this one and went with it: {kind, index, name, from, to}.
        "items_moved": areas_report(stacked),
        "message": (
            carried_words(kind, item, len(moves), carry, areas=len(stacked)) + pillar_words_for(moves)
            if done is not None else "Nothing was changed."
        ),
    }


@router.delete("/rigs/{rig_id}/room-shell/{kind}/{index}")
async def delete_room_shell_item(
    rig_id: int,
    kind: str,
    index: int,
    db: AsyncSession = Depends(get_db),
):
    """Take one raised area, overhead line or ring out of the stored room.

    The items after it move up one place. No fixture is moved: one that hung
    on a deleted truss stays where it is. POST .../room-shell/undo brings it
    back, to the place in its list it had.
    """
    rig = await _rig(db, rig_id)
    _not_during_locate(rig, "edit the room")
    before = rig.room_shell
    if kind == PILLARS:
        return await _delete_pillar(db, rig, index)
    try:
        shell, removed = delete_item(before, kind, index)
    except ShellEditError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)
    name = item_name(kind, removed)
    # Its carry-over entry goes with it, and those after it in its list move up one place (slice 37).
    shell = after_delete(shell, kind, index)
    rig.room_shell = shell
    rig.room_shell_undo = push_step(rig.room_shell_undo, before, f"{name} deleted")
    await db.flush()
    logger.info("Room shell: rig %s '%s': %s %d deleted (%s)", rig.id, rig.name, kind, index, name)
    return {
        "rig_id": rig.id,
        "kind": kind,
        "index": index,
        "removed": removed,
        "room_shell": shell,
        # A deleted DJ booth takes its mark with it: null then, and the place of the marked one otherwise.
        "dj_booth": dj_booth_place(shell),
        "undo": undo_summary(rig.room_shell_undo),
        "message": f"{name} was taken out of the stored room. No fixture was moved.",
    }


# Declared before the route that adds to a list: "undo" is not a list of the room.
@router.get("/rigs/{rig_id}/room-shell/undo")
async def preview_room_shell_undo(rig_id: int, db: AsyncSession = Depends(get_db)):
    """How many edits to the stored room can be undone, and what the next undo takes back. Writes nothing."""
    rig = await _rig(db, rig_id)
    return {"rig_id": rig.id, **undo_summary(rig.room_shell_undo)}


@router.post("/rigs/{rig_id}/room-shell/undo")
async def undo_room_shell_edit(rig_id: int, db: AsyncSession = Depends(get_db)):
    """Take back the latest edit made to the stored room by hand: one edit for each call.

    The whole room goes back to what it was before that edit: a deleted item
    is in its old place in its list, a renamed one has its old name, and the
    hanging heights are what they were. The fixtures that edit carried with a
    truss go back to where they hung (`fixtures_restored`), except one that
    has been moved since, which is left alone and listed with the reason
    (`fixtures_skipped`). No other fixture is moved, and the scan's own
    undo record (POST .../room-scan/undo) is left alone. An undo cannot itself
    be undone. `outside` lists what the walls, as they are again, leave
    outside them: an undone change to the walls changes that.
    """
    rig = await _rig_with_fixtures(db, rig_id)
    _not_during_locate(rig, "undo the room edit")
    record, step = pop_step(rig.room_shell_undo)
    if step is None:
        raise HTTPException(status_code=409, detail="There is no edit to the room left to undo.")
    rig.room_shell = step["shell"]
    rig.room_shell_undo = record
    # The fixtures the edit carried with its truss go back with it.
    restored, skipped = put_back(rig.fixtures, step.get("fixtures"))
    await db.flush()
    label = step.get("label") if isinstance(step.get("label"), str) else ""
    logger.info(
        "Room shell: rig %s '%s': undone: %s (%d fixtures put back, %d left alone)",
        rig.id, rig.name, label, len(restored), len(skipped),
    )
    return {
        "rig_id": rig.id,
        "undone": label,
        "room_shell": step["shell"],
        "undo": undo_summary(record),
        "fixtures_restored": restored,
        "fixtures_skipped": skipped,
        # After the fixtures are back: one that was carried outside the walls is no longer there.
        "outside": outside_report(step["shell"], rig.fixtures),
        "message": (
            (f"Undone: {label}. " if label else "The last room edit was undone. ")
            + put_back_words(len(restored), len(skipped), step.get("kind"))
        ),
    }


@router.post("/rigs/{rig_id}/room-shell/{kind}", status_code=201)
async def add_room_shell_item(
    rig_id: int,
    kind: str,
    body: ShellItemAdd,
    db: AsyncSession = Depends(get_db),
):
    """Put a raised area, overhead line or ring into the stored room by hand.

    `kind` is the list it goes in (`risers`, `truss_lines`, `truss_rings`); it
    goes at the end, so nothing else changes place. It is marked as added by
    hand, not as the scan's (`added_by_hand`). A raised area added with
    `is_dj_booth` true is the DJ's booth, and the mark comes off any other
    (`dj_booth` in the answer is its place). No fixture is moved and nothing
    reaches a device. POST .../room-shell/undo takes it out again.

    `kind` `pillars` adds a pillar (slice 45): one added where a fixture
    stands slides that fixture clear of it (slice 49, `fixtures_moved`), in
    the same undo step.
    """
    # A pillar added slides any fixture standing where it goes (slice 49): those are read with it.
    rig = await (_rig_with_fixtures if kind == PILLARS else _rig)(db, rig_id)
    _not_during_locate(rig, "add to the room")
    before = rig.room_shell
    if kind == PILLARS:
        return await _add_pillar(db, rig, body)
    try:
        shell, item, index = add_item(before, kind, **body.for_kind(kind))
    except ShellEditError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)
    name = item_name(kind, item)
    rig.room_shell = shell
    rig.room_shell_undo = push_step(rig.room_shell_undo, before, f"{name} added")
    await db.flush()
    logger.info("Room shell: rig %s '%s': %s %d added (%s)", rig.id, rig.name, kind, index, name)
    return {
        "rig_id": rig.id,
        "kind": kind,
        "index": index,
        "item": item,
        "room_shell": shell,
        "dj_booth": dj_booth_place(shell),
        "undo": undo_summary(rig.room_shell_undo),
        "message": f"{name} was added to the stored room as a {KINDS[kind]}. No fixture was moved.",
    }


# ---------------------------------------------------------------------------
# Carrying a lost name and trim over (slice 36)
# ---------------------------------------------------------------------------

class CarryOverEntry(BaseModel):
    """One entry of `hand_edits.carry_over`, sent back as the scan's answer gave it.

    Keys the answer has and this does not read (`reason`, `warning`) are
    passed over. Nothing is held to a type here, for the reason given on
    ShellItemEdit: carry_over.py refuses what is not right in a sentence.
    """
    kind: Optional[Any] = None
    new_index: Optional[Any] = None
    new_name: Optional[Any] = None
    edits: Optional[Any] = None
    old_name: Optional[Any] = None
    old_trim_or_height: Optional[Any] = None
    old_base_height: Optional[Any] = None
    # As for a PATCH: left out (or null), the fixtures hung on a truss whose trim changes go with it.
    carry_fixtures: Optional[bool] = True


@router.post("/rigs/{rig_id}/room-scan/carry-over")
async def carry_over_lost_edit(rig_id: int, body: CarryOverEntry, db: AsyncSession = Depends(get_db)):
    """Put a name and trim a scan applied again could not keep onto the item it read in its place.

    The body is one entry of the applied answer's `hand_edits.carry_over`
    (services/room_scan/carry_over.py). Only the fields in its `edits` are
    written: the old name, a line's or ring's old trim, a raised area's old
    height and base height. Each is marked as set by hand, as Edit Room marks
    it, so the next scan keeps it. The fixtures hung on a truss whose trim
    changes, or standing on a raised area whose height does, go with it by
    Edit Room's own rules (as PATCH .../room-shell/{kind}/{index}); none
    otherwise. One step of the room's Undo (POST .../room-shell/undo).

    409 where the room has changed since: the item at `new_index` is no longer
    there or no longer called `new_name`. 422 for an entry that is not one, or
    a trim the room does not hold. Nothing reaches a device.
    """
    rig = await _rig_with_fixtures(db, rig_id)
    _not_during_locate(rig, "edit the room")
    before = rig.room_shell
    carry = body.carry_fixtures is not False
    try:
        shell, item, done = carry_over(before, body.model_dump(exclude={"carry_fixtures"}))
        kind, index = body.kind, body.new_index
        shell, moves, stacked = _with_what_it_carries(rig, before, kind, index, shell, item, carry and done is not None)
    except ShellEditError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)
    if done is not None:
        # The entry is spent (slice 37): with every other one for that item, which would be stale now.
        stored = _store_edit(rig, before, without_targets(shell, [(kind, index)]), kind, moves, stacked, done)
        await db.flush()
        logger.info(
            "Room scan carry-over: rig %s '%s': %s %d: %s (%d fixtures and %d raised areas carried)",
            rig.id, rig.name, kind, index, done, len(moves), len(stacked),
        )
    else:
        # Nothing to put back, so no step: but the entry is spent all the same, and the dialog's button with it.
        stored = without_targets(before, [(kind, index)])
        if stored is not before:
            rig.room_shell = stored
            await db.flush()
    return {
        "rig_id": rig.id, "kind": kind, "index": index, "item": item, "room_shell": stored,
        "changed": done is not None,
        "undo": undo_summary(rig.room_shell_undo),
        "fixtures_moved": moves,
        "items_moved": areas_report(stacked),
        "pending_carry_over": pending(stored),
        "message": (
            f"{done}. {carried_words(kind, item, len(moves), carry, areas=len(stacked))}{pillar_words_for(moves)}"
            if done is not None else f"{item_name(kind, item)} already has it. Nothing was changed."
        ),
    }


@router.get("/rigs/{rig_id}/room-scan/carry-over")
async def read_pending_carry_over(rig_id: int, db: AsyncSession = Depends(get_db)):
    """What the last scan applied lost that can still be put back (slice 37). Writes nothing.

    The entries of its `hand_edits.carry_over` not yet carried over, each as
    the answer gave it with the `message` of its warning. The same list is in
    the stored room as `room_shell.pending_carry_over` (left out when empty).
    An entry goes when it is carried over, when its item is renamed,
    re-trimmed, raised or deleted in Edit Room, and with the room when the room
    is read again or taken off; the room's Undo brings it back.
    """
    rig = await _rig(db, rig_id)
    entries = pending(rig.room_shell)
    return {"rig_id": rig.id, "carry_over": entries, "count": len(entries)}


class CarryOverAll(BaseModel):
    """Every entry to keep at once ("Keep all"), each as the scan's answer gave it."""
    # Not held to a type here, for the reason given on ShellItemEdit: refused in a sentence by carry_over.py.
    entries: Optional[Any] = None
    carry_fixtures: Optional[bool] = True


@router.post("/rigs/{rig_id}/room-scan/carry-over/all")
async def carry_over_all_lost_edits(rig_id: int, body: CarryOverAll, db: AsyncSession = Depends(get_db)):
    """Put every name and trim in `entries` back at once, as ONE step of the room's Undo (slice 37).

    All or none: each entry is carried as POST .../room-scan/carry-over
    carries one, onto the room as the ones before it left it, and where any
    one is refused (409 stale, 422 not an entry, or a trim the room does not
    hold) the whole request is, and nothing is written. Two entries for the
    same item are a 422 naming both: the operator chooses which, one at a
    time. A fixture that two of them would each move is a 422 as well.
    `carried` says per entry what was put back.
    """
    rig = await _rig_with_fixtures(db, rig_id)
    _not_during_locate(rig, "edit the room")
    original = rig.room_shell
    carry = body.carry_fixtures is not False
    try:
        # Edit Room's rules for each item, from the room as the entries before it left it.
        shell, carried, moves, stacked, labels = carry_all(
            original, body.entries,
            lambda was, kind, index, edited, item: _with_what_it_carries(rig, was, kind, index, edited, item, carry),
        )
    except ShellEditError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)

    for entry in carried:
        done, kind, item = entry.pop("done"), entry["kind"], entry["item"]
        entry["message"] = (
            f"{done}. {carried_words(kind, item, entry['fixtures_moved'], carry)}"
            if done is not None else f"{item_name(kind, item)} already has it. Nothing was changed."
        )
    shell = without_targets(shell, [(entry["kind"], entry["index"]) for entry in carried])
    changed = [entry for entry in carried if entry["changed"]]
    if changed:
        # The label of the one Undo step: what it was for one, how many for more.
        done = labels[0] if len(labels) == 1 else f"{len(labels)} names and trims kept from the last scan"
        kinds = {entry["kind"] for entry in changed}
        shell = _store_edit(rig, original, shell, kinds.pop() if len(kinds) == 1 else None, moves, stacked, done)
        logger.info(
            "Room scan carry-over: rig %s '%s': kept all: %d of %d entries (%d fixtures and %d raised areas carried)",
            rig.id, rig.name, len(changed), len(carried), len(moves), len(stacked),
        )
    elif shell is not original:
        rig.room_shell = shell
    await db.flush()
    return {
        "rig_id": rig.id,
        "carried": carried,
        "room_shell": shell,
        "changed": bool(changed),
        "undo": undo_summary(rig.room_shell_undo),
        "fixtures_moved": moves,
        "items_moved": areas_report(stacked),
        "pending_carry_over": pending(shell),
        "message": (
            f"Kept {len(changed)} of {len(carried)} from the last scan, as one step of Undo: "
            + " ".join(entry["message"] for entry in carried)
            if changed else "Every item already has it. Nothing was changed."
        ),
    }
