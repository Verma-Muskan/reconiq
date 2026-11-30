"""Smoke test: can PaddleOCR run here and read a clean, synthetic invoice image?

This checks the installation. It is not an accuracy measurement: real scans are harder.

    .venv-ocr\\Scripts\\python.exe scripts\\check_ocr.py
"""

import os
import sys
import tempfile
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PADDLE_PDX_CACHE_HOME", str(PROJECT_ROOT / "models_cache" / "paddle"))

LINES = [
    "TAX INVOICE",
    "Invoice No: INV-2026-0042",
    "Invoice Date: 05/11/2026",
    "GSTIN: 27ABCDE1234F1Z5",
    "PO Number: PO-7781",
    "Steel Bracket   HSN 7308   Qty 100   Rate 1,180.00",
    "CGST 10,620.00   SGST 10,620.00",
    "Grand Total: Rs. 1,39,240.00",
]
EXPECTED = [
    "INV-2026-0042",
    "05/11/2026",
    "27ABCDE1234F1Z5",
    "PO-7781",
    "1,180.00",
    "10,620.00",
    "1,39,240.00",
]


def render_image(path: Path) -> None:
    from PIL import Image, ImageDraw, ImageFont

    try:
        font = ImageFont.truetype("arial.ttf", 30)
    except OSError:
        font = ImageFont.load_default(size=30)
    image = Image.new("RGB", (1100, 80 + 70 * len(LINES)), "white")
    draw = ImageDraw.Draw(image)
    for index, line in enumerate(LINES):
        draw.text((50, 40 + 70 * index), line, fill="black", font=font)
    image.save(path)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    from paddleocr import PaddleOCR

    with tempfile.TemporaryDirectory() as directory:
        image_path = Path(directory) / "invoice.png"
        render_image(image_path)

        start = time.perf_counter()
        ocr = PaddleOCR(
            lang="en",
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            # oneDNN fails on some CPU builds of PaddlePaddle 3.x.
            enable_mkldnn=False,
        )
        load_seconds = time.perf_counter() - start

        start = time.perf_counter()
        pages = ocr.predict(str(image_path))
        read_seconds = time.perf_counter() - start

    texts = [text for page in pages for text in page["rec_texts"]]
    print("Recognised text:")
    for text in texts:
        print(f"  {text}")

    # Spacing differences are ignored; every character otherwise has to match.
    recognised = "".join(texts).replace(" ", "")
    found = [value for value in EXPECTED if value in recognised]
    missing = [value for value in EXPECTED if value not in found]
    print(f"\nModel load (includes any first-time download): {load_seconds:.1f}s")
    print(f"Reading one page: {read_seconds:.1f}s")
    print(f"Expected values read exactly: {len(found)}/{len(EXPECTED)}")
    if missing:
        print(f"Not read exactly: {', '.join(missing)}")
    return 0 if not missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
