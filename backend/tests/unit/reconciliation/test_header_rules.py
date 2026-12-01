"""Vendor, PO number, currency, GSTIN and GRN identity."""

import pytest

from tests.factories import (
    GRN2_ID,
    discrepancy_types,
    matched_case,
    receipt,
    received_lines,
    run,
    statuses,
)

VENDOR_RULE = "vendor.invoice_vs_purchase_order"
GRN_VENDOR_RULE = "vendor.goods_receipt_vs_purchase_order"


def without_gstin() -> dict:
    payload = matched_case()
    for name in ("invoice", "purchase_order"):
        payload[name]["data"]["vendor_gstin"] = None
    return payload


@pytest.mark.parametrize(
    ("invoice_name", "check", "overall"),
    [
        ("SHARMA TRADERS PRIVATE LIMITED", "matched", "matched"),
        ("Sharma Traders", "needs_review", "needs_review"),
        ("Sharma Trader Pvt Ltd", "needs_review", "needs_review"),
        ("Gupta Hardware Stores", "mismatch", "mismatch"),
    ],
)
def test_vendor_by_name(invoice_name: str, check: str, overall: str) -> None:
    payload = without_gstin()
    payload["invoice"]["data"]["vendor_name"] = invoice_name
    outcome = run(payload)
    assert statuses(outcome, VENDOR_RULE) == [check]
    assert outcome.status == overall


def test_different_gstin_is_a_mismatch_even_with_the_same_name() -> None:
    payload = matched_case()
    payload["invoice"]["data"]["vendor_gstin"] = "07ABCDE1234F1Z5"
    outcome = run(payload)
    assert outcome.status == "mismatch"
    item = next(d for d in outcome.discrepancies if d.type == "vendor_mismatch")
    assert (item.severity, item.field) == ("high", "vendor_gstin")


def test_same_gstin_with_a_different_name_needs_review() -> None:
    payload = matched_case()
    payload["invoice"]["data"]["vendor_name"] = "Gupta Hardware Stores"
    assert statuses(run(payload), VENDOR_RULE) == ["needs_review"]


@pytest.mark.parametrize(("invoice_id", "check"), [("v-17", "matched"), ("V-99", "mismatch")])
def test_vendor_id_is_used_when_gstin_is_absent(invoice_id: str, check: str) -> None:
    payload = without_gstin()
    payload["purchase_order"]["data"]["vendor_id"] = "V-17"
    payload["invoice"]["data"]["vendor_id"] = invoice_id
    assert statuses(run(payload), VENDOR_RULE) == [check]


def test_vendor_missing_on_a_grn_is_only_informational() -> None:
    payload = matched_case()
    payload["goods_receipts"][0]["data"]["vendor_name"] = None
    outcome = run(payload)
    assert outcome.status == "matched"
    assert statuses(outcome, GRN_VENDOR_RULE) == ["missing"]


def test_wrong_vendor_on_a_grn_is_a_mismatch() -> None:
    payload = matched_case()
    payload["goods_receipts"][0]["data"]["vendor_name"] = "Gupta Hardware Stores"
    assert run(payload).status == "mismatch"


@pytest.mark.parametrize("document", ["invoice", "grn"])
def test_wrong_po_number(document: str) -> None:
    payload = matched_case()
    target = payload["invoice"] if document == "invoice" else payload["goods_receipts"][0]
    target["data"]["po_number"] = "PO-2002"
    outcome = run(payload)
    assert outcome.status == "mismatch"
    assert discrepancy_types(outcome) == ["po_number_mismatch"]


def test_po_number_formatting_differences_match() -> None:
    payload = matched_case()
    payload["invoice"]["data"]["po_number"] = "po 1001"
    assert run(payload).status == "matched"


def test_currency_mismatch() -> None:
    payload = matched_case()
    payload["invoice"]["data"]["currency"] = "USD"
    outcome = run(payload)
    assert outcome.status == "mismatch"
    assert discrepancy_types(outcome) == ["currency_mismatch"]


@pytest.mark.parametrize("missing", [["invoice"], ["invoice", "purchase_order"]])
def test_unstated_currency_is_assumed_inr_and_shown(missing: list[str]) -> None:
    payload = matched_case()
    for name in missing:
        payload[name]["data"]["currency"] = None
    outcome = run(payload)
    assert outcome.status == "matched"
    check = next(c for c in outcome.checks if c.field == "currency")
    assert check.informational
    assert "INR (assumed)" in (check.expected, check.actual)


def test_foreign_currency_against_an_assumption_needs_review() -> None:
    payload = matched_case()
    payload["invoice"]["data"]["currency"] = "USD"
    payload["purchase_order"]["data"]["currency"] = None
    assert run(payload).status == "needs_review"


def test_malformed_gstin_needs_review() -> None:
    payload = matched_case()
    for name in ("invoice", "purchase_order"):
        payload[name]["data"]["buyer_gstin"] = "NOT-A-GSTIN"
    outcome = run(payload)
    assert outcome.status == "needs_review"
    assert statuses(outcome, "validity.gstin_format") == ["needs_review"] * 2


def test_buyer_gstin_mismatch() -> None:
    payload = matched_case()
    payload["invoice"]["data"]["buyer_gstin"] = "07PQRSX5678L1Z2"
    outcome = run(payload)
    assert outcome.status == "mismatch"
    assert statuses(outcome, "buyer.gstin") == ["mismatch"]


def test_negative_values_need_a_person() -> None:
    payload = matched_case()
    payload["goods_receipts"][0]["data"]["line_items"][0]["quantity"] = "-1"
    assert statuses(run(payload), "validity.negative_value") == ["needs_review"]


def test_repeated_grn_number_is_flagged() -> None:
    payload = matched_case()
    payload["goods_receipts"].append(receipt(GRN2_ID, "grn 301", received_lines()))
    outcome = run(payload)
    assert statuses(outcome, "grn.duplicate_number") == ["needs_review"]
    # Counting the delivery twice also shows up as over-receipt.
    assert outcome.status == "mismatch"
