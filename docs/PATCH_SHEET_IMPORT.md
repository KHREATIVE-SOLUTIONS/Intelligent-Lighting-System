# Patch sheet import

`POST /api/import/patch-sheet` reads a venue's patch list (fixture, type, mode,
universe, address, hang position) and previews it with a first-guess 3D layout
on a stage template. Nothing is written until the same file is sent again with
`apply=true`, which creates a new, inactive rig. In the app: Rigs > Import /
Export > Import Format **Patch Sheet**.

It reads CSV, XLSX, a plain-text table, PDF text (when `pypdf` or `pdfminer.six`
is installed) and a **photo of a printed sheet** (when the local OCR engine is
installed). Generated positions are tagged `position_unconfirmed`. To check
them, see [FLASH_AND_TAP.md](FLASH_AND_TAP.md) and [STAGE_PLOT.md](STAGE_PLOT.md).

Code: `backend/app/services/patch_sheet/` (reader, text table, OCR, layout),
`backend/app/api/endpoints/patch_sheet.py`,
`frontend/src/components/rig/PatchSheetImport.tsx`.

## Photo import

A phone photo of the printed patch sheet is read on this machine by
[RapidOCR](https://github.com/RapidAI/RapidOCR) (`rapidocr-onnxruntime`). It is
free, needs no account, and makes no network calls. Its models ship inside the
pip wheel, and it runs on onnxruntime with no system install. It is optional:

```
cd backend
pip install -r requirements-ocr.txt
```

This adds six packages (rapidocr-onnxruntime, onnxruntime, shapely, pyclipper,
protobuf, flatbuffers) and upgrades none: numpy, OpenCV, Pillow and PyYAML from
`requirements.txt` already satisfy it. Then restart the server. Without the engine, a photo is refused with a 400
that gives this install line, and every other format still imports.
`GET /api/import/patch-sheet/templates` reports `reads.image` true once the
engine is installed.

How a photo is read:

1. The photo is turned upright by its EXIF tag, made grey and enlarged if small.
   If its text lines slope by 0.7 to 15 degrees, it is turned straight and read again.
2. Text boxes are grouped into lines by height. The header row (Name, Type,
   Universe, Address, ...) gives each column its span. Each piece of text goes
   in the column it starts under, so an empty cell stays empty, and a long value
   that runs past the next heading stays in its own column. A box with a gap
   wider than 1.5 times the text height between two of its characters is two
   cells, and is cut at that gap. Spaces the engine dropped between words
   ("USTruss") are put back from the gaps between letters, never inside a
   number, because the layout reads hang positions word by word. A header run
   together ("DMXAddress") is read as the header it matches.
3. The rows go through the same parser as a CSV, so type, mode, universe,
   address and position come out the same way.
4. **Every fixture is unconfirmed.** The preview reports
   `patch_confirmed: false` for each one, and an applied rig's fixtures carry the
   tag `patch_unconfirmed`. Cells read below 85% confidence, and number
   columns (address, universe, footprint) that hold anything other than a number, are
   listed in `warnings` and in `ocr.doubtful`. Nothing is auto-corrected.

The import dialog shows the table it read, with doubtful cells highlighted, and
every cell can be edited. **Import corrected table** sends the edited grid
back as CSV with `from_photo=true`, so the fixtures stay unconfirmed. Correcting a
cell on screen does not mean it was checked against the sheet.

### Checking an unconfirmed patch

Until someone checks it, each fixture from a photo shows an **Unconfirmed**
chip in the rig editor's patch table. The count under the address bar says
how many are left. **Readiness** warns on the **Patch read from a photo**
check, naming up to 20 of them. That check warns but never fails. Any of
these takes the tag off:

- **Confirm** beside the chip in the patch table confirms that one fixture.
  **Confirm all** on the readiness row asks first, then confirms every
  fixture on the rig, including any beyond the 50 the check lists. **Open
  patch editor** on that row picks the fixtures out in the patch table and
  shows their universe.
- **Editing the universe, address or mode** of a fixture in the patch editor
  confirms that fixture, because a person set it. Saving the same values,
  renaming it or dragging it does not.
- **Flash-and-tap** ([FLASH_AND_TAP.md](FLASH_AND_TAP.md)): a light that was
  flashed at its patched address and then tapped, confirmed "where the plan
  shows it", or passed in a row check is confirmed. A light flashed at its
  address that a person can find is patched right. **Skip** (it never lit)
  and **Keep** (it said nothing) leave the tag on.

Re-address and Set modes do **not** confirm. They do arithmetic; nobody has
looked at the sheet. Confirm has no Undo; to take it back, add the tag again
by hand.

API: `POST /api/rigs/{rig_id}/readiness/fix/confirm-patch` with
`{"fixture_ids": [...]}` or `{"all": true}`. An empty request is refused
(400) rather than read as "all". Ids not on the rig are listed under
`not_found`. Only the tags are written, and the last readiness fix's Undo is
kept.

On a phone, **Take photo** opens the camera. **Choose file** also takes
images from the gallery. HEIC is not read: save the photo as JPEG (iPhone:
Settings > Camera > Formats > Most Compatible), or take a screenshot of it.

Tips for a photo that reads well:

- **Flat:** lay the sheet on a table or tape it to a wall. Curled paper bends the rows.
- **Lit:** use even light with no shadow of the phone across the page, and no flash glare.
- **Straight on:** hold the phone parallel to the page, with the table filling
  the frame and the header row in it. Shoot one page per photo.
- Use printed sheets. Handwriting reads poorly.
- Then check every address against the paper before the rig drives real fixtures.
  The engine can misread a letter with high confidence. In testing, a slanted
  small render read "16ch" as "16cn". Being under the threshold is a hint, not a
  guarantee. A 3000×4000 phone-sized image takes about 7 s to read.

Tests: `backend/tests/unit/test_patch_sheet_ocr.py`. The rebuild runs on
made-up boxes and always runs. The engine reads a table drawn with Pillow,
straight and at a 3 degree slant, and is skipped when it is not installed.
`frontend/src/__tests__/PatchSheetImport.test.tsx` covers the preview step.
