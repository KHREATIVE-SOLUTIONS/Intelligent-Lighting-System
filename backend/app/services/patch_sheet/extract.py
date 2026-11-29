"""
Text out of a PDF or a photo
============================

Both are optional. Neither a PDF reader nor an OCR engine is a dependency of
this system, and nothing here installs one, calls a network service or costs
money. Each function uses a local library if the machine happens to have it
and otherwise says, in words an operator can act on, what to do instead.

PDF: pypdf (or the older PyPDF2), then pdfminer.six, whichever imports.
Layout-preserving extraction is asked for where the library offers it, because
the table reader needs the gaps between columns.

Photo: RapidOCR when it is installed (see ocr.py: it gives boxes, and the
table is rebuilt from where they sit). Otherwise an OCR engine is a function
from image bytes to text: pytesseract over a local Tesseract, when both the
Python module and the tesseract program are present. set_ocr_engine plugs in
another local text engine, which then comes first.
"""

import io
from typing import Callable, List, Optional

from app.services.venue_import.model import VenueImportError

OcrEngine = Callable[[bytes], str]

NO_PDF_READER = (
    "PDF files cannot be read on this machine: no PDF reader (pypdf or pdfminer.six) is "
    "installed. Export the patch as CSV or XLSX instead, or copy the table out of the PDF "
    "into a .txt file and import that. A scanned PDF can be read once the free local OCR "
    "is set up: pip install -r requirements-ocr.txt (in backend/)."
)
NO_PDF_TEXT = (
    "The PDF holds no text, so it is probably a scan. Export the patch as CSV or XLSX, or "
    "import a photo of the page on a machine with local OCR set up."
)


def no_pdf_ocr(missing: str) -> str:
    """What to say about a scanned PDF when `missing` (the OCR engine, the PDF renderer) is not installed."""
    return (
        f"This PDF is a scan: its pages are pictures with no text in them. Scanned pages are "
        f"read by local OCR, but {missing} is not installed on this machine. Install the free "
        f"local engine and renderer with: pip install -r requirements-ocr.txt (in backend/), "
        f"then restart the server. Until then, export the patch as CSV or XLSX, or type the "
        f"table into a .txt file and import that."
    )
NO_OCR = (
    "Photos cannot be read on this machine: no local OCR engine is set up. Install the "
    "free local engine with: pip install -r requirements-ocr.txt (in backend/), then "
    "restart the server. Until then, export the patch as CSV or XLSX, or type the table "
    "into a .txt file and import that."
)

_ocr_engine: Optional[OcrEngine] = None


def _pypdf_pages(content: bytes) -> Optional[List[str]]:
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError:
        try:
            from PyPDF2 import PdfReader  # type: ignore
        except ImportError:
            return None
    reader = PdfReader(io.BytesIO(content))
    pages = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text(extraction_mode="layout") or "")
        except TypeError:
            # An older release with no layout mode.
            pages.append(page.extract_text() or "")
    return pages


def _pdfminer_pages(content: bytes) -> Optional[List[str]]:
    try:
        from pdfminer.high_level import extract_text  # type: ignore
    except ImportError:
        return None
    # pdfminer ends every page with a form feed.
    pages = (extract_text(io.BytesIO(content)) or "").split("\x0c")
    if len(pages) > 1 and not pages[-1].strip():
        pages.pop()
    return pages


def pdf_reader_available() -> bool:
    for module in ("pypdf", "PyPDF2", "pdfminer.high_level"):
        try:
            __import__(module)
            return True
        except ImportError:
            continue
    return False


def pdf_page_texts(content: bytes) -> Optional[List[str]]:
    """The text of each page of a PDF, columns kept apart, or None when no PDF
    reader is installed. Raises VenueImportError for a damaged file."""
    for reader in (_pypdf_pages, _pdfminer_pages):
        try:
            pages = reader(content)
        except VenueImportError:
            raise
        except Exception as e:  # a damaged or encrypted file, whatever the library calls it
            raise VenueImportError(f"The PDF could not be read: {e}")
        if pages is not None:
            return pages
    return None


def pdf_text(content: bytes) -> str:
    """The text of a PDF. Raises VenueImportError when it cannot be had."""
    pages = pdf_page_texts(content)
    if pages is None:
        raise VenueImportError(NO_PDF_READER)
    text = "\n".join(pages)
    if not text.strip():
        raise VenueImportError(NO_PDF_TEXT)
    return text


def _tesseract(content: bytes) -> str:
    import pytesseract  # type: ignore
    from PIL import Image

    with Image.open(io.BytesIO(content)) as image:
        # Page segmentation 6: one uniform block of text, which keeps a table's
        # rows as lines. preserve_interword_spaces keeps the gaps between columns.
        return pytesseract.image_to_string(
            image.convert("L"), config="--psm 6 -c preserve_interword_spaces=1"
        )


def _tesseract_available() -> bool:
    try:
        import pytesseract  # type: ignore
        from PIL import Image  # noqa: F401

        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


def set_ocr_engine(engine: Optional[OcrEngine]) -> None:
    """Use `engine` (image bytes -> text) for photos. None goes back to the default."""
    global _ocr_engine
    _ocr_engine = engine


def plugged_ocr_engine() -> Optional[OcrEngine]:
    return _ocr_engine


def ocr_available() -> bool:
    from .ocr import rapidocr_available

    return _ocr_engine is not None or rapidocr_available() or _tesseract_available()


def image_text(content: bytes) -> str:
    """The text read off a photo by a text engine (a plugged-in one, then Tesseract).

    Raises VenueImportError when neither is set up.
    """
    engine = _ocr_engine or (_tesseract if _tesseract_available() else None)
    if engine is None:
        raise VenueImportError(NO_OCR)
    try:
        text = engine(content)
    except VenueImportError:
        raise
    except Exception as e:
        raise VenueImportError(f"The photo could not be read: {e}")
    if not (text or "").strip():
        raise VenueImportError("No text was found in the photo.")
    return text
