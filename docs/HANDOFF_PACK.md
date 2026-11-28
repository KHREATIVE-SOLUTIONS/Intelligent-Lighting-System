# Venue handoff pack

Everything needed to program a venue's rig, in one zip. Press **Download
handoff pack** at the foot of the Readiness panel, or in the MA2 / MVR export
dialog. One press, no confirm step.

- If any readiness check **Fails**, a warning line shows above the button. It
  never blocks the download: the pack says the same in README.txt and
  readiness.md.
- The pack is built from the rig as it is at that moment. It **reads only**:
  nothing in the rig changes, nothing is written to disk on the server, and
  nothing is sent to a device or a console.

API: `GET /api/rigs/{rig_id}/handoff-pack` answers `application/zip`, named
`<rig>_handoff_pack.zip`; 404 for an unknown rig. The printable patch sheet
alone: `GET /api/rigs/{rig_id}/patch-sheet` (see below). Code:
`backend/app/services/rig/handoff_pack.py`.

## What is in it

| File | What it is |
| --- | --- |
| `README.txt` | What each file is, which positions are guessed or missing, every **Fail** check, any missing file and why, and the export notes. Read it first. |
| `patch.csv` | One row per fixture (columns below). |
| `groups.csv` | `group`, `fixture_ids`: every group, its fixture ids in patch order, space separated. |
| `readiness.md` | The readiness report in words, worst first, with the time it was read (UTC). |
| `patch-sheet.html` | The printable patch sheet (below), the same page **Open printable patch sheet** shows. |
| `<rig>_ma2.xml` | grandMA2 fixture layer XML, the same bytes as `.../export/ma2-xml`. |
| `<rig>_ma2_script.txt` | grandMA2 command-line script, the same bytes as `.../export/ma2-macro`. |
| `<rig>.mvr` | MVR for MA3D, Capture or another visualiser, the same bytes as `.../export/mvr`. |
| `<rig>_ma2_starter_presets.txt` | grandMA2 dimmer, colour and beam starter presets ([CONSOLE_EXPORT.md](CONSOLE_EXPORT.md#grandma2-starter-presets)). On by default; `?starter_presets=false` leaves it out. |
| `<rig>_ma2_starter_cues.txt` | grandMA2 starter cue lists: a colour and a dimmer cue list per group, on Sequence and Executor 1.101 upward ([CONSOLE_EXPORT.md](CONSOLE_EXPORT.md#grandma2-starter-cue-lists)). On by default; `?starter_cues=false` leaves it out. It uses the starter presets, so `?starter_presets=false` leaves it out too, and README.txt says so under **LEFT OUT**. |
| `<rig>_ma2_starter_effects.txt` | grandMA2 starter effects per group: Dimmer Wave at Effect 101 + 3i, Circle at 102 + 3i, Tilt Wave at 103 + 3i (`i` = the group's place, from 0). Circle and Tilt Wave go only to fixtures with pan and tilt. No executor is used ([CONSOLE_EXPORT.md](CONSOLE_EXPORT.md#grandma2-starter-effects)). On by default; `?starter_effects=false` leaves it out. It uses no preset, so `?starter_presets=false` keeps it. |
| `<rig>_ma2_look_effects.txt` | The app's own look library looks as grandMA2 effects, one per look per group: movement (tilt, sweep, circle) and dimmer chase, named after the look, at Effect 501 + 64i + slot (slots listed in its header). Seven groups fit before Effect 999. Speeds are held under the library's head-speed limit and its flash limit (2.5 a second, under 3). Strobe, blinder, colour and levels are never in an effect. Looks that cannot be one are listed with the reason ([CONSOLE_EXPORT.md](CONSOLE_EXPORT.md#grandma2-look-library-effects)). On by default; `?look_effects=false` leaves it out. It uses no preset and no starter effect. |

Paste the grandMA2 files in this order: `<rig>_ma2_script.txt` (patch and
groups), then `<rig>_ma2_starter_presets.txt`, then
`<rig>_ma2_starter_cues.txt`, then `<rig>_ma2_starter_effects.txt`, then
`<rig>_ma2_look_effects.txt`. Each one selects what the ones before store. The
two effects files need only the script's groups and fixture ids, and their
numbers do not overlap.
The **Starter presets**, **Starter cue lists**, **Starter effects** and **Look
library effects** checkboxes next to the button send the four flags. The cue
lists box is greyed out while the presets box is unticked. The two effects
boxes stay live.

None of the starter files or the look library effects file has been pasted
into a real grandMA2 or onPC. The effect keywords (`EffectForm`, `EffectLow`,
`EffectHigh`, `EffectBPM`, `EffectPhase`, `EffectWidth`) were not checked
against the MA help. The look effects also rely on unchecked behaviour: a
speed per effect line, phase ranges past 360, and a line passing over a
fixture without its attribute. Try one effect on the desk before pasting the
rest. CONSOLE_EXPORT.md lists what is unverified.

The console files come from the same writers as the export routes, with their
defaults (no "(position unconfirmed)" in names, groups from 1, notes on). See
[CONSOLE_EXPORT.md](CONSOLE_EXPORT.md) for what still has to be done on the desk.

### patch.csv columns

| Column | Meaning |
| --- | --- |
| `fixture_id` | The console fixture id: the same number the MA2 and MVR files and `groups.csv` use. |
| `name` | The fixture's name. |
| `type` | Maker and model as a console lists them; `manufacturer` and `model` follow separately. |
| `mode`, `channels` | The DMX mode and its channel count. **Blank when the fixture has no mode** (an imported venue often has none yet; run Set modes). A guessed footprint is never written. |
| `universe`, `address` | Universe **counted from 1**, as the readiness checks and a console count it; address 1-512. |
| `position_name` | Where it hangs: the file's hang position, else the scanned truss it hangs on, else a guess from where it stands ("Front truss", "SL tower"). Blank when it has no position. |
| `x`, `y`, `z` | Metres, in this system's stage axes (X across, Y up, -Z upstage). Blank when it has no position. |
| `position` | `confirmed` (read from a file, or confirmed by a person), `guessed` (a layout guessed it and nobody has checked), or `none` (never placed). |
| `groups` | Every group it is in, the patch-sheet group first, separated by `; `. |
| `rig_fixture_id` | This system's own row id, the id the readiness API names. |

## Printable patch sheet

Press **Open printable patch sheet** next to **Download handoff pack**. It opens
in a new tab; print it with the browser's Print (landscape, A4 or Letter). The
app fetches the sheet with the operator token and shows it from a blob URL,
because every `/api` route needs the token and a bare link would not carry it.
If the browser blocks the tab, the panel says so.

API: `GET /api/rigs/{rig_id}/patch-sheet` answers `text/html`, one
self-contained page: inline CSS, no script, no external file, every value
HTML-escaped. 404 for an unknown rig. Reads only. Code:
`backend/app/services/rig/patch_sheet.py`.

- **Head:** rig name, when it was generated (UTC), and a summary line: fixture
  count, the universes used, how many positions are guessed or not placed, and
  how many readiness checks Fail and Warn.
- **Patch:** one section per universe, each starting on a new printed page,
  the table header repeated on every page. Sorted by universe, then address,
  then fixture id. Columns: console fixture id, name, profile, mode, channels,
  universe (from 1), address, `universe.address`, position name, X/Y/Z,
  placed (`confirmed`, **GUESSED - check in the room**, or **none - not
  placed**) and groups. A guessed row is shaded and also says so in words, and
  its position name ends "(guessed)".
- **Groups:** every group, its fixture count and console fixture ids.
- **Readiness:** the overall status and each Fail and Warn check in words,
  worst first, with its console fixture ids. OK checks are left out.

`?universe=N` (from 1) prints that universe's table only; the summary, groups
and readiness still describe the whole rig. A universe with no fixtures says
"No fixtures in universe N."; 0 or less is a 422.

The rows are the same ones `patch.csv` holds (`patch_rows()` works both out),
printed in address order instead of patch order.

## When a file is missing

Each console file, and the patch sheet, is written on its own. If a writer stops with an error, that
file is left out and the rest of the pack is still built. README.txt lists it
under **MISSING FILES** and readiness.md under **Missing from this pack**, each
with the error. The readiness report's grandMA2 or MVR export check will
usually show the same failure.

## What it leaves out

- GDTF files the system does not hold are not in the MVR (the README's export
  notes name them), as with the plain MVR download.
- Demo presets have no pack: it is for a database rig, which has a readiness
  report.
