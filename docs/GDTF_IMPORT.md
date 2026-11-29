# Importing fixtures from GDTF files

[GDTF](https://gdtf.eu) (General Device Type Format) is the fixture file format that
many manufacturers publish themselves. If a venue's fixture is not in your library,
you can add its GDTF file to the library. The import runs entirely offline from the
files you supply. Nothing is sent to or fetched from the internet.

> If the fixture has no GDTF file but is on the Open Fixture Library, use
> [OFL import](OFL_IMPORT.md) instead. Both imports follow the same rules for
> duplicates, replacing and errors.

## 1. Get the GDTF file

A GDTF file ends in `.gdtf`. It is a zip archive holding a `description.xml` and,
usually, 3D models and thumbnails.

- **GDTF Share.** [gdtf-share.com](https://gdtf-share.com) hosts the files. You need a
  free account to download them.
- **The manufacturer.** Many manufacturers put the GDTF file on the product's
  download page.

Download the files before load-in, then bring them to the venue on a laptop or USB
stick.

## 2. Import it

1. Open **Fixture Library**.
2. Click **Import GDTF fixture** (beside **Import OFL fixture**) and pick one or more
   `.gdtf` files. You can pick up to 20 at once.
3. Leave **Replace existing profiles...** off unless you are updating a profile you imported
   earlier.
4. Click **Import**. The result list shows each profile that was imported or
   replaced, with its modes and every warning, and each file that was skipped, with
   the reason. The library list refreshes when at least one profile was written.

This adds profiles to the library. A rig changes only if you then apply the re-match the
dialog offers (see [Re-match](#re-match)). To patch a single GDTF
fixture straight into a rig, use the rig editor's Import/Export dialog, which is
unchanged.

A link to `/fixtures?import=gdtf` opens the Fixture Library with this dialog already
open. `/fixtures?import=ofl` does the same for the OFL dialog.

The venue readiness panel uses these links. When a patched fixture has no profile,
its **Fixture profiles** check names the fixture type the venue patch used (for
example "Robe MegaPointe (2 fixtures)") and offers **Import GDTF file** and
**Import OFL file**, which open the Fixture Library in a new tab. Importing only adds
the profile to the library: choose it for those fixtures in the patch editor, then
press **Check again**. See docs/READINESS.md.

## What gets converted

The import uses the same GDTF parser as the rig import and the venue import, so a
fixture gets the same profile whichever way it is imported.

- **Manufacturer and name** come from the file. If the file does not name one of
  them, that field is imported as `Unknown` with a warning. Fix the profile in the editor.
- **Modes.** Every DMX mode that has channels is imported, with its channels in DMX
  order.
- **Channel types** come from the GDTF attributes (`Dimmer`, `ColorAdd_R`, `Pan`,
  `Gobo1`, `ColorWheel` and so on).
- **16-bit channels** become a coarse channel followed by its fine channel.
- **Value ranges.** Each channel function's DMX range becomes a named value range on
  its channel.
- **Pan/tilt travel** is read from the physical range of the Pan and Tilt functions.
- **GDTF id.** The fixture type id in the file is stored on the profile, and is used
  to recognise the same fixture when you import it again.

### Warnings

A channel whose GDTF attribute this build cannot map is still imported, as a generic
channel the show never drives. You get one warning per attribute, naming the modes
that have it. Before using a fixture live, read its warnings and decide whether to
correct the profile in the editor.

## Duplicates and replacing

A file is **skipped**, and the result list says so, when a library profile has the
same GDTF id, or the same manufacturer and fixture name. A fixture repeated within
the same upload is also imported only once.

With **Replace existing profiles...** on, the existing profile is rewritten in place. It keeps
its id, so rigs that use it keep their patch. Patched fixtures move to the new mode
with the same name. If the new file no longer has a mode that some rig fixture is
patched in, that file is skipped and the reason is shown. If the file's GDTF id
already belongs to a different profile, the replaced profile is written without the
id, and a warning says which profile owns it.

The readiness check's DMX modes row links here with **Replace existing profiles...** already
ticked (`/fixtures?import=gdtf&replace=1`) for a fixture whose profile may lack its mode.
Import the fuller file of the same make and model, then Set modes (docs/READINESS.md).

## Re-match

It works as in the OFL import (docs/OFL_IMPORT.md, "Re-match"). After the import, rig
fixtures that a venue import left on a stand-in profile with a matching type name are
listed, ignoring case, punctuation and spaces. Each type gets one mode choice, filled in
only when exactly one mode has the fixtures' patched channel count. Nothing moves until
**Apply re-match**.

Apply changes only the profile and mode, and removes the `unmatched_type` tag. Address,
universe, position, group and other tags are kept. A batch whose new footprints would
overlap another fixture or run past channel 512 is refused, and nothing is moved.
Stand-in profiles stay in the library. The routes, `GET /api/fixtures/rematch/preview`
and `POST /api/fixtures/rematch/apply`, are described in the OFL doc's API section.

## Errors

If any file in an upload cannot be used, the whole upload is rejected and nothing is
imported. The message names the file and the problem:

- a file that is not `.gdtf`
- a file that is not a zip archive, or whose archive cannot be read
- an archive with no `description.xml`
- a description with no DMX mode that has channels
- a file larger than 50 MB, or a `description.xml` larger than 16 MB

Remove or fix that file and upload again. An upload of more than 20 files is also
rejected as a whole. Split it into smaller uploads.

## API

`POST /api/fixtures/import/gdtf/files` (multipart form)

| field     | meaning                                          |
|-----------|--------------------------------------------------|
| `files`   | one or more `.gdtf` files (at most 20)           |
| `replace` | optional, `true` to rewrite matching profiles    |

The response matches the OFL import's. `created` holds each profile written, with
`file`, `fixture_id`, `manufacturer`, `model`, `fixture_type`, `modes`, `gdtf_id`,
`replaced` and `warnings`. `skipped` holds each file not written, with a `reason`.
`total_created` and `total_skipped` count the two lists. If any file is unusable, the
response is a 400 whose `detail` names that file.

The single-file `POST /api/fixtures/import/gdtf` route, used by the rig dialog, is
unchanged.
