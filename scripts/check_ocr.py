"""Smoke test: can OCR run here and read a clean, synthetic invoice image?

This checks the installation. Accuracy is measured by evaluation/metrics.py.

    .venv\\Scripts\\python.exe scripts\\check_ocr.py
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import pymupdf  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.extraction.errors import DocumentError  # noqa: E402
from app.extraction.ocr import PaddleOcrEngine  # noqa: E402
from app.extraction.text_source import read_document  # noqa: E402

LINES = [
    "TAX INVOICE",
    "Invoice No: INV-2026-0042",
    "Invoice Date: 05/11/2026",
    "GSTIN: 27ABCDE1234F1Z5",
    "PO Number: PO-7781",
    "CGST 10,620.00   SGST 10,620.00",
    "Grand Total: Rs. 1,39,240.00",
]
EXPECTED = [
    "INV-2026-0042",
    "05/11/2026",
    "27ABCDE1234F1Z5",
    "PO-7781",
    "10,620.00",
    "1,39,240.00",
]


def render_image(path: Path) -> None:
    """Text drawn on a page and saved as a picture, so there is no text layer."""
    with pymupdf.open() as document:
        page = document.new_page(width=420, height=60 + 32 * len(LINES))
        for index, line in enumerate(LINES):
            page.insert_text((30, 45 + 32 * index), line, fontsize=15)
        page.get_pixmap(dpi=200).save(path)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    settings = get_settings()
    engine = PaddleOcrEngine(
        settings.ocr_detection_model,
        settings.ocr_recognition_model,
        settings.ocr_cache_dir,
        settings.ocr_detection_max_side,
    )
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "invoice.png"
        render_image(path)
        start = time.perf_counter()
        try:
            text = read_document(path, "image/png", ocr=engine, dpi=settings.ocr_dpi, max_pages=1)
        except DocumentError as error:
            print(f"FAIL: {error}")
            return 1
        seconds = time.perf_counter() - start

    print("Recognised text:")
    for row in text.rows:
        print(f"  {row.text}")
    recognised = text.text.replace(" ", "")
    missing = [value for value in EXPECTED if value not in recognised]
    print(f"\nTime including model load and any first-time download: {seconds:.1f}s")
    print(f"Expected values read exactly: {len(EXPECTED) - len(missing)}/{len(EXPECTED)}")
    if missing:
        print(f"Not read exactly: {', '.join(missing)}")
    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
