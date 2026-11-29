# Importing fixtures from Open Fixture Library files

Sometimes a venue patch names a fixture that is not in your library and has no
GDTF file. If the fixture is on the [Open Fixture Library](https://open-fixture-library.org)
(OFL), you can import its definition file. The import runs entirely offline from
the file you supply. Nothing is sent to or fetched from the internet.

> Fixtures already in the bundled offline catalog do not need a file. Search for
> them from the rig editor's library picker instead. Use file
> import for fixtures that were added to OFL after the bundled snapshot was made, or
> for a definition you have written or edited yourself.
>
> If you have the fixture's `.gdtf` file, use **Import GDTF fixture** next to it.
> See [GDTF_IMPORT.md](GDTF_IMPORT.md).

## 1. Get the OFL file

Each OFL fixture is a single JSON file. You can get one in either of two ways:

- **From the OFL website.** Open the fixture's page, for example
  `https://open-fixture-library.org/<manufacturer>/<fixture>`, and use its download
  menu to save the fixture in the Open Fixture Library JSON format. You can also add
  `.json` to the end of the page URL, as in
  `https://open-fixture-library.org/<manufacturer>/<fixture>.json`, and save the
  page that opens.
- **From the GitHub repository.** In
  [OpenLightingProject/open-fixture-library](https://github.com/OpenLightingProject/open-fixture-library),
  definitions live at `fixtures/<manufacturer>/<fixture>.json`. Open the file, click
  **Raw**, and save it. To fetch many at once, clone or download the repository.

Keep the file name as OFL gives it, for example `intimidator-spot-260.json`. The
next section explains why.

You can do this step at home or the office before load-in, then bring the files to
the venue on a laptop or USB stick.

## 2. Import it

1. Open **Fixture Library**.
2. Click **Import OFL fixture** and pick one or more `.json` files.
3. If a file does not name its manufacturer, type one into **Manufacturer**. Most OFL
   files do not, because OFL takes the manufacturer from the folder the file sits in.
4. Leave **Replace existing** off unless you are updating a profile you imported
   earlier.
5. Click **Import**. The result list shows each profile that was created, with its
   modes, and every warning.

`/fixtures?import=ofl` opens the Fixture Library with this dialog already open
(`?import=gdtf` opens the GDTF one). The venue readiness panel links there: when a
patched fixture has no profile, its **Fixture profiles** check names the fixture type
the venue patch used and offers **Import OFL file** and **Import GDTF file**, each in
a new tab. Importing adds the profile to the library. To move those fixtures onto it,
apply the re-match the dialog offers (see [Re-match](#re-match)) or choose the profile in
the patch editor, then press **Check again**. See docs/READINESS.md.

### How the manufacturer is chosen

The importer uses the first of these that is available:

1. A manufacturer named inside the file.
2. The **Manufacturer** you typed.
3. The bundled offline catalog. The file name (`<fixture>.json`) is looked up there,
   If exactly one manufacturer has a fixture under that file name, and that fixture has
   the same name as the one in your file, that manufacturer is used. A file that only
   happens to share a generic file name with another maker's fixture is not matched.

If none of these gives a manufacturer, the profile is imported under `Unknown` with
a warning. Import it again with the manufacturer filled in and **Replace existing**
turned on.

## What gets converted

The import uses the same converter as the offline catalog. A fixture imported from a
file therefore gets the same profile as the same fixture patched from the catalog.

- **Modes.** Every mode is imported, with its channels in DMX order. A `null` slot
  in a mode becomes an unused `other` channel, so later channel numbers stay correct.
- **Channel types** come from the OFL capability types:
  - `Intensity` → dimmer
  - `ColorIntensity` → red, green, blue, white, amber, UV, lime, indigo, cyan,
    magenta or yellow
  - `Pan` and `Tilt` → pan and tilt
  - `ShutterStrobe` → shutter or strobe
  - `WheelSlot` → colour wheel, gobo, prism and so on, depending on the wheel
  - Zoom, focus, iris, frost, CTO/CTB, speed and effect map to their matching types
- **16-bit channels.** Fine channels listed in `fineChannelAliases`, such as
  `Pan fine`, become fine rows paired with their coarse channel. Pan and tilt fine
  get the `pan_fine` and `tilt_fine` types.
- **Value ranges.** Each capability's `dmxRange` becomes a named value range on its
  channel, for example `Closed 0-7`, `Open 8-15` and `Strobe 16-131` on a shutter.
  The show uses these ranges to keep a shutter open and a strobe channel still when
  it is not strobing.
- **Pan/tilt travel** is read from the `angleStart`/`angleEnd` values of the Pan and
  Tilt capabilities.

### Warnings

Nothing is dropped without telling you. A channel the importer cannot understand is
still imported, typed `other`, which means the show never drives it. You get a
warning for each of these cases:

- an unknown capability type
- an unknown colour
- a wheel of a kind the importer does not know
- a mode that names a channel the file does not define

Before using a fixture live, read its warnings and decide whether to correct the
profile in the editor. Channel types that OFL itself marks as `Generic`,
`NoFunction` or `Maintenance` are deliberately left undriven and are not reported.

## Duplicates and replacing

A file whose manufacturer and fixture name match a profile already in the library is
**skipped**, and the result list says so. A file repeated within the same upload is
also imported only once.

With **Replace existing** on, the existing profile is rewritten in place. It keeps
its id, so rigs that use it keep their patch. Patched fixtures move to the new mode
with the same name. If the new file no longer has a mode that some rig fixture is
patched in, that file is skipped and the reason is shown, so no patch is left
pointing at a mode that is gone.

The readiness check's DMX modes row links here with **Replace existing** already ticked
(`/fixtures?import=ofl&replace=1`) for a fixture whose profile may lack its mode. Import
the fuller file of the same make and model, then Set modes (docs/READINESS.md).

## Re-match

A venue import (MVR, GDTF, MA2, CSV) puts a fixture whose type it cannot match on a
stand-in profile named after the file's type. After an import writes a profile, the
dialog looks in every rig for fixtures on a stand-in whose type name matches it. A
match is either the fixture name alone or the manufacturer and name together; case,
punctuation and spaces are ignored, so `ROBE mega-pointe` matches Robe MegaPointe. When
it finds some, it lists them by type under **Rig fixtures on a stand-in for these
types**. No fixture moves until you press **Apply re-match**.

- Each type has one **Mode** choice. It is filled in only when exactly one mode has the
  channel count the fixtures are patched with, and every fixture of the type agrees. If
  no mode or several modes fit, the dialog says so and Apply stays off until you pick
  one. A mode with a different channel count changes how many addresses the fixture
  uses.
- Untick a type to leave its fixtures where they are.
- Apply changes only the profile and mode, and removes the `unmatched_type` tag. DMX
  address, universe, position, rotation, group and other tags stay as they are.
- If any new footprint would overlap another fixture in the same rig and universe, or
  run past channel 512, the whole batch is refused. The message names the clash and
  no fixture is moved. Re-address the fixture in the patch editor, or pick another mode.
- Stand-in profiles stay in the library. Delete them from there once nothing uses them.

When no rig fixture matches, or the lookup fails, the dialog offers nothing and the
import result stands as it is.

Two limits. The dialog sends one apply per imported profile, so when an upload created
several profiles and a later apply is refused, earlier ones stay applied (the summary
says which). And fixtures of one type all get the same mode, so if they were patched
with different footprints, change the odd ones in the patch editor.

## Errors

If any file in an upload cannot be used, the whole upload is rejected and nothing is
imported. The message names the file and the problem:

- a file that is not `.json`
- invalid JSON
- a file with no `modes`
- a mode without a `channels` list
- a file with no fixture `name`
- a file larger than 4 MB

Remove or fix that file and upload again.

## API

`POST /api/fixtures/import/ofl` (multipart form)

| field          | meaning                                              |
|----------------|------------------------------------------------------|
| `files`        | one or more OFL `.json` files (at most 100)          |
| `manufacturer` | optional; used for files that do not name one        |
| `replace`      | optional, `true` to rewrite matching profiles        |

The response has two lists. `created` holds each profile written, with `fixture_id`,
`manufacturer`, `model`, `fixture_type`, `modes`, `replaced` and `warnings`.
`skipped` holds each file not written, with a `reason`. If any file is unusable, the
response is a 400 whose `detail` names that file.

Re-match uses two routes, shared with the GDTF import:

- `GET /api/fixtures/rematch/preview?profile_id=N` reads only. It returns `profile`,
  `modes` and `fixtures`; each fixture has `id`, `name`, `rig_id`, `rig_name`, `universe`,
  `dmx_address`, `footprint`, `type_name`, `current_profile`, `proposed_mode_id` (null
  when none or several fit), `candidate_modes` and `reason`. An unknown profile is a 404.
- `POST /api/fixtures/rematch/apply` takes
  `{"profile_id": N, "moves": [{"rig_fixture_id": 1, "mode_id": 2}]}`. It returns
  `moved`, `moved_count` and `message`. A 400 whose `detail` names the reason, with nothing
  written, means one of these: an empty or repeated move, a fixture that is not on a
  matching stand-in, a mode of another profile, an overlap, or a run past 512.

OFL definitions are licensed MIT by the Open Fixture Library contributors. See
`data/fixtures/ofl/LICENSE.OFL.md`.
