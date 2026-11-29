"""
A PDF page by page
==================

A PDF printed from a console has a text layer and is read as text (extract.py).
A scanned sheet is pictures of pages with no text at all. Each such page is
drawn to an image here and read by the same local OCR as a photo (ocr.py).

Which page is which is decided from the text each page gives: a page with
almost nothing on it (a stamped page number, a stray mark) is a scan. That
choice is plan_pages, pure, tested without any library.

The renderer is pypdfium2 (the PDF engine in Chrome as a pip wheel: free,
local, no network), from backend/requirements-ocr.txt. It is optional like the
OCR engine. When pypdf and pdfminer are both missing it also says how much
text each page has, so a scan can be read with requirements-ocr.txt alone.
"""

import io
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from app.services.venue_import.model import VenueImportError

MAX_OCR_PAGES = 10
# Fewer letters and digits than this and the page is taken for a scan.
MIN_TEXT_CHARS = 8
# 200 dpi puts an A4 or Letter page at about 1650 x 2300 pixels: big enough
# that prepare_image does not enlarge it, small enough to read in seconds.
RENDER_DPI = 200


def has_text_layer(text: str) -> bool:
    return sum(c.isalnum() for c in text or "") >= MIN_TEXT_CHARS


@dataclass
class PagePlan:
    """Page numbers (from 0) to read as text, to OCR, and image pages left out by the cap."""

    text_pages: List[int] = field(default_factory=list)
    ocr_pages: List[int] = field(default_factory=list)
    skipped_pages: List[int] = field(default_factory=list)
    blank_pages: List[int] = field(default_factory=list)

    def warnings(self) -> List[str]:
        if not self.skipped_pages:
            return []
        shown = ", ".join(str(p + 1) for p in self.skipped_pages)
        return [
            f"Only the first {MAX_OCR_PAGES} scanned pages are read by OCR; page(s) {shown} were not read. "
            "Split the PDF and import the rest separately, or export the patch as CSV or XLSX."
        ]


def plan_pages(texts: List[str], drawn: Optional[List[bool]] = None, cap: int = MAX_OCR_PAGES) -> PagePlan:
    """Which pages have text to read and which are scans to OCR, in page order.

    `drawn` says whether each page draws anything at all (an image, lines,
    text turned to outlines). A page with no text that draws nothing is blank
    and is left out. Without it, every page with no text is taken for a scan.
    """
    plan = PagePlan()
    for index, text in enumerate(texts):
        if has_text_layer(text):
            plan.text_pages.append(index)
        elif drawn is not None and index < len(drawn) and not drawn[index]:
            plan.blank_pages.append(index)
        elif len(plan.ocr_pages) < cap:
            plan.ocr_pages.append(index)
        else:
            plan.skipped_pages.append(index)
    return plan


# --- pypdfium2 ---------------------------------------------------------------


def renderer_available() -> bool:
    try:
        import pypdfium2  # type: ignore  # noqa: F401

        return True
    except ImportError:
        return False


def _open(content: bytes):
    import pypdfium2 as pdfium  # type: ignore

    try:
        return pdfium.PdfDocument(content)
    except Exception as e:
        raise VenueImportError(
            f"The PDF could not be read: {e}. Export the patch as CSV or XLSX instead."
        )


def pdfium_pages(content: bytes) -> Tuple[List[str], List[bool]]:
    """Each page's text layer (without its columns: enough to tell a scan) and
    whether the page draws anything at all."""
    document = _open(content)
    try:
        texts: List[str] = []
        drawn: List[bool] = []
        for index in range(len(document)):
            try:
                page = document[index]
                textpage = page.get_textpage()
                try:
                    texts.append(textpage.get_text_range() or "")
                    drawn.append(next(iter(page.get_objects(max_depth=1)), None) is not None)
                finally:
                    textpage.close()
                    page.close()
            except Exception as e:
                raise VenueImportError(f"Page {index + 1} of the PDF could not be read: {e}")
        return texts, drawn
    finally:
        document.close()


def render_pages(content: bytes, pages: List[int], dpi: int = RENDER_DPI) -> List[bytes]:
    """Each listed page drawn as a PNG, white behind it."""
    document = _open(content)
    images: List[bytes] = []
    try:
        for index in pages:
            try:
                page = document[index]
                try:
                    image = page.render(scale=dpi / 72).to_pil()
                finally:
                    page.close()
                buffer = io.BytesIO()
                image.convert("RGB").save(buffer, format="PNG")
            except Exception as e:
                raise VenueImportError(f"Page {index + 1} of the PDF could not be drawn for OCR: {e}")
            images.append(buffer.getvalue())
        return images
    finally:
        document.close()
