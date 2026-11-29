"""
Scanned PDF patch sheets
========================

A PDF page with no text layer is a picture of a page. It is drawn to an image
and read by the same local OCR as a photo; a page with text is read as text, as
before. What is checked: which pages go to OCR, that the pages join under one
header (so the preview's editable table is the whole patch), that every
fixture off a scan stays unconfirmed, that a text PDF is untouched, and that a
machine without the engine or the renderer says how to install them.

The page selection and the join run with OCR stood in for. The end-to-end test
builds a scanned PDF with Pillow and needs RapidOCR and pypdfium2
(backend/requirements-ocr.txt); without them it skips and says so.
"""

import io

import pytest
from PIL import Image, ImageDraw, ImageFont

from app.services.patch_sheet import extract, ocr, pdf_pages, reader
from app.services.patch_sheet.ocr import Word, rebuild_rows
from app.services.patch_sheet.pdf_pages import MAX_OCR_PAGES, plan_pages
from app.services.patch_sheet.reader import read_patch_sheet
from app.services.venue_import.model import VenueImportError

PDF = b"%PDF-1.7\n stood in for\n%%EOF\n"

ALIGNED = (
    "Name       Type            Universe   Address\n"
    "Spot 1     Acme Beam 300   1          1\n"
    "Spot 2     Acme Beam 300   1          17\n"
)


def word(text, x0, row, confidence=0.99):
    y0 = 100 + row * 40
    return Word(text, x0, y0, x0 + 10 * len(text), y0 + 20, confidence)


def scanned_page(rows, header=("Name", "Type", "Universe", "Address"), xs=(20, 200, 420, 560)):
    """The boxes OCR would give for a page: a header, then one line per row."""
    words = [word(h, x, 0) for h, x in zip(header, xs)]
    for r, row in enumerate(rows, start=1):
        for text, x in zip(row, xs):
            if isinstance(text, tuple):
                text, confidence = text
                words.append(word(text, x, r, confidence))
            elif text:
                words.append(word(text, x, r))
    return rebuild_rows(words)


@pytest.fixture
def pdf_ocr(monkeypatch):
    """Stand in for the PDF libraries and the engine. Set .texts and .pages
    (image bytes -> OcrTable); .ocr_calls lists the pages sent to OCR."""

    class Stub:
        texts = []
        drawn = None
        pages = {}
        ocr_calls = []

    stub = Stub()
    monkeypatch.setattr(reader, "pdf_page_texts", lambda content: list(stub.texts))
    monkeypatch.setattr(reader, "renderer_available", lambda: True)
    monkeypatch.setattr(
        reader, "pdfium_pages",
        lambda content: (list(stub.texts), stub.drawn or [True] * len(stub.texts)),
    )
    monkeypatch.setattr(
        reader, "render_pages", lambda content, pages: [f"page {p}".encode() for p in pages],
    )
    monkeypatch.setattr(reader, "rapidocr_available", lambda: True)
    monkeypatch.setattr(reader, "ocr_available", lambda: True)
    extract.set_ocr_engine(None)

    def read_photo_table(image):
        page = int(image.decode().split()[1])
        stub.ocr_calls.append(page)
        if page not in stub.pages:
            return rebuild_rows([])  # nothing on it
        return stub.pages[page]

    monkeypatch.setattr(reader, "read_photo_table", read_photo_table)
    return stub


# --- which pages are read how ----------------------------------------------


def test_pages_with_text_are_read_as_text_and_pages_without_go_to_ocr():
    texts = ["Name Type Address\nSpot 1 Beam 1", "", "  3  ", ""]
    plan = plan_pages(texts, drawn=[True, True, True, False])

    assert plan.text_pages == [0]
    # A stamped page number is not a text layer worth reading.
    assert plan.ocr_pages == [1, 2]
    # No text and nothing drawn: a blank page, not a scan.
    assert plan.blank_pages == [3]
    assert plan.warnings() == []
    # Without knowing what a page draws, every page with no text is a scan.
    assert plan_pages(texts).ocr_pages == [1, 2, 3]


def test_at_most_ten_scanned_pages_are_read_with_a_warning(pdf_ocr):
    pdf_ocr.texts = [""] * 12
    pdf_ocr.pages = {p: scanned_page([(f"Spot {p}", "Acme Beam 300", "1", str(1 + 16 * p))]) for p in range(12)}

    parsed = read_patch_sheet("scan.pdf", PDF)

    assert pdf_ocr.ocr_calls == list(range(MAX_OCR_PAGES))
    assert len(parsed.fixtures) == MAX_OCR_PAGES
    assert any("page(s) 11, 12 were not read" in w for w in parsed.warnings)


def test_scanned_pages_join_under_one_header(pdf_ocr):
    pdf_ocr.texts = ["", ""]
    pdf_ocr.pages = {
        0: scanned_page([("Spot 1", "Acme Beam 300", "1", "1"), ("Spot 2", "Acme Beam 300", "1", "17")]),
        # Page 2 prints its columns in another order, and one address read low.
        1: scanned_page(
            [("Wash 1", "1", "2", "Acme Wash 7"), ("Wash 2", ("15", 0.55), "2", "Acme Wash 7")],
            header=("Name", "Address", "Universe", "Type"),
        ),
    }

    parsed = read_patch_sheet("scan.pdf", PDF)

    assert parsed.format == "pdf"
    got = {f.name: (f.type_name, f.universe, f.dmx_address) for f in parsed.fixtures}
    assert got == {
        "Spot 1": ("Acme Beam 300", 0, 1), "Spot 2": ("Acme Beam 300", 0, 17),
        "Wash 1": ("Acme Wash 7", 1, 1), "Wash 2": ("Acme Wash 7", 1, 15),
    }
    assert all(f.patch_confirmed is False for f in parsed.fixtures)
    assert any("Check every address" in w for w in parsed.warnings)

    # The preview's table is the whole patch: one header, every page's rows.
    grid = [[c["text"] for c in row] for row in parsed.ocr["rows"]]
    assert grid[0] == ["Name", "Type", "Universe", "Address"]
    assert grid[1:] == [
        ["Spot 1", "Acme Beam 300", "1", "1"], ["Spot 2", "Acme Beam 300", "1", "17"],
        ["Wash 1", "Acme Wash 7", "2", "1"], ["Wash 2", "Acme Wash 7", "2", "15"],
    ]
    assert parsed.ocr["source"] == "pdf" and parsed.ocr["pages"] == [1, 2]
    # The doubtful cell on page 2 points at its row in the joined table.
    assert [(c["row"], c["column"], c["text"]) for c in parsed.ocr["doubtful"]] == [(4, 3, "15")]
    assert any(w.startswith("Page 2 row 2, Address: '15'") for w in parsed.warnings)


def test_a_text_page_and_a_scanned_page_make_one_table(pdf_ocr):
    pdf_ocr.texts = [ALIGNED, ""]
    pdf_ocr.pages = {1: scanned_page([("Wash 1", "Acme Wash 7", "2", "1")])}

    parsed = read_patch_sheet("mixed.pdf", PDF)

    assert pdf_ocr.ocr_calls == [1]
    assert {f.name for f in parsed.fixtures} == {"Spot 1", "Spot 2", "Wash 1"}
    grid = [[c["text"] for c in row] for row in parsed.ocr["rows"]]
    assert [row[0] for row in grid] == ["Name", "Spot 1", "Spot 2", "Wash 1"]
    # Text off the text layer was not guessed at: it carries no score.
    assert parsed.ocr["rows"][1][0]["confidence"] is None
    assert all(f.patch_confirmed is False for f in parsed.fixtures)


def test_a_scanned_page_with_no_header_is_named_not_dropped_quietly(pdf_ocr):
    pdf_ocr.texts = ["", ""]
    pdf_ocr.pages = {
        0: scanned_page([("Spot 1", "Acme Beam 300", "1", "1")]),
        1: rebuild_rows([word("Spot 9", 20, 0), word("Beam", 200, 0), word("1.300", 560, 0)]),
    }

    parsed = read_patch_sheet("scan.pdf", PDF)

    assert {f.name for f in parsed.fixtures} == {"Spot 1"}
    assert any(w.startswith("Page 2: no line of column names") for w in parsed.warnings)


# --- a PDF with a text layer is read as it always was -----------------------


def test_a_text_pdf_is_not_sent_to_ocr(pdf_ocr):
    pdf_ocr.texts = [ALIGNED]

    parsed = read_patch_sheet("patch.pdf", PDF)

    assert pdf_ocr.ocr_calls == []
    assert parsed.format == "pdf" and parsed.ocr is None
    assert {f.name: f.dmx_address for f in parsed.fixtures} == {"Spot 1": 1, "Spot 2": 17}
    assert all(f.patch_confirmed for f in parsed.fixtures)
    assert not any("OCR" in w for w in parsed.warnings)


def test_a_text_pdf_with_a_logo_page_is_still_read_as_text(pdf_ocr):
    # The logo page has no text, so it is looked at, but no table is on it.
    pdf_ocr.texts = ["", ALIGNED]

    parsed = read_patch_sheet("patch.pdf", PDF)

    assert pdf_ocr.ocr_calls == [0]
    assert parsed.ocr is None
    assert all(f.patch_confirmed for f in parsed.fixtures)


def test_a_text_pdf_without_the_renderer_is_read_as_before(monkeypatch):
    monkeypatch.setattr(reader, "pdf_page_texts", lambda content: [ALIGNED, ""])
    monkeypatch.setattr(reader, "renderer_available", lambda: False)

    parsed = read_patch_sheet("patch.pdf", PDF)

    assert {f.name for f in parsed.fixtures} == {"Spot 1", "Spot 2"}
    assert all(f.patch_confirmed for f in parsed.fixtures)
    # The page without text is named, with how to read it.
    assert any("Page(s) 2 of the PDF have no text" in w and "requirements-ocr.txt" in w for w in parsed.warnings)


# --- nothing to read a scan with --------------------------------------------


def test_a_scan_without_the_ocr_engine_says_how_to_install_it(pdf_ocr, monkeypatch):
    pdf_ocr.texts = ["", ""]
    monkeypatch.setattr(reader, "ocr_available", lambda: False)

    with pytest.raises(VenueImportError) as raised:
        read_patch_sheet("scan.pdf", PDF)

    message = str(raised.value)
    assert "This PDF is a scan" in message and "the OCR engine (RapidOCR)" in message
    assert "pip install -r requirements-ocr.txt" in message
    assert "CSV or XLSX" in message
    assert pdf_ocr.ocr_calls == []


def test_a_scan_without_the_renderer_says_how_to_install_it(monkeypatch):
    monkeypatch.setattr(reader, "pdf_page_texts", lambda content: ["", ""])
    monkeypatch.setattr(reader, "renderer_available", lambda: False)

    with pytest.raises(VenueImportError) as raised:
        read_patch_sheet("scan.pdf", PDF)

    message = str(raised.value)
    assert "the PDF renderer (pypdfium2)" in message
    assert "pip install -r requirements-ocr.txt" in message


def test_the_requirements_file_lists_the_renderer():
    from pathlib import Path

    lines = (Path(__file__).resolve().parents[2] / "requirements-ocr.txt").read_text().splitlines()
    packages = [line.split(">")[0].split("=")[0].strip() for line in lines if line and not line.startswith("#")]
    assert "pypdfium2" in packages and "rapidocr-onnxruntime" in packages


# --- the real engine and renderer -------------------------------------------

ROWS = [
    ("FID", "Label", "Type", "Mode", "Universe", "Address", "Position"),
    ("101", "Spot 1", "Acme Beam 300", "16ch", "1", "1", "US Truss"),
    ("102", "Spot 2", "Acme Beam 300", "16ch", "1", "17", "US Truss"),
    ("201", "Wash 1", "Acme Wash 7", "14ch", "2", "1", "MS Truss"),
    ("202", "Wash 2", "Acme Wash 7", "14ch", "2", "15", "DS Truss"),
]
DRAWN_X = [60, 190, 380, 720, 860, 1040, 1210]
DPI = 200


def scanned_pdf() -> bytes:
    """Two Letter pages at 200 dpi, each a picture of half the table under its own header."""
    font = ImageFont.load_default(size=30)
    pages = []
    for number, body in enumerate((ROWS[1:3], ROWS[3:]), start=1):
        image = Image.new("L", (int(8.5 * DPI), int(11 * DPI)), 255)
        draw = ImageDraw.Draw(image)
        draw.text((60, 80), f"Example Festival - Main Stage Patch (page {number} of 2)", fill=0, font=font)
        for r, row in enumerate((ROWS[0],) + tuple(body)):
            for x, text in zip(DRAWN_X, row):
                draw.text((x, 200 + 60 * r), text, fill=0, font=font)
        pages.append(image)
    buffer = io.BytesIO()
    pages[0].save(buffer, format="PDF", save_all=True, append_images=pages[1:], resolution=float(DPI))
    return buffer.getvalue()


needs_engine_and_renderer = pytest.mark.skipif(
    not (ocr.rapidocr_available() and pdf_pages.renderer_available()),
    reason="RapidOCR and pypdfium2 are not both installed (optional: pip install -r requirements-ocr.txt)",
)


@needs_engine_and_renderer
def test_the_engine_reads_a_scanned_pdf():
    extract.set_ocr_engine(None)
    content = scanned_pdf()
    # Pillow writes each page as a picture: there is no text layer to find.
    texts, drawn = pdf_pages.pdfium_pages(content)
    assert len(texts) == 2 and not any(t.strip() for t in texts) and all(drawn)

    parsed = read_patch_sheet("scan.pdf", content)

    # Universe and address must be exact. The engine can drop or add a space
    # in a hang position ("USTruss", "M S Truss") on a JPEG-compressed page,
    # so positions are held to their letters only.
    got = {
        f.fixture_id: (f.universe, f.dmx_address, f.mode_name.lower(), f.position_label.replace(" ", ""))
        for f in parsed.fixtures
    }
    assert got == {
        "101": (0, 1, "16ch", "USTruss"),
        "102": (0, 17, "16ch", "USTruss"),
        "201": (1, 1, "14ch", "MSTruss"),
        "202": (1, 15, "14ch", "DSTruss"),
    }
    assert all(f.patch_confirmed is False for f in parsed.fixtures)
    assert parsed.format == "pdf"
    assert parsed.ocr["source"] == "pdf" and parsed.ocr["pages"] == [1, 2]
    # One header and four rows: page 2's header is not repeated in the table.
    assert len(parsed.ocr["rows"]) == 5
