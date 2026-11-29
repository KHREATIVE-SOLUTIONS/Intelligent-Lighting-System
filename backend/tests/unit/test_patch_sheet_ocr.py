"""
Patch sheets off a photo
========================

The table rebuild is tested on boxes made up here, so it always runs. The real
engine (RapidOCR, optional: backend/requirements-ocr.txt) reads a table drawn
with Pillow, never a real photo and never the network; that test is skipped
when the engine is not installed.
"""

import io

import pytest
from PIL import Image, ImageDraw, ImageFont

from app.services.patch_sheet import extract, ocr, reader
from app.services.patch_sheet.ocr import Char, Word, doubtful_cells, rebuild_rows
from app.services.patch_sheet.reader import read_patch_sheet
from app.services.venue_import.model import VenueImportError

H = 20  # line height of the made-up boxes


def word(text, x0, row, width=None, confidence=0.99, chars=None, dy=0.0):
    y0 = 100 + row * 40 + dy
    return Word(text, x0, y0, x0 + (width or 10 * len(text)), y0 + H, confidence, chars or [])


def chars_of(text, x0, step=10, confidence=0.99):
    return [Char(c, x0 + i * step, x0 + i * step + step - 2, confidence) for i, c in enumerate(text)]


# Column left edges: FID, Label, Type, Mode, Universe, Address, Position.
X = [20, 110, 260, 520, 640, 780, 920]


def sheet_words():
    return [
        # A title across the top is a line of its own, not a header.
        word("Example Festival Main Stage Patch", 20, -1, width=600),
        word("FID", X[0], 0), word("Label", X[1], 0),
        # Run together by the engine; still a header the parser knows.
        word("FixtureType", X[2], 0), word("Mode", X[3], 0),
        word("Universe", X[4], 0), word("DMXAddress", X[5], 0), word("Position", X[6], 0),

        word("101", X[0], 1), word("Spot 1", X[1], 1), word("AcmeBeam300", X[2], 1),
        word("16ch", X[3], 1), word("1", X[4], 1),
        # Read low, and a hair lower on the page: still the same line.
        word("17", X[5], 1, confidence=0.61, dy=3), word("US Truss", X[6], 1),

        word("201", X[0], 2), word("Wash 1", X[1], 2), word("AcmeWash7", X[2], 2),
        # No Mode cell: the cells after it must not move left.
        word("2", X[4], 2), word("1", X[5], 2),
        # Position left blank too.

        # One box the engine ran across Universe and Address ("2" and "I5"):
        # cut between its characters, and the I flagged as not a number.
        word("202", X[0], 3), word("Wash 2", X[1], 3), word("AcmeWash7", X[2], 3),
        word("14ch", X[3], 3),
        word("2I5", X[4], 3, width=X[5] + 20 - X[4],
             chars=[Char("2", X[4], X[4] + 8, 0.99), Char("I", X[5], X[5] + 8, 0.97),
                    Char("5", X[5] + 10, X[5] + 18, 0.99)]),
        word("DS Truss", X[6], 3),
    ]


def test_rows_are_rebuilt_under_their_headers_from_boxes():
    table = rebuild_rows(sheet_words())

    assert table.header_index == 1
    assert table.texts()[0] == ["Example Festival Main Stage Patch"]
    assert table.texts()[1] == ["FID", "Label", "FixtureType", "Mode", "Universe", "dmx address", "Position"]
    assert table.texts()[2] == ["101", "Spot 1", "AcmeBeam300", "16ch", "1", "17", "US Truss"]
    assert table.texts()[3] == ["201", "Wash 1", "AcmeWash7", "", "2", "1", ""]
    assert table.texts()[4] == ["202", "Wash 2", "AcmeWash7", "14ch", "2", "I5", "DS Truss"]
    assert table.rows[2][5].confidence == pytest.approx(0.61)
    assert table.rows[3][3].confidence is None


def test_low_confidence_and_non_numbers_are_listed_for_checking():
    doubtful = doubtful_cells(rebuild_rows(sheet_words()))
    by_text = {cell["text"]: cell for cell in doubtful}

    assert set(by_text) == {"17", "I5"}
    assert by_text["17"]["header"] == "dmx address" and "61% confidence" in by_text["17"]["reason"]
    assert by_text["I5"]["reason"] == "is not a number"


def test_no_header_gives_the_lines_as_they_are():
    table = rebuild_rows([word("hello", 20, 0), word("world", 200, 0), word("again", 20, 1)])
    assert table.header_index is None
    assert table.texts() == [["hello", "world"], ["again"]]
    assert rebuild_rows([]).rows == []


def test_boxes_become_a_patch_like_a_csv_import(monkeypatch):
    monkeypatch.setattr(reader, "rapidocr_available", lambda: True)
    monkeypatch.setattr(reader, "read_photo_table", lambda content: rebuild_rows(sheet_words()))

    parsed = read_patch_sheet("sheet.jpg", b"\xff\xd8\xff\xe0 pixels")

    assert parsed.format == "image"
    spot = next(f for f in parsed.fixtures if f.name == "Spot 1")
    assert (spot.type_name, spot.mode_name, spot.universe, spot.dmx_address, spot.position_label) == (
        "AcmeBeam300", "16ch", 0, 17, "US Truss",
    )
    wash = next(f for f in parsed.fixtures if f.name == "Wash 1")
    assert (wash.mode_name, wash.universe, wash.dmx_address, wash.position_label) == ("", 1, 1, "")
    assert all(f.patch_confirmed is False for f in parsed.fixtures)
    assert any("Check every address" in w for w in parsed.warnings)
    assert any("'17' read with 61% confidence" in w for w in parsed.warnings)
    assert parsed.ocr["rows"][0][0]["text"] == "FID"
    assert {(c["row"], c["text"]) for c in parsed.ocr["doubtful"]} == {(1, "17"), (3, "I5")}


def test_a_missing_engine_says_how_to_install_it(monkeypatch):
    monkeypatch.setattr(ocr, "rapidocr_available", lambda: False)
    monkeypatch.setattr(reader, "rapidocr_available", lambda: False)
    monkeypatch.setattr(extract, "_tesseract_available", lambda: False)
    extract.set_ocr_engine(None)

    assert not extract.ocr_available()
    with pytest.raises(VenueImportError) as raised:
        read_patch_sheet("sheet.png", b"\x89PNG\r\n\x1a\n pixels")
    message = str(raised.value)
    assert "no local OCR engine" in message
    assert "pip install -r requirements-ocr.txt" in message
    assert "CSV or XLSX" in message


def test_a_photo_is_turned_upright_made_grey_and_enlarged():
    image = Image.new("RGB", (400, 300), "white")
    exif = image.getexif()
    exif[0x0112] = 6  # stored on its side: turn 90 degrees to show it
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", exif=exif.tobytes())

    prepared = ocr.prepare_image(buffer.getvalue())

    assert prepared.mode == "L"
    assert prepared.height > prepared.width  # upright: portrait now
    assert max(prepared.size) == 1200  # enlarged, but by no more than 3x


def test_heic_is_refused_with_what_to_do():
    with pytest.raises(VenueImportError, match="JPEG"):
        ocr.prepare_image(b"\x00\x00\x00\x18ftypheic" + b"\x00" * 32)


# --- the real engine --------------------------------------------------------

ROWS = [
    ("FID", "Label", "Fixture Type", "Mode", "Universe", "Address", "Position"),
    ("101", "Spot 1", "Acme Beam 300", "16ch", "1", "1", "US Truss"),
    ("102", "Spot 2", "Acme Beam 300", "16ch", "1", "17", "US Truss"),
    ("201", "Wash 1", "Acme Wash 7", "14ch", "2", "1", ""),
    ("202", "Wash 2", "Acme Wash 7", "", "2", "15", "DS Truss"),
]


def render_sheet(skew: float = 0.0) -> bytes:
    font = ImageFont.load_default(size=22)
    image = Image.new("RGB", (1100, 300), "white")
    draw = ImageDraw.Draw(image)
    draw.text((20, 15), "Example Festival - Main Stage Patch", fill="black", font=font)
    for r, row in enumerate(ROWS):
        for x, text in zip(X, row):
            draw.text((x, 70 + 42 * r), text, fill="black", font=font)
    if skew:
        image = image.rotate(skew, expand=True, fillcolor="white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


needs_engine = pytest.mark.skipif(
    not ocr.rapidocr_available(),
    reason="RapidOCR is not installed (optional: pip install -r requirements-ocr.txt)",
)


@needs_engine
@pytest.mark.parametrize("skew", [0.0, 3.0])
def test_the_engine_reads_a_drawn_patch_sheet(skew):
    extract.set_ocr_engine(None)
    parsed = read_patch_sheet("sheet.png", render_sheet(skew))

    got = {
        f.fixture_id: (f.universe, f.dmx_address, f.mode_name.lower(), f.position_label.replace(" ", "").upper())
        for f in parsed.fixtures
    }
    assert got == {
        "101": (0, 1, "16ch", "USTRUSS"),
        "102": (0, 17, "16ch", "USTRUSS"),
        "201": (1, 1, "14ch", ""),
        "202": (1, 15, "", "DSTRUSS"),
    }
    types = {f.fixture_id: f.type_name.replace(" ", "").lower() for f in parsed.fixtures}
    assert types == {"101": "acmebeam300", "102": "acmebeam300", "201": "acmewash7", "202": "acmewash7"}
    assert all(f.patch_confirmed is False for f in parsed.fixtures)
    assert parsed.ocr and parsed.ocr["engine"] == "rapidocr" and len(parsed.ocr["rows"]) == 5
