"""
Venue handoff pack
==================

Everything an operator walks away with to program a rig, as one zip built in
memory (nothing is written to disk, nothing is sent anywhere):

- patch.csv       one row per fixture: console id, name, type, mode, address, place
- groups.csv      every group with its fixture ids in patch order
- readiness.md    the readiness report in words, worst first, with the time it was read
- patch-sheet.html  the printable patch sheet (services/rig/patch_sheet.py), the same
  rows as patch.csv, one universe per printed page
- focus-presets.csv  every focus target against every moving head (services/focus_presets)
- <rig>_ma2.xml, <rig>_ma2_script.txt, <rig>.mvr   the console exports, from the
  same writers the export routes use (console_export/ma2.py and mvr.py); the
  script carries the focus presets as Position presets
- function-walk.md, function-walk.csv   each fixture's last function walk
  (services/fixture_test/walk_report.py): pass, fail with what failed and the
  notes, no response (the light did not respond at all), skipped or not walked;
  the patch it was walked on; when; STALE where the fixture was re-patched since
  (the rule readiness uses). The patch sheet has the same section. A rig never
  walked says so in one line.
- README.txt      what each file is, which positions are guessed, any Fail check,
  the function walk summary line with any failed, no response or stale fixture,
  and any file that is missing because its writer failed

A writer that fails (the patch sheet included) leaves its file out; the pack is still built and both
README.txt and readiness.md say which file is missing and why. See
docs/HANDOFF_PACK.md.

Ids: "fixture id" is the console's fixture id (ExportFixture.number), the same
number the MA2 and MVR files in the pack use. Universes are counted from 1, as
the readiness checks and a console count them.
"""

import csv
import io
import zipfile
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from app.services.console_export.ma2 import ma2_script, ma2_xml
from app.services.console_export.model import ExportRig, from_rig
from app.services.console_export.mvr import mvr_bytes
from app.services.fixture_test import walk_report
from app.services.focus_presets.table import build_table as build_focus_table, focus_csv
from app.services.rig.patch_sheet import (  # noqa: F401 - POSITION_* and worst_first are re-exported
    POSITION_CONFIRMED, POSITION_GUESSED, POSITION_NONE, STATUS_WORDS as _STATUS_WORDS,
    console_ids, patch_rows, patch_sheet_html, worst_first,
)
from app.services.rig.readiness import FAIL, OK, WARN, _key_id, readiness

PATCH_COLUMNS = [
    "fixture_id", "name", "type", "manufacturer", "model", "mode", "channels",
    "universe", "address", "position_name", "x", "y", "z", "position", "groups", "rig_fixture_id",
]
GROUP_COLUMNS = ["group", "fixture_ids"]
PATCH_SHEET = "patch-sheet.html"
FOCUS_CSV = "focus-presets.csv"
WALK_MD = "function-walk.md"
WALK_CSV = "function-walk.csv"


def patch_csv(rig: Any, rows: Sequence[Any], export: ExportRig) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(PATCH_COLUMNS)
    for r in patch_rows(rig, rows, export):
        writer.writerow([
            r.number, r.name, r.type_name, r.manufacturer, r.model, r.mode, r.channels,
            r.universe, r.address, r.position_name, r.x, r.y, r.z, r.position, "; ".join(r.groups),
            r.row_id if r.row_id is not None else "",
        ])
    return out.getvalue()


def groups_csv(export: ExportRig) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(GROUP_COLUMNS)
    for group in export.groups:
        writer.writerow([group.name, " ".join(str(n) for n in group.numbers)])
    return out.getvalue()


def readiness_md(report: Dict[str, Any], export: ExportRig, read_at: str, missing: Dict[str, str]) -> str:
    numbers = {_key_id(f.key): f.number for f in export.fixtures}
    counts = report["counts"]
    lines = [
        f"# Readiness: {report['rig_name']}",
        "",
        f"Read at {read_at} (UTC). Overall: **{_STATUS_WORDS[report['status']]}** "
        f"({counts[FAIL]} fail, {counts[WARN]} warn, {counts[OK]} ok).",
        "",
        "Worst first. Fixture ids are console fixture ids, as in patch.csv and the console files.",
        "",
    ]
    for check in worst_first(report["checks"]):
        lines.append(f"## {_STATUS_WORDS[check['status']]}: {check['title']}")
        lines.append("")
        lines.append(check["message"])
        if check["fixture_ids"]:
            lines.append("")
            lines.append(f"Fixtures: {console_ids(check, numbers)}.")
        lines.append("")
    if missing:
        lines.append("## Missing from this pack")
        lines.append("")
        for name, why in missing.items():
            lines.append(f"- {name}: {why}")
        lines.append("")
    lines.append(f"What each check means: {report['operator_guide']}.")
    return "\n".join(lines) + "\n"


def readme_txt(
    report: Dict[str, Any], export: ExportRig, read_at: str,
    files: Dict[str, str], missing: Dict[str, str], walk: Optional[Dict[str, Any]] = None,
) -> str:
    guessed = [f for f in export.fixtures if f.position is not None and f.unconfirmed]
    unplaced = [f for f in export.fixtures if f.position is None]
    fails = [c for c in report["checks"] if c["status"] == FAIL]
    lines = [
        f"Venue handoff pack: {export.name}",
        f"Built {read_at} (UTC) from the rig as it was at that moment. Nothing was changed or sent.",
        "",
        "FILES",
    ]
    for name, what in files.items():
        lines.append(f"  {name}")
        lines.append(f"      {what}")
    if missing:
        lines += ["", "MISSING FILES"]
        for name, why in missing.items():
            lines.append(f"  {name}: {why}")
    lines += ["", "POSITIONS"]
    if guessed:
        lines.append(
            f"  {len(guessed)} fixture(s) stand where a layout guessed and nobody has confirmed it "
            "(position = guessed in patch.csv). Check them in the room before focusing."
        )
        lines.append("  Fixture ids: " + ", ".join(str(f.number) for f in guessed))
    if unplaced:
        lines.append(f"  {len(unplaced)} fixture(s) have no position at all (position = none).")
        lines.append("  Fixture ids: " + ", ".join(str(f.number) for f in unplaced))
    if not guessed and not unplaced:
        lines.append("  Every position was read from a file or confirmed by a person.")
    lines += ["", "READINESS"]
    lines.append(f"  Overall: {_STATUS_WORDS[report['status']]}. Full report in readiness.md.")
    if fails:
        lines.append(f"  {len(fails)} check(s) FAIL. Sort them out before programming:")
        for check in fails:
            lines.append(f"  - {check['title']}: {check['message']}")
    else:
        lines.append("  No check fails.")
    lines += ["", "FUNCTION WALK"]
    if walk is None:
        lines.append("  The function walk results could not be read (see MISSING FILES).")
    else:
        lines.append(f"  {walk['line']}")
        numbers = {_key_id(f.key): f.number for f in export.fixtures}
        flagged = [line for f, line in zip(walk["fixtures"], walk_lines(walk, numbers))
                   if f["walked"] and (f["stale"] or f["outcome"] in (walk_report.OUTCOME_FAIL,
                                                                      walk_report.OUTCOME_NO_RESPONSE))]
        if flagged:
            lines.append("  Failed, no response or stale:")
            lines += [f"  - {line}" for line in flagged]
        if any(f["walked"] for f in walk["fixtures"]):
            lines.append("  Every fixture in function-walk.md; every step and note in function-walk.csv.")
    if export.notes:
        lines += ["", "EXPORT NOTES"]
        lines += [f"  - {note}" for note in export.notes]
    if export.disclaimer:
        lines += ["", export.disclaimer]
    lines += [
        "",
        "Universes are counted from 1. Positions are metres in this system's stage axes "
        "(X across, Y up, -Z upstage). See docs/HANDOFF_PACK.md and docs/CONSOLE_EXPORT.md.",
    ]
    return "\n".join(lines) + "\n"


def walk_lines(walk: Dict[str, Any], numbers: Dict[Optional[int], int]) -> List[str]:
    """One line per fixture: console id, name, result, the patch it was walked on, when, any stale marker."""
    lines = []
    for f in walk["fixtures"]:
        head = f"{numbers.get(f['fixture_id'], 'row ' + str(f['fixture_id']))} {walk_report.one_line(f['label'])}"
        if not f["walked"]:
            lines.append(f"{head}: NOT WALKED")
            continue
        line = (f"{head}: {walk_report.outcome_words(f)}. Walked on {walk_report.taken_on_words(f)}"
                f" at {f['walked_at'] or 'an unrecorded time'}.")
        if f["stale"]:
            line += f" {walk_report.stale_words(f)}."
        lines.append(line)
    return lines


def walk_md(walk: Dict[str, Any], numbers: Dict[Optional[int], int], read_at: str) -> str:
    lines = [
        f"# Function walk: {walk['rig_name']}",
        "",
        f"Read at {read_at} (UTC). **{walk['line']}**",
        "",
    ]
    if any(f["walked"] for f in walk["fixtures"]):
        lines += [
            "Each fixture's last function walk, in patch order. Fixture ids are console fixture ids, as in "
            "patch.csv; universes count from 1. A STALE walk was taken before the fixture was re-addressed "
            "or its mode changed: it no longer counts. Every step and note is in function-walk.csv.",
            "",
        ]
        lines += [f"- {line}" for line in walk_lines(walk, numbers)]
        lines.append("")
    lines.append("What the walk is: docs/FUNCTION_WALK.md.")
    return "\n".join(lines) + "\n"


WALK_COLUMNS = [
    "fixture_id", "name", "group", "universe", "address", "mode", "result", "stale", "walked_at",
    "walked_on_universe", "walked_on_address", "walked_in_mode", "step", "step_result", "note", "rig_fixture_id",
]


def walk_csv(walk: Dict[str, Any], numbers: Dict[Optional[int], int]) -> str:
    """One row per fixture per step (one row for a fixture never walked). Universes from 1."""
    cell = walk_report._cell
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(WALK_COLUMNS)
    for f in walk["fixtures"]:
        where = f["taken_on"]
        head = [
            numbers.get(f["fixture_id"], ""), f["label"], f["group"], f["universe"] + 1, f["dmx_address"],
            f["mode"], f["outcome"], ("yes" if f["stale"] else "no") if f["walked"] else "", f["walked_at"],
            where["universe"] + 1 if where else "", where["dmx_address"] if where else "",
            (where.get("mode") or (f"mode id {where['mode_id']}" if where["mode_id"] else "")) if where else "",
        ]
        # A fixture never walked (or a saved walk with no steps) still gets one row.
        steps = f["steps"] or [{"title": "", "note": None,
                                "result": f["outcome"] if f["walked"] else walk_report.SUMMARY_NOT_WALKED}]
        for step in steps:
            writer.writerow([cell(v) for v in head + [step["title"], walk_report.result_words(step["result"]),
                                                      step["note"], f["fixture_id"]]])
    return out.getvalue()


def _walk(
    rig: Any, rows: Sequence[Any], mode_names: Optional[Dict[int, str]],
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """The function walk summary, or None and why it could not be read."""
    try:
        return walk_report.walk_summary(rig, rows, mode_names), None
    except Exception as e:  # noqa: BLE001 - the walk files are left out, the pack still builds
        return None, f"the function walk results could not be read: {type(e).__name__}: {e}"


def _focus(rig: Any, rows: Sequence[Any], export: ExportRig) -> Tuple[Optional[Any], Optional[str]]:
    """The focus table, or None and why it could not be built (the script then goes without presets)."""
    try:
        return build_focus_table(rig, rows, export), None
    except Exception as e:  # noqa: BLE001 - the presets are left out, the pack still builds
        return None, f"the focus presets stopped with an error: {type(e).__name__}: {e}"


def _exports(export: ExportRig, focus: Optional[Any] = None) -> List[Tuple[str, str, Callable[[], bytes]]]:
    stem = export.file_stem()
    return [
        (f"{stem}_ma2.xml", "grandMA2 fixture layer XML: patch, positions and rotations. Import on the desk.",
         lambda: ma2_xml(export).encode("utf-8")),
        (f"{stem}_ma2_script.txt",
         "grandMA2 command-line script: patch, labels, groups" + (", and focus position presets." if focus else "."),
         lambda: ma2_script(export, focus=focus).encode("utf-8")),
        (f"{stem}.mvr", "MVR for MA3D, Capture or another visualiser: patch, positions, rotations, groups.",
         lambda: mvr_bytes(export)),
    ]


def build_handoff_pack(
    rig: Any, rows: Sequence[Any], now: Optional[datetime] = None, mode_names: Optional[Dict[int, str]] = None,
) -> Tuple[bytes, str]:
    """The zip's bytes and its file name. `rows` need `fixture` and `mode` (with channels) loaded.
    `mode_names` (mode id to name) names the mode a stale function walk was taken in."""
    read_at = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M:%S")
    report = readiness(rig, rows)
    export = from_rig(rig, rows)
    numbers = {_key_id(f.key): f.number for f in export.fixtures}
    walk, walk_error = _walk(rig, rows, mode_names)

    built: Dict[str, bytes] = {}
    files: Dict[str, str] = {
        "README.txt": "This file.",
        "patch.csv": "One row per fixture: console fixture id, name, type, mode, channels, universe "
                     "(from 1), address, position name, x/y/z in metres, position "
                     "(confirmed, guessed or none), groups, and the rig's own row id.",
        "groups.csv": "Every group, with its console fixture ids in patch order, space separated.",
        "readiness.md": "The readiness report in words, worst first, with the time it was read.",
    }
    missing: Dict[str, str] = {}
    if walk is None:
        for name in (WALK_MD, WALK_CSV):
            missing[name] = walk_error or "the function walk results could not be read"
    else:
        for name, what, write in (
            (WALK_MD, "Function walk: the summary line, then each fixture's last walk (pass, fail with what "
                      "failed and the notes, no response, skipped, or not walked), the universe, address and mode it was "
                      "walked on, when, and STALE where the fixture was re-patched since. See docs/FUNCTION_WALK.md.",
             lambda: walk_md(walk, numbers, read_at)),
            (WALK_CSV, "Function walk, one row per fixture per step: console fixture id, result, stale, the "
                       "patch it was walked on (universe from 1), when, the step, its answer and note.",
             lambda: walk_csv(walk, numbers)),
        ):
            try:
                built[name] = write().encode("utf-8")
                files[name] = what
            except Exception as e:  # noqa: BLE001 - the file is left out, the pack still builds
                missing[name] = f"the writer stopped with an error: {type(e).__name__}: {e}"
    try:
        built[PATCH_SHEET] = patch_sheet_html(rig, rows, export, report, read_at, walk=walk).encode("utf-8")
        files[PATCH_SHEET] = ("Printable patch sheet: open in a browser and print. One universe per page, "
                              "sorted by address, guessed positions marked, then groups and readiness.")
    except Exception as e:  # noqa: BLE001 - the sheet is left out, the pack still builds
        missing[PATCH_SHEET] = f"the patch sheet stopped with an error: {type(e).__name__}: {e}"
    focus, focus_error = _focus(rig, rows, export)
    if focus is None:
        missing[FOCUS_CSV] = focus_error or "the focus presets could not be built"
    else:
        try:
            built[FOCUS_CSV] = focus_csv(focus).encode("utf-8")
            files[FOCUS_CSV] = ("Focus position presets: one row per target and moving head, pan and tilt in "
                                "degrees and DMX, reachable or why not, position guessed or confirmed. "
                                "The same presets are in the MA2 script. See docs/FOCUS_PRESETS.md.")
        except Exception as e:  # noqa: BLE001 - the CSV is left out, the pack still builds
            missing[FOCUS_CSV] = f"the writer stopped with an error: {type(e).__name__}: {e}"
    for name, what, write in _exports(export, focus):
        try:
            built[name] = write()
            files[name] = what
        except Exception as e:  # noqa: BLE001 - a failed writer leaves its file out, the pack still builds
            missing[name] = f"the writer stopped with an error: {type(e).__name__}: {e}"

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as pack:
        pack.writestr("README.txt", readme_txt(report, export, read_at, files, missing, walk))
        pack.writestr("patch.csv", patch_csv(rig, rows, export))
        pack.writestr("groups.csv", groups_csv(export))
        pack.writestr("readiness.md", readiness_md(report, export, read_at, missing))
        for name, content in built.items():
            pack.writestr(name, content)
    return buffer.getvalue(), f"{export.file_stem()}_handoff_pack.zip"
