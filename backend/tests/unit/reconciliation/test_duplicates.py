import pytest

from tests.factories import (
    INVOICE_ID,
    OTHER_ID,
    VENDOR,
    VENDOR_GSTIN,
    matched_case,
    run,
    statuses,
)

RULE = "duplicate.invoice"


def earlier(**changes: object) -> dict:
    return {
        "batch_reference": "RQ-OLD-1",
        "document_id": OTHER_ID,
        "vendor_name": VENDOR,
        "vendor_gstin": VENDOR_GSTIN,
        "invoice_number": "INV-501",
        "invoice_date": "2026-11-10",
        "total_amount": "120950.00",
        **changes,
    }


def check(previous: dict, payload: dict | None = None):
    payload = payload or matched_case()
    payload["previous_invoices"] = [previous]
    return run(payload)


@pytest.mark.parametrize("number", ["INV-501", "inv 501", "INV/501"])
def test_same_vendor_and_number_is_a_duplicate(number: str) -> None:
    outcome = check(earlier(invoice_number=number, total_amount="1.00"))
    assert outcome.status == "mismatch"
    item = next(d for d in outcome.discrepancies if d.type == "duplicate_invoice")
    assert item.severity == "high"
    assert "RQ-OLD-1" in item.description


def test_identical_file_is_a_duplicate() -> None:
    payload = matched_case()
    payload["invoice"]["file_sha256"] = "abc"
    outcome = check(earlier(invoice_number="X", vendor_gstin=None, file_sha256="abc"), payload)
    assert statuses(outcome, RULE) == ["mismatch"]


def test_same_vendor_date_and_amount_with_another_number_needs_review() -> None:
    outcome = check(earlier(invoice_number="INV-502"))
    assert statuses(outcome, RULE) == ["needs_review"]
    assert outcome.status == "needs_review"


@pytest.mark.parametrize(
    "previous",
    [
        earlier(vendor_gstin="07ZZZZZ9999Z1Z9"),
        earlier(invoice_number="INV-502", total_amount="10.00"),
        earlier(invoice_number="INV-502", invoice_date="2026-10-10"),
        earlier(document_id=INVOICE_ID),
    ],
    ids=["other_vendor", "other_amount", "other_date", "itself"],
)
def test_not_a_duplicate(previous: dict) -> None:
    outcome = check(previous)
    assert statuses(outcome, RULE) == ["matched"]
    assert outcome.status == "matched"


def test_same_number_with_unknown_vendor_needs_review() -> None:
    outcome = check(earlier(vendor_gstin=None, vendor_name=None))
    assert statuses(outcome, RULE) == ["needs_review"]


def test_check_is_reported_as_incomplete_without_an_invoice_number() -> None:
    payload = matched_case()
    payload["invoice"]["data"]["invoice_number"] = None
    assert statuses(run(payload), RULE) == ["missing"]
