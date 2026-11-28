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
  becomes a **new** rig. It never writes to an existing rig and never changes
  a profile already in the fixture library. A fixture profile this PC lacks is
  added from the file (see [Fixture profiles](#fixture-profiles)). The summary
  stays on screen until you press **Open rig**, so you can read what was added
  and what was left out.

This is not the venue import of MVR or grandMA2 files from other software
(`/api/import/venue`); that reads a scene, this restores one of our own rigs.

API: `GET /api/rigs/{rig_id}/export/venue-file` answers `application/zip`,
named `<rig name>.ilsvenue` (letters, digits, `-` and `_`; `rig_<id>` when the
name has none); 404 for an unknown rig. `POST /api/rigs/import/venue-file`
takes the file as multipart field `file` and answers the summary below, or
400 with the reason in `detail`. Code: `backend/app/services/rig/venue_file.py`
and `venue_settings.py`; frontend in
`frontend/src/components/rig/ImportExportDialog.tsx`,
`VenueFileSettingsOffer.tsx` and `frontend/src/utils/venueFile.ts`.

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
| `profiles` | Each fixture profile the rig's fixtures use, once, in full (below). Optional: files written before it existed have none. |
| `settings` | This PC's output target and audio input when the file was saved ([Settings](#settings-output-target-and-audio-input)). Optional: offered on load, never applied by it. |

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

Venues often use profiles imported from GDTF or made by hand on the PC that
saved the file, so the file carries them.

Each fixture names its profile as a reference, not as an id:
`manufacturer`, `model`, `fixture_type`, `gdtf_id`, `source`, `source_id`, and
`key`; its mode as `name` and `channel_count`. `key` (`profile-1`,
`profile-2`, ...) points at the profile's entry in `profiles` and means
nothing outside the file.

Each entry in `profiles` holds `key`, every column of the profile (read from
the table like the rest of the file, less its id and timestamps; enums as
their value, for example `"moving_head"`), and `modes`: each mode's columns
(name, channel count, description) with its `channels`, each channel's
columns (number, type, name, default, min and max value, fine pairing, value
ranges). No database ids.

On load, for each fixture:

1. **The library first.** The reference is matched against this PC's fixture
   library **exactly**, first hit wins:
   1. the same GDTF id;
   2. the same library source and source id;
   3. the same manufacturer and model, ignoring case.

   A near match is not a match: the wrong profile means the wrong channels.
2. **Then the file's own definition**, matched the same way. This finds the
   library profile even when the reference was edited.
3. **Only when neither matches**, the profile is **added** to the library from
   the file, with its modes and channels, and the fixture is patched to it.
   Every fixture that uses that profile shares the one new profile.

A profile already in the library is never changed or overwritten. An added
profile keeps the file's manufacturer, model, GDTF id and every other value,
except three, so it is clear where it came from:

- `source` is `venue_file`;
- `source_id` is the original `source:source_id` as text (for example
  `gdtf:acme-spot`), or empty when the original had neither. A profile that
  was itself added from a venue file keeps its `source_id` as it is when saved
  and loaded again;
- `is_bundled` is false. The bundled set is seeded and backfilled by source
  id, so the added profile is not part of it.

Loading the same file again matches the added profiles (by GDTF id, or by
manufacturer and model when there is no GDTF id) and adds nothing.

A profile in the file whose values are wrong is not added, and only **its
fixtures are left out**, each listed with the reason (for example "its fixture
profile in the file cannot be used: mode 'Extended': channel 1 is listed
twice"). The rest of the file loads. Every value is checked before anything
is written, so a bad profile never leaves part of itself in the library:

- each column takes its type (text not longer than the column, whole numbers,
  numbers, true or false, a known fixture or channel type);
- a manufacturer and a model, and a name on every mode;
- at most 64 modes; each mode 1 to 512 channels, and no more channels listed
  than it has;
- channel numbers from 1 to the mode's channel count, each once; a fine
  channel's coarse channel in that range;
- default, min and max values from 0 to 255, min not above max;
- each JSON value (value ranges, categories, colour temperature range) at most
  64 KB;
- whole numbers that fit in 32 bits, and text the database can store.

Should the database still refuse a profile, that profile alone is undone and
its fixtures are left out ("could not be added to this fixture library").

One limit to know: profiles are told apart by GDTF id, then manufacturer and
model. Two profiles with the same manufacturer and model and no GDTF id (two
hand-made copies with different modes, say) become one on a PC that has
neither: the second matches the first. Give them different model names
before saving.

A mode may list fewer channels than its channel count (some profiles do).
When two entries in `profiles` share a key, neither is used and their fixtures
are left out. An entry that is not an object, or has no key, is ignored.

A fixture whose profile is found neither in the library nor in the file (a
file written before profiles were carried, for example) is **left out** and
listed with the reason ("no fixture profile Acme Spot in this fixture
library"), exactly as before. Import the profile (GDTF, or from the library)
and load the file again.

A mode is matched by name (exactly, then ignoring case) and channel count. When
the profile is found but the mode is not, the fixture **loads with no mode**
and the summary warns you to check the patch.

### Settings: output target and audio input

Saving also writes where the show's output goes and what it listens to, so a
venue's file reminds the next PC of both:

```json
"settings": {
  "output_target": {"protocol": "artnet", "ip_address": "10.0.0.50", "port": 6454,
                    "broadcast": false, "net": 0, "subnet": 1, "universes": [0, 1]},
  "audio_input": {"device_name": "Line In (Scarlett 2i2)", "hostapi": "Windows WASAPI"}
}
```

- `output_target` is the Art-Net target the app is using at the moment of
  saving (the DMX controller's: address, port, broadcast, Net, Sub-Net and
  universes). The app sends Art-Net only, so `protocol` is always `artnet`.
  This target is held in memory; after a restart it comes from the server's
  configuration again.
- `audio_input` is the remembered capture device (`audio_capture.json` next to
  the database: the line-in or loopback the operator picked), by name and the
  host API it was picked under. Left out when no device was picked.

Neither is stored with a rig: this PC has one output target and one audio
input, whichever rig is live. So **loading never changes them**. The load
answer offers them as `suggested_settings`, each next to this PC's current
value, and the dialog shows them under the summary with an **Apply output
target and audio input from this file** box, unticked. Ticking it enables
**Apply**; only that press changes anything, and only the settings that differ
from this PC's and can be used here. Applying sends **nothing to any device**:

- the output target is changed **only while output is off**. When output is
  on, it is not changed and the answer says why ("output is on, so the target
  was not changed ..."). The DMX controller reconnects when its target
  changes, so a change while it is on would send the live show to the new
  address straight away. Output is normally on from boot: turn it off first
  (`POST /api/dmx/disconnect`), apply, then check the target before turning it
  on again;
- the audio device is only **remembered**, as picking it does, without
  starting, stopping or moving capture. A capture already running stays on its
  device until it is started again; after a restart the remembered device is
  used. A device this PC does not list, or one it cannot capture from, is
  **never** remembered: the summary says "device not found on this PC, kept
  the current one". The device is found as at boot: the same name, under the
  file's host API when this PC has it, else the first entry that can be
  captured from.

This is why Apply does not reuse `PUT /api/dmx/config` or
`POST /api/audio/capture/start`: the first reconnects and keeps sending to
the new target, the second opens the device and arms the show. Apply is
`POST /api/rigs/import/venue-file/apply-settings`, with a body shaped like the
`settings` section (either key may be left out). Its answer has
`output_target` and `audio_input`, each `{applied, reason?}`, and `ignored`
like `settings_ignored`.

Each setting is checked on its own, on load and again on Apply. One that fails
is **ignored with its reason** (`settings_ignored`: `{setting, reason}`), and
the other setting and the rest of the load go on:

- the section and each setting must be objects;
- `ip_address` an IPv4 address (Art-Net is IPv4);
- `port` 1 to 65535, `net` 0 to 127, `subnet` 0 to 15, `broadcast` true or
  false (whole numbers only: `true` is not a number);
- `universes` a list of 1 to 64 whole numbers, each 0 to 32767 (a full Art-Net
  Port-Address);
- `device_name` text of 1 to 255 characters, `hostapi` text up to 100.

## The summary

After a load the dialog shows:

- the new rig's name, and when a rig of that name already exists, that it was
  saved as `<name> (imported)`, then `(imported 2)` and so on;
- `<n> of <m> fixtures loaded`, the number of groups and focus points;
- when profiles were added, which: `2 fixture profiles added to this library:
  Acme Spot, Foo Wash` (no line when none were);
- whether a room and a stage plot came in, and whether the plot is calibrated;
- **fixtures to check**: one line for every fixture left out (with the reason)
  and every fixture loaded with a warning;
- **This PC's settings**, when the file has any: the file's output target and
  audio input next to this PC's, any setting ignored and why, a device not
  found on this PC, and the unticked Apply box when there is something to
  apply ([Settings](#settings-output-target-and-audio-input)).

The server's answer, for scripts:

| Field | Meaning |
| --- | --- |
| `rig_id`, `rig_name` | The new rig. |
| `name_in_file`, `renamed` | The name the file held, and whether it was taken. |
| `fixtures_in_file`, `fixtures_imported`, `fixtures_skipped` | Counts. |
| `profiles_matched` | Distinct profiles already in the library that the fixtures matched. Profiles added by this load are not counted here. |
| `profiles_added` | How many profiles this load added to the library from the file. |
| `profiles_added_names` | Their names, `<manufacturer> <model>`, in the order they were added. |
| `groups`, `focus_targets` | Counts in the new rig. |
| `room_shell`, `stage_plot`, `stage_plot_calibrated` | What came in. |
| `skipped` | `{index, name, reason}` per fixture left out. `index` is its place in the file. |
| `warnings` | `{index, name, warning}` per fixture loaded with a problem. |
| `format_version`, `app_version`, `exported_at` | From the file. |
| `suggested_settings` | `output_target` (the file's, plus `current`, `same_as_current`, `output_is_on`) and `audio_input` (plus `current`, `same_as_current`, `found_on_this_pc`, and `note` when not found), each only when the file has it. Not applied. |
| `settings_ignored` | `{setting, reason}` per setting in the file that cannot be used. |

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
- `profiles` is there but is not a list;
- it is too large: over 50 MB as uploaded, `venue.json` over 20 MB unpacked,
  more than 64 entries, more than 10,000 fixtures, more than 1,000 fixture
  profiles, or a stage plot image over the stage plot limit
  ([STAGE_PLOT.md](STAGE_PLOT.md)).

The dialog shows the server's sentence as is.

## Versions

`format_version` goes up only when a change means an older app would read the
file wrongly. An app reads every version up to its own and refuses newer ones
with the sentence above. A file from an older app that lacks a column added
since loads with that column's default.

Carrying `profiles` did not change the version: an app that does not know the
key reads the rest of the file exactly as before (and leaves out fixtures its
library lacks), and a file without the key loads exactly as it always did.
`settings` is the same: an older app ignores it, and a file without it loads
with nothing to offer.

Tests: `backend/tests/integration/test_venue_file.py` (round trip, existing
rigs untouched, name clash, profile matching, profiles carried and added on a
PC without them, library profiles left unchanged, a second load adding
nothing, bad profiles, files without profiles, refused files),
`backend/tests/integration/test_venue_file_settings.py` (settings saved, offered
on load with this PC's left untouched, bad sections, a missing audio device,
Apply, output on; on a pretend PC whose controller records any send),
`frontend/src/__tests__/venueFile.test.ts` (the two API calls through a
stubbed axios adapter, the summary text) and
`frontend/src/__tests__/ImportExportDialogVenueFile.test.tsx` (the dialog, its
settings opt-in, and the rig list).
