"""Builds page text from (x, y, text) triples, without any PDF."""

from app.domain.enums import ExtractionMethod
from app.extraction.layout import DocumentText, Page, Segment


def segment(x: float, y: float, text: str, height: float = 10) -> Segment:
    return Segment(text, x, y, x + 5 * len(text), y + height)


def page_text(*items: tuple[float, float, str], number: int = 1) -> Page:
    return Page(number, 600, 800, ExtractionMethod.PDF_TEXT, [segment(*item) for item in items])


def document(*items: tuple[float, float, str]) -> DocumentText:
    return DocumentText([page_text(*items)])
