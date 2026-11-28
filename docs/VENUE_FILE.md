# Venue file

One rig and everything stored with it, as one `.ilsvenue` file. Use it to
prepare a venue on one PC and load it on another, or to keep a copy you can
restore after a reinstall.

- **Save venue file**: on the rig list, press the export button on a rig's
  card (the **Import / Export** dialog opens on its Export tab), then press
  **Save venue file**. The browser saves `<rig name>.ilsvenue`. Saving only
  reads: the rig does not change and nothing reaches a device.
- **Load venue file**: **New Rig** → **Import File**, choose **Venue file
  (.ilsvenue)**, pick the file, press **Load venue file**. The file always
  becomes a **new** rig. It never writes to an existing rig and never adds to
  or changes the fixture library. The summary stays on screen until you press
  **Open rig**, so you can read what was left out.

This is not the venue import of MVR or grandMA2 files from other software
(`/api/import/venue`); that reads a scene, this restores one of our own rigs.

API: `GET /api/rigs/{rig_id}/export/venue-file` answers `application/zip`,
named `<rig name>.ilsvenue` (letters, digits, `-` and `_`; `rig_<id>` when the
name has none); 404 for an unknown rig. `POST /api/rigs/import/venue-file`
takes the file as multipart field `file` and answers the summary below, or
400 with the reason in `detail`. Code: `backend/app/services/rig/venue_file.py`;
frontend in `frontend/src/components/rig/ImportExportDialog.tsx` and
`frontend/src/utils/venueFile.ts`.

## What is in it

The file is a zip:

| Member | What it is |
| --- | --- |
| `venue.json` | The rig, its fixtures and the stage plot calibration (below). |
| `stage_plot.png` / `.jpg` / `.webp` | The stage plot image, when the rig has one. Only these names are allowed. |

`venue.json`:

| Key | What it holds |
| --- | --- |
| `format` | Always `"ils-venue"`. |
| `format_version` | `1` today. |
| `app_version`, `exported_at` | The app that wrote it and when (UTC). For a reader; loading does not depend on them. |
| `rig` | Every column of the rig: name, venue, stage size, room shell, focus points, room scan and the rest. |
| `fixtures` | One entry per fixture in the rig: every column (name, DMX universe and address, position, rotation, group, ...) plus `profile` and `mode` (below). |
| `groups` | Each group name with its fixture count. A summary for a reader only: loading reads each fixture's `group_name`. |
| `stage_plot` | `filename`, `calibration` and `file` (the image member), or `null`. |

The column lists are read from the database tables, so a column added later
travels without anyone updating the venue file. What does **not** travel, on
purpose:

- **Ids and timestamps**: they belong to the database the rig was in.
- **Which rig is active**: loading must never change the live rig on this PC.
  The new rig takes the same rule as every other new rig: it is active only
  when no rig is.
- **The undo histories** (room scan, room shell, readiness fixes): they name
  fixtures by their old ids and describe edits made on the other PC.
- The stage plot's type, byte size and pixel size: they are read again from
  the image on load, never trusted from the file.

### Fixture profiles

A fixture's profile is written as a reference, not as an id:
`manufacturer`, `model`, `fixture_type`, `gdtf_id`, `source`, `source_id`;
its mode as `name` and `channel_count`. On load the profile must already be in
this PC's fixture library. It is matched **exactly**, first hit wins:

1. the same GDTF id;
2. the same library source and source id;
3. the same manufacturer and model, ignoring case.

A near match is not a match: the wrong profile means the wrong channels. A
fixture whose profile is not found is **left out** and listed with the reason
(for example "no fixture profile Acme Spot in this fixture library"). Import
the profile (GDTF, or from the library) and load the file again.

A mode is matched by name (exactly, then ignoring case) and channel count. When
the profile is found but the mode is not, the fixture **loads with no mode**
and the summary warns you to check the patch.

## The summary

After a load the dialog shows:

- the new rig's name, and when a rig of that name already exists, that it was
  saved as `<name> (imported)`, then `(imported 2)` and so on;
- `<n> of <m> fixtures loaded`, the number of groups and focus points;
- whether a room and a stage plot came in, and whether the plot is calibrated;
- **fixtures to check**: one line for every fixture left out (with the reason)
  and every fixture loaded with a warning.

The server's answer, for scripts:

| Field | Meaning |
| --- | --- |
| `rig_id`, `rig_name` | The new rig. |
| `name_in_file`, `renamed` | The name the file held, and whether it was taken. |
| `fixtures_in_file`, `fixtures_imported`, `fixtures_skipped` | Counts. |
| `profiles_matched` | Distinct library profiles the fixtures matched. |
| `groups`, `focus_targets` | Counts in the new rig. |
| `room_shell`, `stage_plot`, `stage_plot_calibrated` | What came in. |
| `skipped` | `{index, name, reason}` per fixture left out. `index` is its place in the file. |
| `warnings` | `{index, name, warning}` per fixture loaded with a problem. |
| `format_version`, `app_version`, `exported_at` | From the file. |

A single bad fixture entry (an address that is not a number, a DMX address
outside 1 to 512) is left out and listed; it does not stop the rest loading.

## Files that are refused

The whole file is refused with a 400, and **nothing is created**, when:

- it is not a readable zip, or has no `venue.json`, or `venue.json` is not
  valid JSON;
- its `format` is not `ils-venue`;
- its `format_version` is newer than this app reads ("written by a newer
  version of the app ... Update the app to load it");
- an entry has an unsafe path (`..`, an absolute path, a backslash or a drive
  letter);
- the stage plot names a member other than the three image names, the member
  is missing, or it is not a PNG, JPEG or WebP image;
- a rig value has the wrong type (for example stage width not a number);
- it is too large: over 50 MB as uploaded, `venue.json` over 20 MB unpacked,
  more than 64 entries, more than 10,000 fixtures, or a stage plot image over
  the stage plot limit ([STAGE_PLOT.md](STAGE_PLOT.md)).

The dialog shows the server's sentence as is.

## Versions

`format_version` goes up only when a change means an older app would read the
file wrongly. An app reads every version up to its own and refuses newer ones
with the sentence above. A file from an older app that lacks a column added
since loads with that column's default.

Tests: `backend/tests/integration/test_venue_file.py` (round trip, existing
rigs untouched, name clash, profile matching, refused files),
`frontend/src/__tests__/venueFile.test.ts` (the two API calls through a
stubbed axios adapter, the summary text) and
`frontend/src/__tests__/ImportExportDialogVenueFile.test.tsx` (the dialog and
the rig list).
