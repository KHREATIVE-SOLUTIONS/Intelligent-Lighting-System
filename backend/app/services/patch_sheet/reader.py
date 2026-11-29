"""
Reading a patch sheet
=====================

A patch sheet is a list of fixtures and addresses with, usually, nothing about
where anything hangs. It arrives as a CSV, a spreadsheet, a PDF printed from a
console, or a photo of that printout. Whatever it was, it comes out of here as
the same ParsedVenue the venue importer produces, read by the same header
matching and address rules (venue_import.csv_patch).

The contents decide what the file is; the name is only a hint.

    csv    comma, semicolon, tab or bar separated text
    xlsx   a spreadsheet, read with the standard library
    text   a table in plain text, columns kept apart by spaces
    pdf    the same, once a local PDF reader has pulled the text out
    image  the same, once a local OCR engine has read the photo

An MVR, a GDTF or a console XML export is not a patch sheet. Those carry
positions of their own and go to POST /api/import/venue.
"""

import io
import zipfile
from typing import List, Optional, Sequence, Tuple

from app.services.venue_import.csv_patch import (
    _normalise,
    decode,
    find_header_row,
    header_columns,
    parse_csv_patch,
    parse_patch_rows,
    separator_of,
)
from app.services.venue_import.model import ParsedVenue, VenueImportError

from .extract import NO_PDF_READER, image_text, no_pdf_ocr, ocr_available, pdf_page_texts, plugged_ocr_engine
from .ocr import ENGINE_NAME, LOW_CONFIDENCE, Cell, OcrTable, doubtful_cells, rapidocr_available, read_photo_table
from .pdf_pages import PagePlan, pdfium_pages, plan_pages, render_pages, renderer_available
from .text_table import read_text_table, skipped_warning
from .xlsx import Sheet, read_xlsx

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".heic")
OLD_SPREADSHEET_EXTENSIONS = (".xls", ".ods", ".numbers")
MAX_CELLS_LISTED = 8

NOT_A_PATCH_SHEET = (
    "This is a venue file with positions of its own (MVR, GDTF or a console XML export), "
    "not a patch sheet. Import it with the venue importer (POST /api/import/venue)."
)


def _extension(filename: str) -> str:
    name = (filename or "").lower().strip()
    return "." + name.rsplit(".", 1)[-1] if "." in name else ""


def _is_image(content: bytes) -> bool:
    return (
        content[:8] == b"\x89PNG\r\n\x1a\n"
        or content[:3] == b"\xff\xd8\xff"
        or content[:6] in (b"GIF87a", b"GIF89a")
        or content[:2] == b"BM"
        or content[:4] in (b"II*\x00", b"MM\x00*")
        or (content[:4] == b"RIFF" and content[8:12] == b"WEBP")
    )


def detect_kind(filename: str, content: bytes) -> str:
    """One of "csv", "xlsx", "pdf", "image", "text".

    "text" means plain text whose layout is still to be worked out: separated
    values, a ruled table or aligned columns. Raises
    VenueImportError for an empty file and for a file that is not a patch sheet.
    """
    if not content or not content.strip():
        raise VenueImportError("The file is empty.")
    extension = _extension(filename)

    if content[:5] == b"%PDF-":
        return "pdf"
    if content[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                names = [name.lower() for name in zf.namelist()]
        except zipfile.BadZipFile:
            raise VenueImportError("The file looks like a ZIP archive but cannot be opened.")
        if any(name.startswith("xl/") for name in names):
            return "xlsx"
        leaves = [name.rsplit("/", 1)[-1] for name in names]
        if "generalscenedescription.xml" in leaves or "description.xml" in leaves:
            raise VenueImportError(NOT_A_PATCH_SHEET)
        raise VenueImportError("The archive is not a spreadsheet (.xlsx).")
    if content[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" or extension in OLD_SPREADSHEET_EXTENSIONS:
        raise VenueImportError(
            f"{extension or 'This spreadsheet format'} is not read. Save the sheet as .xlsx or CSV."
        )
    if extension == ".xlsx":
        raise VenueImportError("The file is named .xlsx but is not a spreadsheet.")
    if _is_image(content) or extension in IMAGE_EXTENSIONS:
        return "image"
    if extension == ".pdf":
        raise VenueImportError("The file is named .pdf but is not a PDF.")
    if decode(content[:4096]).lstrip().startswith("<"):
        raise VenueImportError(NOT_A_PATCH_SHEET)
    return "csv" if extension in (".csv", ".tsv") else "text"


def _decimal_address_warning(sheet: Sheet) -> Optional[str]:
    """What to say about address cells a spreadsheet stored as decimal numbers.

    2.100 typed into a number cell is kept as 2.1, and 2.1 is universe 2
    channel 1. Which was meant cannot be told from the file.
    """
    score, header_index = find_header_row(sheet.rows)
    if score < 2:
        return None
    column = header_columns(sheet.rows[header_index]).get("address")
    if column is None:
        return None
    suspect: List[str] = []
    for index, row in enumerate(sheet.rows[header_index + 1:], start=header_index + 1):
        if (index, column) not in sheet.numeric or column >= len(row):
            continue
        whole, _, fraction = row[column].partition(".")
        if fraction and len(fraction) < 3:
            suspect.append(row[column])
    if not suspect:
        return None
    shown = ", ".join(suspect[:MAX_CELLS_LISTED]) + ("..." if len(suspect) > MAX_CELLS_LISTED else "")
    return (
        f"{len(suspect)} address(es) are stored in the spreadsheet as decimal numbers ({shown}). "
        "A number cell drops trailing zeros, so 2.100 and 2.1 are the same cell; each was read "
        "as universe.channel exactly as stored. Check these, or format the column as text."
    )


def _from_text(text: str, filename: str, kind: str, universe_base: str, up_axis: str) -> ParsedVenue:
    table = read_text_table(text)
    parsed = parse_patch_rows(table.rows, filename, format=kind, universe_base=universe_base, up_axis=up_axis)
    warning = skipped_warning(table)
    if warning:
        parsed.warnings.append(warning)
    return parsed


OCR_WARNING = (
    "This patch was read off a photo by OCR. Check every address against the sheet "
    "before the rig is used: a misread digit patches a fixture on the wrong channels."
)
OCR_NOTE = "read off a photo by OCR: check its type and address against the sheet"


def mark_read_by_ocr(parsed: ParsedVenue) -> None:
    """Every fixture unconfirmed, and the warning said once. Also used when the
    preview's corrected table comes back as CSV: correcting it is not checking it."""
    for fixture in parsed.fixtures:
        fixture.patch_confirmed = False
        if OCR_NOTE not in fixture.notes:
            fixture.notes.append(OCR_NOTE)
    if OCR_WARNING not in parsed.warnings:
        parsed.warnings.append(OCR_WARNING)


PageOrigin = Tuple[int, int]  # (page from 0, row under that page's header from 1)


def _from_photo_table(
    table: OcrTable,
    filename: str,
    universe_base: str,
    up_axis: str,
    origin: Optional[Sequence[Optional[PageOrigin]]] = None,
) -> ParsedVenue:
    """A rebuilt table as a patch. With `origin` (one entry per row) the table
    was joined from the pages of a PDF, and warnings name the page."""
    from_pdf = origin is not None
    if table.header_index is None:
        raise VenueImportError(
            "Text was read off the photo but no line of column names (such as Name, Type, "
            "Universe, Address) was found in it. Take the photo again with the header row "
            "in frame, flat, well lit and straight on."
        )
    parsed = parse_patch_rows(
        table.texts(), filename, format="pdf" if from_pdf else "image", universe_base=universe_base, up_axis=up_axis,
    )
    doubtful = doubtful_cells(table)
    for cell in doubtful[:MAX_CELLS_LISTED]:
        where = origin[cell["row"]] if from_pdf else None
        label = (
            f"Page {where[0] + 1} row {where[1]}" if where else f"Photo row {cell['row'] - table.header_index}"
        )
        parsed.warnings.append(
            f"{label}, {cell['header']}: '{cell['text']}' {cell['reason']}. Check it against the sheet."
        )
    if len(doubtful) > MAX_CELLS_LISTED:
        parsed.warnings.append(
            f"{len(doubtful) - MAX_CELLS_LISTED} more cells off the {'scan' if from_pdf else 'photo'} need checking."
        )
    parsed.assumptions.append(
        "The table was rebuilt from the scanned pages of the PDF by lining each piece of text up under its column heading."
        if from_pdf else
        "The table was rebuilt from the photo by lining each piece of text up under its column heading."
    )
    parsed.ocr = {
        "engine": ENGINE_NAME,
        "source": "pdf" if from_pdf else "photo",
        "threshold": LOW_CONFIDENCE,
        "header_index": table.header_index,
        "rows": [[cell.as_dict() for cell in row] for row in table.rows[table.header_index:]],
        # Row numbers here count from the header row, which is row 0 of "rows".
        "doubtful": [dict(cell, row=cell["row"] - table.header_index) for cell in doubtful],
    }
    return parsed


# --- PDF: text pages, scanned pages, or both --------------------------------


def _text_page_table(text: str) -> OcrTable:
    """A page's text layer as a table of cells, so it joins the scanned pages.
    A text cell was not guessed at, so it has no score."""
    rows = read_text_table(text).rows
    score, header_index = find_header_row(rows)
    return OcrTable(rows=[[Cell(t) for t in row] for row in rows], header_index=header_index if score >= 2 else None)


def join_pages(pages: Sequence[Tuple[int, OcrTable]]) -> Tuple[OcrTable, List[Optional[PageOrigin]], List[str]]:
    """The pages of a sheet as one table under the first header found.

    Each page found its own header, so a later page with its columns in another
    order, or spaced differently on the scan, still lines up: its columns are
    matched to the first page's by heading. Its header row is not repeated.
    A page where no header was found is left out and named in a warning; its
    lines cannot be put under columns.
    """
    rows: List[List[Cell]] = []
    origin: List[Optional[PageOrigin]] = []
    warnings: List[str] = []
    header: Optional[List[Cell]] = None
    header_index: Optional[int] = None
    keys: List[str] = []
    fields = {}
    for page, table in pages:
        if table.header_index is None:
            if any(cell.text for row in table.rows for cell in row):
                warnings.append(
                    f"Page {page + 1}: no line of column names (such as Name, Type, Universe, Address) "
                    "was found, so its rows were not read. Check that page against the sheet by hand."
                )
            continue
        page_header = table.rows[table.header_index]
        if header is None:
            header, header_index = page_header, table.header_index
            keys = [_normalise(c.text) for c in header]
            fields = header_columns([c.text for c in header])
            for index, row in enumerate(table.rows):
                rows.append(row)
                origin.append((page, index - table.header_index) if index > table.header_index else None)
            continue

        page_fields = {column: name for name, column in header_columns([c.text for c in page_header]).items()}
        mapping = {}
        for column, cell in enumerate(page_header):
            key = _normalise(cell.text)
            if key in keys:
                mapping[column] = keys.index(key)
            elif page_fields.get(column) in fields:
                mapping[column] = fields[page_fields[column]]
        lost = [c.text for i, c in enumerate(page_header) if i not in mapping and c.text]
        if lost:
            warnings.append(
                f"Page {page + 1}: column(s) {', '.join(lost)} are not on the first page's header and were left out."
            )
        for index, row in enumerate(table.rows[table.header_index + 1:], start=1):
            out = [Cell() for _ in header]
            for column, cell in enumerate(row):
                if column not in mapping or not cell.text:
                    continue
                target = out[mapping[column]]
                target.text = f"{target.text} {cell.text}".strip()
                if cell.confidence is not None:
                    target.confidence = (
                        cell.confidence if target.confidence is None else min(target.confidence, cell.confidence)
                    )
            rows.append(out)
            origin.append((page, index))
    if header is None:
        raise VenueImportError(
            "Text was read off the PDF's scanned pages but no line of column names (such as Name, "
            "Type, Universe, Address) was found on any of them. Scan the sheet again flat and "
            "straight, or export the patch as CSV or XLSX."
        )
    return OcrTable(rows=rows, header_index=header_index), origin, warnings


def _pdf_pages(content: bytes) -> Tuple[List[str], bool, Optional[List[bool]]]:
    """Each page's text, whether that text kept its columns (pypdf or pdfminer),
    and, when the renderer is installed, whether each page draws anything."""
    texts = pdf_page_texts(content)
    if renderer_available():
        try:
            probe_texts, drawn = pdfium_pages(content)
        except VenueImportError:
            if texts is None:
                # Not even the renderer opens it, and nothing else here reads PDFs.
                raise VenueImportError(NO_PDF_READER)
            return texts, True, None
        return (probe_texts, False, drawn) if texts is None else (texts, True, drawn)
    if texts is None:
        raise VenueImportError(NO_PDF_READER)
    return texts, True, None


def _scanned_pages_warning(plan: PagePlan, why: str) -> str:
    shown = ", ".join(str(p + 1) for p in plan.ocr_pages + plan.skipped_pages)
    return (
        f"Page(s) {shown} of the PDF have no text: they look like scans and were not read, because {why}. "
        "Install the free local OCR with: pip install -r requirements-ocr.txt (in backend/), "
        "or check those pages against the sheet by hand."
    )


def _read_pdf(filename: str, content: bytes, universe_base: str, up_axis: str) -> ParsedVenue:
    texts, kept_columns, drawn = _pdf_pages(content)
    if not texts:
        raise VenueImportError("The PDF has no pages.")
    plan = plan_pages(texts, drawn)
    scans = bool(plan.ocr_pages or plan.skipped_pages)

    if plan.text_pages and not kept_columns:
        # Text the renderer can see but nothing here can lay out in columns.
        raise VenueImportError(NO_PDF_READER)

    missing = None
    if scans and not renderer_available():
        missing = "the PDF renderer (pypdfium2)"
    elif scans and not ocr_available():
        missing = "the OCR engine (RapidOCR)"

    def as_text(extra: Sequence[str] = ()) -> ParsedVenue:
        # A PDF with a text layer reads as it always has.
        parsed = _from_text("\n".join(texts), filename, "pdf", universe_base, up_axis)
        parsed.assumptions.append(
            "The table was rebuilt from the PDF's text by lining each value up under its column heading."
        )
        parsed.warnings.extend(extra)
        return parsed

    if not scans:
        return as_text()
    if missing:
        if plan.text_pages:
            return as_text([_scanned_pages_warning(plan, f"{missing} is not installed")])
        raise VenueImportError(no_pdf_ocr(missing))

    images = dict(zip(plan.ocr_pages, render_pages(content, plan.ocr_pages)))
    if plugged_ocr_engine() is None and rapidocr_available():
        tables: List[Tuple[int, OcrTable]] = []
        page_warnings: List[str] = []
        for page in sorted(plan.text_pages + plan.ocr_pages):
            if page not in images:
                tables.append((page, _text_page_table(texts[page])))
                continue
            try:
                tables.append((page, read_photo_table(images[page])))
            except VenueImportError as e:
                if len(plan.ocr_pages) == 1 and not plan.text_pages:
                    raise
                page_warnings.append(f"Page {page + 1} of the PDF could not be read by OCR: {e}")
        read_scans = [p for p, t in tables if p in images and t.header_index is not None]
        if plan.text_pages and not read_scans:
            # Nothing on the pages without text was a table (a logo, a
            # signature): the text pages are the whole sheet, read as before.
            return as_text(page_warnings + plan.warnings())
        joined, origin, join_warnings = join_pages(tables)
        parsed = _from_photo_table(joined, filename, universe_base, up_axis, origin=origin)
        parsed.warnings.extend(page_warnings + join_warnings)
        parsed.ocr["pages"] = [p + 1 for p in plan.ocr_pages]
    else:
        # A plain text engine: each scanned page's text takes its place in the PDF.
        page_texts = list(texts)
        for page, image in images.items():
            page_texts[page] = image_text(image)
        parsed = _from_text("\n".join(page_texts), filename, "pdf", universe_base, up_axis)
    parsed.warnings.extend(plan.warnings())
    mark_read_by_ocr(parsed)
    return parsed


def read_patch_sheet(
    filename: str,
    content: bytes,
    universe_base: str = "auto",
    up_axis: str = "y",
) -> ParsedVenue:
    """Read an uploaded patch sheet in whichever form it is.

    Raises VenueImportError when it is none of them or holds no patch table.
    """
    kind = detect_kind(filename, content)

    if kind == "xlsx":
        sheet = read_xlsx(content)
        parsed = parse_patch_rows(sheet.rows, filename, format="xlsx", universe_base=universe_base, up_axis=up_axis)
        parsed.assumptions.append(f"The patch was read from the worksheet '{sheet.name}'.")
        warning = _decimal_address_warning(sheet)
        if warning:
            parsed.warnings.append(warning)
        return parsed

    if kind == "pdf":
        return _read_pdf(filename, content, universe_base, up_axis)

    if kind == "image":
        if plugged_ocr_engine() is None and rapidocr_available():
            parsed = _from_photo_table(read_photo_table(content), filename, universe_base, up_axis)
        else:
            parsed = _from_text(image_text(content), filename, "image", universe_base, up_axis)
        mark_read_by_ocr(parsed)
        return parsed

    if kind == "csv":
        return parse_csv_patch(content, filename, universe_base=universe_base, up_axis=up_axis)

    # Plain text of unknown layout. Commas or semicolons make it separated
    # values. Bars, tabs and aligned columns go to the table reader, which
    # knows a Markdown table's rule line and outer bars are not cells.
    text = decode(content)
    if separator_of(text) in (",", ";"):
        return parse_csv_patch(content, filename, universe_base=universe_base, up_axis=up_axis)
    return _from_text(text, filename, "text", universe_base, up_axis)
