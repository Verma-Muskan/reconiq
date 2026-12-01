"""PDF and OCR text sources, and the development sample documents.

The `heldout` documents are deliberately absent: rules must not be tuned against them.
"""

import json
import math
from pathlib import Path
from uuid import uuid4

import pymupdf
import pytest

from app.domain.enums import DocumentType, ExtractionMethod
from app.extraction.classifier import classify
from app.extraction.errors import DocumentError, OcrUnavailableError
from app.extraction.extractor import SCHEMAS, extract
from app.extraction.ocr import OcrBox, boxes_to_segments
from app.extraction.text_source import read_document

ROOT = Path(__file__).resolve().parents[4]
TRUTH = sorted(
    path
    for path in (ROOT / "evaluation" / "ground_truth").glob("*.json")
    if path.name.startswith(("classic", "boxed"))
)
PDF = "application/pdf"


def read(path: Path, ocr=None, mime: str = PDF):
    return read_document(path, mime, ocr=ocr, dpi=100, max_pages=5)


def test_development_samples_exist() -> None:
    assert len(TRUTH) == 48


@pytest.mark.parametrize("path", TRUTH, ids=lambda path: path.stem)
def test_development_sample_is_extracted_exactly(path: Path) -> None:
    record = json.loads(path.read_text(encoding="utf-8"))
    doc_type = DocumentType(record["document_type"])
    text = read(ROOT / record["file"])
    assert classify(text) is doc_type
    actual = extract(text, doc_type, uuid4()).data
    assert actual == SCHEMAS[doc_type].model_validate(record["data"])


class FakeOcr:
    def __init__(self) -> None:
        self.sizes: list[tuple[int, int]] = []

    def read(self, rgb: bytes, width: int, height: int) -> list[OcrBox]:
        assert len(rgb) == width * height * 3
        self.sizes.append((width, height))
        corners = ((100.0, 100.0), (400.0, 100.0), (400.0, 130.0), (100.0, 130.0))
        return [OcrBox("TAX INVOICE", corners, 0.98)]


def save(document: pymupdf.Document, path: Path) -> Path:
    document.save(path)
    return path


def add_scanned_page(document: pymupdf.Document) -> None:
    picture = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 100, 100))
    picture.clear_with(200)
    document.new_page().insert_image(pymupdf.Rect(50, 50, 500, 700), pixmap=picture)


def test_only_pages_without_text_use_ocr(tmp_path: Path) -> None:
    document = pymupdf.open()
    document.new_page().insert_text((50, 80), "This page already has a proper text layer.")
    add_scanned_page(document)
    ocr = FakeOcr()
    text = read(save(document, tmp_path / "mixed.pdf"), ocr)
    assert [page.method for page in text.pages] == [
        ExtractionMethod.PDF_TEXT,
        ExtractionMethod.OCR,
    ]
    assert len(ocr.sizes) == 1
    scanned = text.pages[1].segments[0]
    assert scanned.confidence == 0.98
    # 100 px at 100 dpi is one inch, which is 72 points.
    assert scanned.x0 == pytest.approx(72, abs=0.5)


def test_scan_without_ocr_explains_why(tmp_path: Path) -> None:
    document = pymupdf.open()
    add_scanned_page(document)
    with pytest.raises(OcrUnavailableError, match="OCR"):
        read(save(document, tmp_path / "scan.pdf"))


def test_blank_page_does_not_require_ocr(tmp_path: Path) -> None:
    document = pymupdf.open()
    document.new_page().insert_text((50, 80), "This page already has a proper text layer.")
    document.new_page()
    text = read(save(document, tmp_path / "blank.pdf"))
    assert [page.method for page in text.pages] == [ExtractionMethod.PDF_TEXT] * 2


def test_entirely_empty_document_is_an_error(tmp_path: Path) -> None:
    document = pymupdf.open()
    document.new_page()
    with pytest.raises(DocumentError, match="No text"):
        read(save(document, tmp_path / "empty.pdf"))


def test_images_are_read_at_their_own_size(tmp_path: Path) -> None:
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 900, 600))
    pixmap.clear_with(255)
    path = tmp_path / "photo.png"
    pixmap.save(path)
    ocr = FakeOcr()
    read(path, ocr, "image/png")
    assert ocr.sizes == [(900, 600)]


def test_rotated_page_reads_left_to_right(tmp_path: Path) -> None:
    document = pymupdf.open()
    page = document.new_page(width=600, height=800)
    page.insert_text((100, 700), "Invoice number INV-1 on a rotated page", rotate=90)
    page.set_rotation(90)
    text = read(save(document, tmp_path / "rotated.pdf"))
    assert text.rows[0].text.startswith("Invoice number")


def test_damaged_file(tmp_path: Path) -> None:
    path = tmp_path / "bad.pdf"
    path.write_bytes(b"%PDF-1.7 broken")
    with pytest.raises(DocumentError):
        read(path)


def test_skewed_scan_is_straightened() -> None:
    angle = math.radians(2)

    def rotated(x: float, y: float) -> tuple[float, float]:
        return (
            x * math.cos(angle) - y * math.sin(angle),
            x * math.sin(angle) + y * math.cos(angle),
        )

    def box(text: str, x0: float, y0: float, width: float) -> OcrBox:
        corners = [(x0, y0), (x0 + width, y0), (x0 + width, y0 + 20), (x0, y0 + 20)]
        return OcrBox(text, tuple(rotated(*corner) for corner in corners), 0.9)

    segments = boxes_to_segments(
        [box("a long line of text on the left", 50, 300, 400), box("far right", 900, 300, 100)],
        scale=1.0,
    )
    assert segments[0].center_y == pytest.approx(segments[1].center_y, abs=0.1)
