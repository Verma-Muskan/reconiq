"""Overall status, missing documents, missing values and general guarantees."""

import copy
import random
import subprocess
import sys
from pathlib import Path

import pytest

from app.domain.reconciliation import ENGINE_VERSION
from app.schemas.reconciliation import ReconciliationInput
from tests.factories import (
    INVOICE_ID,
    ORDER_ID,
    Payload,
    discrepancy_types,
    line,
    matched_case,
    run,
    statuses,
)

BACKEND_DIR = Path(__file__).resolve().parents[3]


def test_clean_documents_match() -> None:
    outcome = run(matched_case())
    assert outcome.status == "matched"
    assert outcome.discrepancies == []
    assert [row.status for row in outcome.line_comparison] == ["matched", "matched"]
    assert outcome.engine_version == ENGINE_VERSION


@pytest.mark.parametrize("document", ["invoice", "purchase_order", "goods_receipts"])
def test_each_missing_document_is_reported(document: str) -> None:
    payload = matched_case()
    payload[document] = [] if document == "goods_receipts" else None
    outcome = run(payload)
    assert outcome.status == "missing_document"
    missing = [item for item in outcome.discrepancies if item.type == "missing_document"]
    assert [item.severity for item in missing] == ["high"]


def test_no_documents_at_all() -> None:
    outcome = run({})
    assert outcome.status == "missing_document"
    assert len(outcome.discrepancies) == 3
    assert outcome.line_comparison == []


def test_available_documents_are_compared_when_the_po_is_missing() -> None:
    payload = matched_case()
    payload["purchase_order"] = None
    payload["goods_receipts"][0]["data"]["line_items"][0]["quantity"] = "60"
    outcome = run(payload)
    assert outcome.status == "mismatch"
    assert statuses(outcome, "line.quantity.invoice_vs_goods_receipt") == [
        "mismatch",
        "matched",
    ]
    assert {"missing_document", "quantity_mismatch"} <= set(discrepancy_types(outcome))


def test_missing_document_outranks_review_but_not_mismatch() -> None:
    payload = matched_case()
    payload["goods_receipts"] = []
    payload["invoice"]["data"]["invoice_date"] = None
    assert run(payload).status == "missing_document"


def _remove(payload: Payload, path: tuple) -> None:
    target = payload
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = [] if path[-1] == "line_items" else None


INV = ("invoice", "data")
PO = ("purchase_order", "data")
GRN = ("goods_receipts", 0, "data")

REQUIRED_VALUES = [
    [(*INV, "invoice_number")],
    [(*INV, "invoice_date")],
    [(*INV, "po_number")],
    [(*PO, "po_number")],
    [(*GRN, "po_number")],
    [(*GRN, "grn_number")],
    [(*INV, "total_amount")],
    [(*PO, "total_amount")],
    [(*INV, "subtotal")],
    [(*INV, "line_items")],
    [(*PO, "line_items")],
    [(*GRN, "line_items")],
    [(*INV, "line_items", 0, "quantity")],
    [(*PO, "line_items", 0, "quantity")],
    [(*GRN, "line_items", 0, "quantity")],
    [(*INV, "line_items", 0, "unit_price")],
    [(*PO, "line_items", 0, "unit_price")],
    [(*INV, "line_items", 0, "total_amount")],
    [(*PO, "line_items", 0, "total_amount")],
    [(*INV, "vendor_name"), (*INV, "vendor_gstin")],
]


@pytest.mark.parametrize("paths", REQUIRED_VALUES, ids=lambda paths: str(paths[0]))
def test_a_missing_value_never_counts_as_matched(paths: list[tuple]) -> None:
    payload = matched_case()
    for path in paths:
        _remove(payload, path)
    outcome = run(payload)
    assert outcome.status == "needs_review", [d.description for d in outcome.discrepancies]
    assert outcome.discrepancies
    # Nothing absent may be described as a mismatch or a duplicate.
    assert discrepancy_types(outcome) == ["missing_or_invalid_field"]


@pytest.mark.parametrize(
    "paths",
    [
        [(*INV, "po_number"), (*PO, "po_number"), (*GRN, "po_number")],
        [(*INV, "total_amount"), (*PO, "total_amount")],
        [
            (*INV, "line_items", 0, "quantity"),
            (*PO, "line_items", 0, "quantity"),
            (*GRN, "line_items", 0, "quantity"),
        ],
        [(*INV, "line_items", 0, "unit_price"), (*PO, "line_items", 0, "unit_price")],
    ],
    ids=["po_number", "total", "quantity", "unit_price"],
)
def test_values_missing_on_both_sides_do_not_match(paths: list[tuple]) -> None:
    payload = matched_case()
    for path in paths:
        _remove(payload, path)
    outcome = run(payload)
    assert outcome.status == "needs_review"


@pytest.mark.parametrize("document", ["invoice", "purchase_order", "goods_receipts"])
def test_document_without_lines_does_not_create_false_mismatches(document: str) -> None:
    payload = matched_case()
    target = payload[document]
    target = target[0] if document == "goods_receipts" else target
    target["data"]["line_items"] = []
    outcome = run(payload)
    assert outcome.status == "needs_review"
    assert "unmatched_line_item" not in discrepancy_types(outcome)


def test_every_discrepancy_is_explained_and_sourced() -> None:
    payload = matched_case()
    payload["invoice"]["data"]["vendor_gstin"] = "07ZZZZZ9999Z1Z9"
    payload["invoice"]["data"]["line_items"][0]["unit_price"] = "1180.00"
    payload["goods_receipts"][0]["data"]["line_items"][1]["quantity"] = "450"
    outcome = run(payload)
    for item in outcome.discrepancies:
        assert item.description
        assert item.suggested_action
        assert item.source_refs, item.rule_id
    severities = [item.severity for item in outcome.discrepancies]
    assert severities == sorted(severities, key=["high", "medium", "low"].index)


def test_evidence_is_carried_into_source_references() -> None:
    payload = matched_case()
    payload["invoice"]["data"]["line_items"][0]["unit_price"] = "1180.00"
    payload["invoice"]["evidence"] = [
        {
            "document_id": INVOICE_ID,
            "field": "line_items[1].unit_price",
            "page": 2,
            "method": "pdf_text",
            "raw_text": "1,180.00",
        }
    ]
    outcome = run(payload)
    price = next(d for d in outcome.discrepancies if d.type == "unit_price_mismatch")
    sources = {str(ref.document_id): ref for ref in price.source_refs}
    assert sources[INVOICE_ID].page == 2
    assert sources[INVOICE_ID].raw_text == "1,180.00"
    assert sources[ORDER_ID].page is None


def test_same_input_gives_same_output_and_is_not_modified() -> None:
    data = ReconciliationInput.model_validate(matched_case())
    before = data.model_dump()
    from app.domain.reconciliation import reconcile

    assert reconcile(data) == reconcile(data)
    assert data.model_dump() == before


def test_line_order_does_not_change_the_result() -> None:
    payload = matched_case()
    for document in (payload["invoice"], payload["goods_receipts"][0]):
        document["data"]["line_items"].reverse()
    assert run(payload).status == "matched"


@pytest.mark.parametrize("problem", ["document_id", "line_no"])
def test_ambiguous_input_is_rejected(problem: str) -> None:
    payload = matched_case()
    if problem == "document_id":
        payload["purchase_order"]["document_id"] = INVOICE_ID
    else:
        payload["invoice"]["data"]["line_items"][1]["line_no"] = 1
    with pytest.raises(ValueError):
        ReconciliationInput.model_validate(payload)


def _random_payload(rng: random.Random) -> Payload:
    payload = matched_case()
    codes = [None, "BRK-01", "BLT-08", "NUT-02"]
    names = [None, "Steel Bracket", "Hex Bolt M8", "Hex Bolt M10", "Washer"]
    values = [None, "0", "1", "100", "-5", "999.99"]
    documents = [payload["invoice"], payload["purchase_order"], payload["goods_receipts"][0]]
    for document in documents:
        data = document["data"]
        data["line_items"] = [
            line(
                number,
                rng.choice(codes),
                rng.choice(names),
                rng.choice(values),
                rng.choice(values),
                rng.choice([None, "pcs", "box"]),
            )
            for number in range(1, rng.randint(1, 6))
        ]
        for key in list(data):
            if key != "line_items" and rng.random() < 0.15:
                data[key] = None
    overrides = []
    for document in documents:
        for item in document["data"]["line_items"]:
            if rng.random() < 0.2:
                overrides.append(
                    {
                        "document_id": document["document_id"],
                        "line_no": item["line_no"],
                        "po_line_no": rng.choice([None, 1, 2, 9]),
                    }
                )
    payload["line_overrides"] = overrides
    if rng.random() < 0.3:
        payload["purchase_order"] = None
    if rng.random() < 0.2:
        payload["invoice"] = None
    return payload


def test_random_inputs_keep_the_guarantees() -> None:
    rng = random.Random(20261201)
    for _ in range(1500):
        payload = _random_payload(rng)
        outcome = run(copy.deepcopy(payload))
        blocking = [c for c in outcome.checks if not c.informational and c.status != "matched"]
        assert len(blocking) == len(outcome.discrepancies)
        if outcome.status == "matched":
            assert blocking == []
        # Every line of every document appears in exactly one comparison row.
        listed = sorted(
            (str(ref.document_id), ref.line_no)
            for row in outcome.line_comparison
            for side in (row.purchase_order, row.invoice, row.goods_receipt)
            if side
            for ref in side.lines
        )
        documents = [payload["invoice"], payload["purchase_order"], *payload["goods_receipts"]]
        supplied = sorted(
            (document["document_id"], item["line_no"])
            for document in documents
            if document
            for item in document["data"]["line_items"]
        )
        assert listed == supplied


def test_engine_does_not_load_web_or_database_code() -> None:
    script = (
        "import sys, app.domain.reconciliation\n"
        "banned = {'fastapi', 'sqlalchemy', 'psycopg', 'httpx2', 'alembic'}\n"
        "loaded = banned & {name.split('.')[0] for name in sys.modules}\n"
        "loaded |= {name for name in sys.modules if name.startswith('app.models')}\n"
        "assert not loaded, loaded\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script], cwd=BACKEND_DIR, capture_output=True, text=True
    )
    assert completed.returncode == 0, completed.stderr
