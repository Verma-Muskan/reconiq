"""Reads positioned text from a PDF or image, using OCR only where there is no text."""

from pathlib import Path

import pymupdf

from app.domain.enums import ExtractionMethod
from app.extraction.errors import DocumentError, OcrUnavailableError
from app.extraction.layout import DocumentText, Page, Segment, merge_words
from app.extraction.ocr import OcrEngine, boxes_to_segments

# A page with fewer visible characters than this is treated as scanned.
MIN_TEXT_CHARACTERS = 25
# Longest side of a rendered page, which bounds memory use.
MAX_RENDER_PIXELS = 3000

PDF = "application/pdf"


def open_document(path: Path) -> pymupdf.Document:
    try:
        document = pymupdf.open(path)
    except Exception as error:
        raise DocumentError("The file is damaged or is not a readable document.") from error
    if document.needs_pass:
        document.close()
        raise DocumentError("The PDF is password protected.")
    if document.page_count < 1:
        document.close()
        raise DocumentError("The file has no pages.")
    return document


def _pdf_segments(page: pymupdf.Page) -> list[Segment]:
    words = []
    for x0, y0, x1, y1, text, *_ in page.get_text("words"):
        # Word positions ignore page rotation; apply it so rows read left to right.
        box = pymupdf.Rect(x0, y0, x1, y1) * page.rotation_matrix
        if text.strip():
            words.append(Segment(text, box.x0, box.y0, box.x1, box.y1))
    return merge_words(words)


def render_page(page: pymupdf.Page, dpi: int) -> pymupdf.Pixmap:
    zoom = dpi / 72
    longest = max(page.rect.width, page.rect.height) * zoom
    if longest > MAX_RENDER_PIXELS:
        zoom *= MAX_RENDER_PIXELS / longest
    return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csRGB, alpha=False)


def preview_page(
    path: Path, page_number: int, dpi: int, highlight: tuple[float, float, float, float] | None
) -> bytes | None:
    """A page as PNG, optionally marking an area. None if the page does not exist.

    `highlight` uses the same page coordinates as extraction evidence. The stored file is
    never changed.
    """
    with open_document(path) as source:
        if not 1 <= page_number <= source.page_count:
            return None
        if highlight is None:
            return render_page(source[page_number - 1], dpi).tobytes("png")
        # Images are converted so that a mark can be drawn on them.
        data = source.tobytes() if source.is_pdf else source.convert_to_pdf()
    with pymupdf.open("pdf", data) as document:
        page = document[page_number - 1]
        area = pymupdf.Rect(highlight) + (-2, -2, 2, 2)
        page.draw_rect(
            area * page.derotation_matrix,
            color=(0.86, 0.15, 0.15),
            fill=(1, 0.85, 0.1),
            fill_opacity=0.3,
            width=1.2,
        )
        return render_page(page, dpi).tobytes("png")


def read_document(
    path: Path, mime_type: str, *, ocr: OcrEngine | None, dpi: int, max_pages: int
) -> DocumentText:
    with open_document(path) as document:
        if document.page_count > max_pages:
            raise DocumentError(f"The document has more than {max_pages} pages.")
        pages = []
        for number, page in enumerate(document, start=1):
            width, height = page.rect.width, page.rect.height
            if mime_type == PDF:
                segments = _pdf_segments(page)
                characters = sum(len(s.text.replace(" ", "")) for s in segments)
                # A nearly empty page with nothing drawn on it has nothing for OCR to read.
                nothing_to_scan = not page.get_images() and not page.get_drawings()
                if characters >= MIN_TEXT_CHARACTERS or nothing_to_scan:
                    pages.append(Page(number, width, height, ExtractionMethod.PDF_TEXT, segments))
                    continue
            if ocr is None:
                raise OcrUnavailableError("This file is scanned and OCR is switched off.")
            image_dpi = dpi
            if mime_type != PDF:
                # Read an image at its own resolution rather than resampling it.
                native = pymupdf.Pixmap(str(path))
                image_dpi = native.width / width * 72
            pixmap = render_page(page, image_dpi)
            boxes = ocr.read(pixmap.samples, pixmap.width, pixmap.height)
            segments = boxes_to_segments(boxes, scale=width / pixmap.width)
            pages.append(Page(number, width, height, ExtractionMethod.OCR, segments))
    text = DocumentText(pages)
    if not text.rows:
        raise DocumentError("No text could be read from the document.")
    return text
