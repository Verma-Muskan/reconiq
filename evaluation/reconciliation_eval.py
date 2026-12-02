"""Measures reconciliation: false positives, false negatives and processing time.

    .venv\\Scripts\\python.exe evaluation\\reconciliation_eval.py
    .venv\\Scripts\\python.exe evaluation\\reconciliation_eval.py --write

Two parts, both with rules only (no language model):

1. Engine on known data. Each of the 27 sets in `ground_truth/` is reconciled as it is (it must
   come out Matched) and again after one defect is injected (it must not come out Matched).
2. End to end on the generated PDFs: extraction, then the engine. Clean sets must be Matched or
   Needs Review; sets made from mismatched documents must not be Matched.

The sets are synthetic and written by the same author as the engine, so the results show that
the rules do what was intended, not how real documents will behave.
"""

import argparse
import copy
import json
import platform
import statistics
import sys
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.domain.enums import DocumentType  # noqa: E402
from app.domain.reconciliation import reconcile  # noqa: E402
from app.extraction.errors import DocumentError  # noqa: E402
from app.extraction.extractor import extract  # noqa: E402
from app.extraction.text_source import PDF, read_document  # noqa: E402
from app.schemas.reconciliation import ReconciliationInput  # noqa: E402

TRUTH_DIR = ROOT / "evaluation" / "ground_truth"
RESULT_DIR = ROOT / "evaluation" / "results"
KINDS = ("invoice", "purchase_order", "goods_receipt")
Sets = dict[str, dict[str, dict]]


def load_sets() -> Sets:
    """{set name: {kind: record}} where a record has "data", "layout" and "file"."""
    sets: Sets = defaultdict(dict)
    for path in sorted(TRUTH_DIR.glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        name = path.stem.rsplit("_", 2)[0] if path.stem.endswith("receipt") else None
        for kind in KINDS:
            if path.stem.endswith(kind):
                name = path.stem[: -len(kind) - 1]
        sets[name][record["document_type"]] = record
    return dict(sets)


def build(data: dict[str, dict], previous: list[dict] | None = None) -> ReconciliationInput:
    def document(kind: str) -> dict:
        return {"document_id": str(uuid4()), "data": data[kind]}

    content: dict = {"previous_invoices": previous or []}
    if "invoice" in data:
        content["invoice"] = document("invoice")
    if "purchase_order" in data:
        content["purchase_order"] = document("purchase_order")
    if "goods_receipt" in data:
        content["goods_receipts"] = [document("goods_receipt")]
    return ReconciliationInput.model_validate(content)


# --- Defects, each a change a clerk would want to be warned about ------------------------


@dataclass
class Defect:
    name: str
    expected_types: set[str]
    apply: Callable[[dict], dict | None]
    # The statuses that count as a correct reaction.
    accepted: set[str] = field(default_factory=lambda: {"mismatch"})


def _money(value: str | None, delta: str) -> str:
    return str(Decimal(value or "0") + Decimal(delta))


def unit_price_up(data: dict) -> None:
    line = data["invoice"]["line_items"][0]
    line["unit_price"] = _money(line["unit_price"], "5.00")


def billed_more_than_ordered(data: dict) -> None:
    line = data["invoice"]["line_items"][0]
    line["quantity"] = str(Decimal(line["quantity"]) + 10)


def received_less_than_billed(data: dict) -> None:
    line = data["goods_receipt"]["line_items"][0]
    line["quantity"] = str(max(Decimal(line["quantity"]) - 10, Decimal(0)))


def total_changed(data: dict) -> None:
    data["invoice"]["total_amount"] = _money(data["invoice"]["total_amount"], "500.00")


def vendor_changed(data: dict) -> None:
    data["invoice"]["vendor_name"] = "Unrelated Trading Company"
    data["invoice"]["vendor_gstin"] = "07AAAAA0000A1Z5"


def po_number_changed(data: dict) -> None:
    data["invoice"]["po_number"] = "PO-9999"


def currency_changed(data: dict) -> None:
    data["invoice"]["currency"] = "USD"


def item_not_ordered(data: dict) -> None:
    lines = data["invoice"]["line_items"]
    lines.append(
        {
            "line_no": max(line["line_no"] for line in lines) + 1,
            "item_code": "ZZZ-99",
            "description": "Unordered Special Part",
            "quantity": "1",
            "unit": "pcs",
            "unit_price": "100.00",
            "total_amount": "100.00",
        }
    )


def total_within_tolerance(data: dict) -> None:
    data["invoice"]["total_amount"] = _money(data["invoice"]["total_amount"], "1.00")


def total_just_outside_tolerance(data: dict) -> None:
    data["invoice"]["total_amount"] = _money(data["invoice"]["total_amount"], "1.01")


def total_missing(data: dict) -> None:
    data["invoice"]["total_amount"] = None


def goods_receipt_missing(data: dict) -> None:
    del data["goods_receipt"]


def duplicate_invoice(data: dict) -> dict:
    invoice = data["invoice"]
    return {
        "batch_reference": "RQ-EARLIER",
        "document_id": str(uuid4()),
        "vendor_name": invoice["vendor_name"],
        "vendor_gstin": invoice["vendor_gstin"],
        "invoice_number": invoice["invoice_number"],
        "invoice_date": invoice["invoice_date"],
        "total_amount": invoice["total_amount"],
    }


DEFECTS = [
    Defect("unit price higher on invoice", {"unit_price_mismatch"}, unit_price_up),
    Defect("billed more than ordered", {"quantity_mismatch"}, billed_more_than_ordered),
    Defect("received less than billed", {"quantity_mismatch"}, received_less_than_billed),
    Defect("invoice total changed", {"invoice_amount_mismatch"}, total_changed),
    Defect(
        "invoice total +1.01 (just outside the 1.00 tolerance)",
        {"invoice_amount_mismatch"},
        total_just_outside_tolerance,
    ),
    Defect(
        "invoice total +1.00 (inside tolerance, should NOT be flagged)",
        set(),
        total_within_tolerance,
        {"matched"},
    ),
    Defect("different vendor", {"vendor_mismatch"}, vendor_changed),
    Defect("wrong PO number", {"po_number_mismatch"}, po_number_changed),
    Defect("wrong currency", {"currency_mismatch"}, currency_changed),
    Defect("item that was not ordered", {"unmatched_line_item"}, item_not_ordered),
    Defect("invoice total missing", {"missing_or_invalid_field"}, total_missing, {"needs_review"}),
    Defect(
        "goods receipt missing", {"missing_document"}, goods_receipt_missing, {"missing_document"}
    ),
    Defect("duplicate invoice", {"duplicate_invoice"}, duplicate_invoice),
]


@dataclass
class Tally:
    total: int = 0
    detected: int = 0
    right_type: int = 0
    # How the cases that were not detected came out, for a clear picture of the misses.
    outcomes: dict[str, int] = field(default_factory=lambda: defaultdict(int))


def engine_part(sets: Sets) -> tuple[dict[str, int], dict[str, Tally], list[float]]:
    clean: dict[str, int] = defaultdict(int)
    defects = {defect.name: Tally() for defect in DEFECTS}
    seconds: list[float] = []
    for data in sets.values():
        original = {kind: record["data"] for kind, record in data.items()}
        start = time.perf_counter()
        outcome = reconcile(build(original))
        seconds.append(time.perf_counter() - start)
        clean[outcome.status.value] += 1
        for defect in DEFECTS:
            changed = copy.deepcopy(original)
            extra = defect.apply(changed)
            previous = [extra] if extra else None
            result = reconcile(build(changed, previous))
            tally = defects[defect.name]
            tally.total += 1
            tally.detected += result.status.value in defect.accepted
            types = {item.type.value for item in result.discrepancies}
            tally.right_type += bool(types & defect.expected_types) or not defect.expected_types
            if result.status.value not in defect.accepted:
                tally.outcomes[result.status.value] += 1
    return clean, defects, seconds


# --- End to end ---------------------------------------------------------------------------


def extracted(record: dict, settings) -> dict:
    text = read_document(
        ROOT / record["file"],
        PDF,
        ocr=None,
        dpi=settings.ocr_dpi,
        max_pages=settings.max_pages_per_document,
    )
    return extract(text, DocumentType(record["document_type"]), uuid4())


def end_to_end_input(parts: dict[str, object]) -> ReconciliationInput:
    def document(kind: str) -> dict:
        found = parts[kind]
        return {"document_id": uuid4(), "data": found.data, "evidence": found.evidence}

    return ReconciliationInput.model_validate(
        {
            "invoice": document("invoice"),
            "purchase_order": document("purchase_order"),
            "goods_receipts": [document("goods_receipt")],
        }
    )


def end_to_end_part(sets: Sets) -> dict[str, dict]:
    from app.core.config import get_settings

    settings = get_settings()
    layouts: dict[str, list[str]] = defaultdict(list)
    for name, data in sets.items():
        layout = data["invoice"]["layout"]
        if layout != "scanned":  # Scans need OCR, which takes about half a minute per page.
            layouts[layout].append(name)
    report: dict[str, dict] = {}
    for layout, names in layouts.items():
        clean: dict[str, int] = defaultdict(int)
        crossed: dict[str, int] = defaultdict(int)
        seconds: list[float] = []
        failed = 0
        for index, name in enumerate(names):
            try:
                start = time.perf_counter()
                own = {kind: extracted(record, settings) for kind, record in sets[name].items()}
                result = reconcile(end_to_end_input(own))
                seconds.append(time.perf_counter() - start)
                clean[result.status.value] += 1
                # The same invoice against another set's order and receipt: never a match.
                other = sets[names[(index + 1) % len(names)]]
                parts = {
                    "invoice": own["invoice"],
                    "purchase_order": extracted(other["purchase_order"], settings),
                    "goods_receipt": extracted(other["goods_receipt"], settings),
                }
                crossed[reconcile(end_to_end_input(parts)).status.value] += 1
            except DocumentError:
                failed += 1
        report[layout] = {
            "sets": len(names),
            "clean": dict(clean),
            "crossed": dict(crossed),
            "failed": failed,
            "median_seconds": statistics.median(seconds) if seconds else None,
        }
    return report


# --- Report -------------------------------------------------------------------------------


def percent(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}% ({part}/{whole})" if whole else "n/a"


def render(clean, defects, seconds, end_to_end) -> str:
    sets = sum(clean.values())
    lines = [
        "## Part 1: the engine on known data",
        "",
        f"{sets} clean sets, each also reconciled once per defect below.",
        "",
        "**Clean sets** (every one should be Matched): "
        + ", ".join(f"{count} {name.replace('_', ' ')}" for name, count in sorted(clean.items())),
        f"False positive rate: {percent(sets - clean.get('matched', 0), sets)}.",
        "",
        "| Defect injected | Correct reaction | Expected type present | Wrong reaction |",
        "|---|---|---|---|",
    ]
    detected = total = 0
    for name, tally in defects.items():
        detected += tally.detected
        total += tally.total
        missed = ", ".join(f"{c} {n.replace('_', ' ')}" for n, c in tally.outcomes.items()) or "-"
        lines.append(
            f"| {name} | {percent(tally.detected, tally.total)} "
            f"| {percent(tally.right_type, tally.total)} | {missed} |"
        )
    lines += [
        "",
        f"Wrong reactions overall: {percent(total - detected, total)}. A defect that should be "
        "flagged and was not is a false negative; a within-tolerance change that was flagged is "
        "a false positive.",
        f"Median engine time per reconciliation: {statistics.median(seconds) * 1000:.1f} ms.",
        "",
        "## Part 2: end to end on the PDFs (extraction, then the engine)",
        "",
        "| Layout | Sets | Own documents | Invoice against another set's order and receipt "
        "| Failed to read | Median seconds per set |",
        "|---|---|---|---|---|---|",
    ]
    for layout, item in end_to_end.items():
        own = ", ".join(f"{c} {n.replace('_', ' ')}" for n, c in sorted(item["clean"].items()))
        crossed = ", ".join(
            f"{c} {n.replace('_', ' ')}" for n, c in sorted(item["crossed"].items())
        )
        median = item["median_seconds"] or 0.0
        lines.append(
            f"| {layout} | {item['sets']} | {own or '-'} | {crossed or '-'} | {item['failed']} "
            f"| {median:.2f} |"
        )
    lines += [
        "",
        "## What these numbers do not show",
        "",
        "- The defects are blunt and were injected by the author of the engine. Perfect scores "
        "here mean the rules behave as designed, not that real discrepancies will be caught.",
        "- Not covered: subtle real-world variation, OCR errors feeding the engine (scanned "
        "sets were not reconciled end to end), wrong GST rates (not checked by design), "
        "cumulative billing across invoices, and several goods receipts per batch.",
        "- `heldout` sets come out as Needs Review, not Matched, because extraction misses some "
        "header fields there (see `extraction.md`). That is the intended cautious behaviour, "
        "but it is a cost: a person must review them.",
        "- The investigation agent is not measured here. See `agent.md`.",
    ]
    return "\n".join(lines)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="save to evaluation/results")
    options = parser.parse_args()
    sets = load_sets()
    if not sets:
        print("No data. Run evaluation/generate_data.py first.", file=sys.stderr)
        return 2
    clean, defects, seconds = engine_part(sets)
    print("engine part done", file=sys.stderr, flush=True)
    end_to_end = end_to_end_part(sets)
    body = render(clean, defects, seconds, end_to_end)
    print(body)
    if options.write:
        header = (
            "# Reconciliation results\n\n"
            f"Measured on {date.today().isoformat()} with `evaluation/reconciliation_eval.py`, "
            "rules only (no language model), on synthetic documents. "
            "Machine: "
            f"{platform.system()} {platform.release()}, {platform.processor()}.\n\n"
            "These documents and the engine were written by the same author, so the numbers "
            "show that the rules do what was intended. They do not predict accuracy on real "
            "documents.\n\n"
        )
        RESULT_DIR.mkdir(exist_ok=True)
        (RESULT_DIR / "reconciliation.md").write_text(header + body + "\n", encoding="utf-8")
        print(f"Saved {RESULT_DIR / 'reconciliation.md'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
