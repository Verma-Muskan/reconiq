"""Measures classification and extraction accuracy against known values.

    .venv\\Scripts\\python.exe evaluation\\metrics.py --layouts classic boxed
    .venv\\Scripts\\python.exe evaluation\\metrics.py --write

Rules only: no language model is used. Results describe these synthetic documents and
overstate what to expect from real ones.
"""

import argparse
import json
import platform
import sys
import time
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import get_settings  # noqa: E402
from app.domain.enums import DocumentType  # noqa: E402
from app.domain.reconciliation import normalize  # noqa: E402
from app.extraction.classifier import classify  # noqa: E402
from app.extraction.errors import DocumentError  # noqa: E402
from app.extraction.extractor import SCHEMAS, extract  # noqa: E402
from app.extraction.ocr import PaddleOcrEngine  # noqa: E402
from app.extraction.text_source import PDF, read_document  # noqa: E402

TRUTH_DIR = ROOT / "evaluation" / "ground_truth"
RESULT_DIR = ROOT / "evaluation" / "results"
LAYOUTS = ["classic", "boxed", "heldout", "scanned"]
IDENTIFIERS = {"invoice_number", "po_number", "grn_number", "vendor_id", "vendor_gstin",
               "buyer_gstin", "item_code", "hsn_sac"}  # fmt: skip
LINE_FIELDS = ["item_code", "description", "hsn_sac", "quantity", "unit", "unit_price",
               "total_amount"]  # fmt: skip


def comparable(name: str, value: object) -> object:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, date):
        return value
    if name in IDENTIFIERS:
        return normalize.identifier(str(value))
    if name == "unit":
        return normalize.unit(str(value))
    if name == "vendor_name":
        return normalize.vendor_name(str(value))
    return normalize.description(str(value))


class Tally:
    def __init__(self) -> None:
        self.documents = 0
        self.classified = 0
        self.failed = 0
        self.fields = 0
        self.correct = 0
        self.absent = 0
        self.spurious = 0
        self.truth_lines = 0
        self.found_lines = 0
        self.exact_lines = 0
        self.seconds: list[float] = []
        self.errors: dict[str, int] = defaultdict(int)


def evaluate_document(truth: dict, ocr, settings, tally: Tally) -> None:
    doc_type = DocumentType(truth["document_type"])
    expected = SCHEMAS[doc_type].model_validate(truth["data"])
    tally.documents += 1
    start = time.perf_counter()
    try:
        text = read_document(
            ROOT / truth["file"],
            PDF,
            ocr=ocr,
            dpi=settings.ocr_dpi,
            max_pages=settings.max_pages_per_document,
        )
        tally.classified += classify(text) is doc_type
        # Extraction is measured with the correct type, separately from classification.
        actual = extract(text, doc_type, uuid4()).data
    except DocumentError as error:
        tally.failed += 1
        tally.errors[f"document failed: {error}"] += 1
        actual = SCHEMAS[doc_type]()
    tally.seconds.append(time.perf_counter() - start)

    for name in type(expected).model_fields:
        if name == "line_items":
            continue
        want = comparable(name, getattr(expected, name))
        got = comparable(name, getattr(actual, name))
        if want is None:
            tally.absent += 1
            if got is not None:
                tally.spurious += 1
                tally.errors[f"{doc_type.value}.{name} (invented)"] += 1
        else:
            tally.fields += 1
            if want == got:
                tally.correct += 1
            else:
                tally.errors[f"{doc_type.value}.{name}"] += 1

    def key(line) -> tuple:
        return tuple(comparable(name, getattr(line, name)) for name in LINE_FIELDS)

    remaining = [key(line) for line in actual.line_items]
    tally.truth_lines += len(expected.line_items)
    tally.found_lines += len(remaining)
    for line in expected.line_items:
        wanted = key(line)
        if wanted in remaining:
            remaining.remove(wanted)
            tally.exact_lines += 1
        else:
            tally.errors[f"{doc_type.value}.line"] += 1


def percent(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}% ({part}/{whole})" if whole else "n/a"


def report(tallies: dict[str, Tally]) -> str:
    lines = [
        "| Layout | Documents | Classification | Header fields | Invented values "
        "| Line recall | Line precision | Median seconds |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for layout, t in tallies.items():
        ordered = sorted(t.seconds)
        lines.append(
            f"| {layout} | {t.documents} | {percent(t.classified, t.documents)} "
            f"| {percent(t.correct, t.fields)} | {t.spurious}/{t.absent} "
            f"| {percent(t.exact_lines, t.truth_lines)} "
            f"| {percent(t.exact_lines, t.found_lines)} "
            f"| {ordered[len(ordered) // 2]:.2f} |"
        )
    lines += ["", "A line counts as correct only if all of its fields are correct.", ""]
    for layout, t in tallies.items():
        if t.errors:
            lines.append(f"**{layout} errors** (count of documents or lines):")
            lines += [
                f"- {name}: {count}"
                for name, count in sorted(t.errors.items(), key=lambda item: -item[1])
            ]
            lines.append("")
    return "\n".join(lines)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--layouts", nargs="+", choices=LAYOUTS, default=LAYOUTS)
    parser.add_argument("--write", action="store_true", help="save to evaluation/results")
    options = parser.parse_args()

    settings = get_settings()
    ocr = PaddleOcrEngine(
        settings.ocr_detection_model,
        settings.ocr_recognition_model,
        settings.ocr_cache_dir,
        settings.ocr_detection_max_side,
    )
    records = [
        json.loads(path.read_text(encoding="utf-8")) for path in sorted(TRUTH_DIR.glob("*.json"))
    ]
    if not records:
        print("No data. Run evaluation/generate_data.py first.", file=sys.stderr)
        return 2
    tallies: dict[str, Tally] = {}
    for layout in options.layouts:
        tally = tallies[layout] = Tally()
        for record in records:
            if record["layout"] == layout:
                evaluate_document(record, ocr, settings, tally)
        print(f"{layout}: done", file=sys.stderr, flush=True)

    table = report(tallies)
    print(table)
    if options.write:
        header = (
            "# Extraction results\n\n"
            f"Measured on {date.today().isoformat()} on synthetic documents from "
            "`generate_data.py`, with rules only (no language model).\n\n"
            "`classic` and `boxed` were used to develop the rules, so their scores show only "
            "that the rules handle them. `heldout` was not used for tuning, though the same "
            "author wrote it. `scanned` is `classic` rendered as images and read with OCR. "
            "Real documents will score lower.\n\n"
            f"Machine: {platform.system()} {platform.release()}, {platform.processor()}. "
            f"OCR models: {settings.ocr_detection_model}, {settings.ocr_recognition_model}.\n\n"
        )
        RESULT_DIR.mkdir(parents=True, exist_ok=True)
        (RESULT_DIR / "extraction.md").write_text(header + table + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
