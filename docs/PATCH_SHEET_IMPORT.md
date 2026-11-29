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

Then restart the server. Without the engine, a photo is refused with a 400
that gives this install line, and every other format still imports.
`GET /api/import/patch-sheet/templates` reports `reads.image` true once the
engine is installed.

How a photo is read:

1. The photo is turned upright by its EXIF tag, made grey and enlarged if small.
   If its text lines slope by 0.7 to 15 degrees, it is turned straight and read again.
2. Text boxes are grouped into lines by height. The header row (Name, Type,
   Universe, Address, ...) gives each column its span. Each piece of text goes
   in the column it sits under, so an empty cell stays empty. A box that runs
   across two columns is cut between its characters. A header the engine ran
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

Tests: `backend/tests/unit/test_patch_sheet_ocr.py`. The rebuild runs on
made-up boxes and always runs. The engine reads a table drawn with Pillow,
straight and at a 3 degree slant, and is skipped when it is not installed.
`frontend/src/__tests__/PatchSheetImport.test.tsx` covers the preview step.
