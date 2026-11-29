"""
A patch table off a photo
=========================

RapidOCR (rapidocr-onnxruntime) reads the photo on this machine: its models
ship inside the pip wheel, it runs on onnxruntime, and nothing is downloaded
or sent anywhere. It is optional (backend/requirements-ocr.txt). Without it a
photo is refused with the install line, and every other import still works.

The engine gives boxes, not a table. This file turns the boxes back into rows:

1. The photo is prepared: turned upright by its EXIF tag, made grey, and
   enlarged when it is small. A page shot at a slant is turned straight by the
   slope of its text lines and read again.
2. Boxes are grouped into lines by height on the page.
3. The header line (found by the same header matching a CSV gets) gives each
   column its span across the page. A piece of text belongs to the column it
   sits under, so an empty cell stays empty rather than moving the cells after
   it one column to the left. A box that runs across two columns is cut
   between its characters at the column boundary.
4. Each cell keeps the lowest score of its characters. A cell under the score
   threshold, or an address, universe or footprint cell holding anything but
   digits and separators, is listed for the operator to check. Nothing is
   corrected: a digit the engine was unsure of is shown, not guessed at.

rebuild_rows is pure (boxes in, cells out), so it is tested without the engine.
"""

import importlib.util
import io
import math
import re
import threading
from dataclasses import dataclass, field
from statistics import median
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services.venue_import.csv_patch import HEADER_ALIASES, _normalise, find_header_row, header_columns
from app.services.venue_import.model import VenueImportError

ENGINE_NAME = "rapidocr"
LOW_CONFIDENCE = 0.85
INSTALL_LINE = "pip install -r requirements-ocr.txt (in backend/)"
# Below this the long side is enlarged: small text is where OCR misreads digits.
MIN_LONG_SIDE = 1600
MAX_UPSCALE = 3.0
# A page tilted less than this is read as it is.
DESKEW_MIN_DEGREES = 0.7
DESKEW_MAX_DEGREES = 15.0

NUMERIC_FIELDS = ("address", "universe", "channel_count", "number")
_NUMERIC_TEXT = re.compile(r"^[0-9]+([./:\- ][0-9]+)?$")

HEIC_NOT_READ = (
    "HEIC photos are not read here. On the phone, share or save the photo as JPEG "
    "(iPhone: Settings > Camera > Formats > Most Compatible), or take a screenshot of it."
)


@dataclass
class Char:
    text: str
    x0: float
    x1: float
    confidence: float


@dataclass
class Word:
    """One box the engine read: a word or a run of words on one line."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    confidence: float = 1.0
    # Per-character boxes, when the engine gives them. Used to cut a box that
    # runs across two columns.
    chars: List[Char] = field(default_factory=list)

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def height(self) -> float:
        return max(self.y1 - self.y0, 1.0)


@dataclass
class Cell:
    text: str = ""
    confidence: Optional[float] = None  # None: nothing was read here

    def as_dict(self) -> Dict[str, Any]:
        return {"text": self.text, "confidence": None if self.confidence is None else round(self.confidence, 3)}


@dataclass
class OcrTable:
    """Rows rebuilt from boxes. header_index is the row the columns come from (or None)."""

    rows: List[List[Cell]]
    header_index: Optional[int] = None

    def texts(self) -> List[List[str]]:
        return [[cell.text for cell in row] for row in self.rows]


# --- lines and columns ------------------------------------------------------


def group_lines(words: Sequence[Word]) -> List[List[Word]]:
    """Words grouped into lines, top to bottom, each line left to right."""
    words = [w for w in words if w.text.strip()]
    if not words:
        return []
    tolerance = 0.5 * median(w.height for w in words)
    lines: List[List[Word]] = []
    centres: List[float] = []
    for word in sorted(words, key=lambda w: w.cy):
        if lines and abs(word.cy - centres[-1]) <= tolerance:
            lines[-1].append(word)
            centres[-1] = sum(w.cy for w in lines[-1]) / len(lines[-1])
        else:
            lines.append([word])
            centres.append(word.cy)
    return [sorted(line, key=lambda w: w.x0) for line in lines]


def _spans(header: List[Word]) -> List[Tuple[float, float]]:
    """Each header's column across the page: out to halfway to its neighbours."""
    spans = []
    for index, word in enumerate(header):
        left = -math.inf if index == 0 else (header[index - 1].x1 + word.x0) / 2
        right = math.inf if index == len(header) - 1 else (word.x1 + header[index + 1].x0) / 2
        spans.append((left, right))
    return spans


def _column_of(x0: float, x1: float, spans: List[Tuple[float, float]]) -> int:
    best, best_overlap = 0, -math.inf
    for index, (left, right) in enumerate(spans):
        overlap = min(x1, right) - max(x0, left)
        if overlap > best_overlap:
            best, best_overlap = index, overlap
    return best


def _cut(word: Word, spans: List[Tuple[float, float]]) -> List[Tuple[int, Word]]:
    """A box placed in columns: whole when it sits in one, cut between characters when it spans two."""
    if not word.chars:
        return [(_column_of(word.x0, word.x1, spans), word)]
    by_column: Dict[int, List[Char]] = {}
    for char in word.chars:
        by_column.setdefault(_column_of(char.x0, char.x1, spans), []).append(char)
    if len(by_column) == 1:
        return [(next(iter(by_column)), word)]
    pieces = []
    for column, chars in sorted(by_column.items()):
        text = "".join(c.text for c in chars).strip()
        if not text:
            continue
        pieces.append((column, Word(
            text=text, x0=chars[0].x0, x1=chars[-1].x1, y0=word.y0, y1=word.y1,
            confidence=min(c.confidence for c in chars), chars=chars,
        )))
    return pieces


def _squash_header(text: str) -> str:
    """A header the engine ran together ("DMXAddress") written as the alias it matches."""
    normalised = _normalise(text)
    squashed = normalised.replace(" ", "")
    aliases = [alias for group in HEADER_ALIASES.values() for alias in group]
    if not squashed or normalised in aliases:
        return text
    return next((alias for alias in aliases if alias.replace(" ", "") == squashed), text)


def rebuild_rows(words: Sequence[Word]) -> OcrTable:
    """The table the boxes make. Lines above the header are kept as they are, one
    cell per box, so the parser sees a title for what it is."""
    lines = group_lines(words)
    if not lines:
        return OcrTable(rows=[])
    for line in lines:
        for word in line:
            word.text = word.text.strip()

    plain = [[w.text for w in line] for line in lines]
    squashed = [[_squash_header(t) for t in row] for row in plain]
    score, header_index = find_header_row(squashed)
    if score < 2:
        return OcrTable(rows=[[Cell(w.text, w.confidence) for w in line] for line in lines])

    header = lines[header_index]
    for word, text in zip(header, squashed[header_index]):
        word.text = text
    spans = _spans(header)

    rows: List[List[Cell]] = [[Cell(w.text, w.confidence) for w in line] for line in lines[:header_index]]
    rows.append([Cell(w.text, w.confidence) for w in header])
    for line in lines[header_index + 1:]:
        cells = [Cell() for _ in header]
        for word in line:
            for column, piece in _cut(word, spans):
                cell = cells[column]
                cell.text = f"{cell.text} {piece.text}".strip()
                cell.confidence = piece.confidence if cell.confidence is None else min(cell.confidence, piece.confidence)
        rows.append(cells)
    return OcrTable(rows=rows, header_index=header_index)


def doubtful_cells(table: OcrTable, threshold: float = LOW_CONFIDENCE) -> List[Dict[str, Any]]:
    """The cells to check by eye: a low score, or a number column that does not hold a number."""
    if table.header_index is None:
        return []
    header = table.rows[table.header_index]
    fields = header_columns([c.text for c in header])
    numeric = {column for name, column in fields.items() if name in NUMERIC_FIELDS}
    out: List[Dict[str, Any]] = []
    for row_index in range(table.header_index + 1, len(table.rows)):
        for column, cell in enumerate(table.rows[row_index]):
            if not cell.text:
                continue
            reasons = []
            if cell.confidence is not None and cell.confidence < threshold:
                reasons.append(f"read with {cell.confidence:.0%} confidence")
            if column in numeric and not _NUMERIC_TEXT.match(cell.text):
                reasons.append("is not a number")
            if reasons:
                out.append({
                    "row": row_index, "column": column, "header": header[column].text,
                    "text": cell.text, "reason": " and ".join(reasons),
                })
    return out


# --- the engine -------------------------------------------------------------

_engine = None
_engine_lock = threading.Lock()


def rapidocr_available() -> bool:
    try:
        return importlib.util.find_spec("rapidocr_onnxruntime") is not None
    except (ImportError, ValueError):
        return False


def _rapidocr():
    global _engine
    with _engine_lock:
        if _engine is None:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore

            _engine = RapidOCR()
        return _engine


def prepare_image(content: bytes):
    """The photo upright (EXIF), grey, and big enough to read. A PIL image."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    if content[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1", b"ftyphevc"):
        raise VenueImportError(HEIC_NOT_READ)
    try:
        image = Image.open(io.BytesIO(content))
        image.load()
    except (UnidentifiedImageError, OSError) as e:
        raise VenueImportError(f"The photo could not be opened as an image: {e}")
    image = ImageOps.exif_transpose(image).convert("L")
    long_side = max(image.size)
    if long_side < MIN_LONG_SIDE:
        scale = min(MIN_LONG_SIDE / long_side, MAX_UPSCALE)
        image = image.resize((round(image.width * scale), round(image.height * scale)), Image.LANCZOS)
    return image


def _read(image) -> Tuple[List[Word], float]:
    """Boxes off a prepared image, and the median slope of its text lines in degrees."""
    import numpy as np

    result, _ = _rapidocr()(np.array(image.convert("RGB")), return_word_box=True)
    words: List[Word] = []
    slopes: List[float] = []
    for item in result or []:
        quad, text, score = item[0], item[1], float(item[2])
        xs = [p[0] for p in quad]
        ys = [p[1] for p in quad]
        width = math.hypot(quad[1][0] - quad[0][0], quad[1][1] - quad[0][1])
        if width > 3 * (max(ys) - min(ys)) / 2 and width > 40:
            slopes.append(math.degrees(math.atan2(quad[1][1] - quad[0][1], quad[1][0] - quad[0][0])))
        chars: List[Char] = []
        if len(item) >= 6 and item[3] and len(item[3]) == len(item[4]):
            for box, char, char_score in zip(item[3], item[4], item[5]):
                chars.append(Char(char, min(p[0] for p in box), max(p[0] for p in box), float(char_score)))
        confidence = min([c.confidence for c in chars] or [score])
        words.append(Word(str(text), min(xs), min(ys), max(xs), max(ys), confidence, chars))
    return words, (median(slopes) if slopes else 0.0)


def read_photo_table(content: bytes, deskew: bool = True) -> OcrTable:
    """The table on a photo of a patch sheet. Raises VenueImportError when nothing is read."""
    from PIL import Image

    image = prepare_image(content)
    try:
        words, slope = _read(image)
        if deskew and DESKEW_MIN_DEGREES <= abs(slope) <= DESKEW_MAX_DEGREES:
            # PIL turns anticlockwise for a positive angle; a line falling to the
            # right (positive slope, y down) needs exactly that.
            image = image.rotate(slope, resample=Image.BICUBIC, expand=True, fillcolor=255)
            words, _ = _read(image)
    except VenueImportError:
        raise
    except Exception as e:
        raise VenueImportError(f"The photo could not be read: {e}")
    if not words:
        raise VenueImportError(
            "No text was found in the photo. Take it again flat, well lit and straight on, "
            "with the table filling the frame."
        )
    return rebuild_rows(words)
