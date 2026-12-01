"""Header arithmetic, GST breakdown and invoice against PO amounts."""

import pytest

from tests.factories import discrepancy_types, line, matched_case, run, set_lines, statuses

TOTAL_RULE = "amount.total_amount"


def invoice_data(payload: dict) -> dict:
    return payload["invoice"]["data"]


@pytest.mark.parametrize(
    ("total", "check"),
    [("120951.00", "matched"), ("120949.00", "matched"), ("120951.01", "mismatch")],
)
def test_total_tolerance_is_one_rupee(total: str, check: str) -> None:
    payload = matched_case()
    invoice_data(payload)["total_amount"] = total
    outcome = run(payload)
    assert statuses(outcome, TOTAL_RULE) == [check]
    assert statuses(outcome, "invoice.total_arithmetic") == [check]


def test_custom_tolerance() -> None:
    payload = matched_case()
    invoice_data(payload)["total_amount"] = "121000.00"
    payload["tolerances"] = {"total_abs": "50"}
    assert run(payload).status == "matched"


def test_round_off_explains_a_rounded_total() -> None:
    payload = matched_case()
    payload["tolerances"] = {"total_abs": "0.01"}
    for name in ("invoice", "purchase_order"):
        payload[name]["data"].update(round_off="0.40", total_amount="120950.40")
    assert run(payload).status == "matched"


def test_large_round_off_cannot_hide_a_charge() -> None:
    payload = matched_case()
    invoice_data(payload).update(round_off="500.00", total_amount="121450.00")
    outcome = run(payload)
    assert statuses(outcome, "invoice.round_off") == ["needs_review"]
    assert outcome.status == "mismatch"


def test_subtotal_must_equal_the_lines() -> None:
    payload = matched_case()
    invoice_data(payload).update(subtotal="103500.00", total_amount="121950.00")
    outcome = run(payload)
    assert statuses(outcome, "invoice.subtotal_arithmetic") == ["mismatch"]
    assert "invoice_amount_mismatch" in discrepancy_types(outcome)


def test_line_total_must_equal_quantity_times_price() -> None:
    payload = matched_case()
    invoice_data(payload)["line_items"][0]["total_amount"] = "100500.00"
    assert statuses(run(payload), "line.arithmetic.invoice") == ["mismatch", "matched"]


@pytest.mark.parametrize(
    ("changes", "rule"),
    [
        ({"cgst": "9225.00", "sgst": "9000.00", "tax": "18225.00"}, "invoice.cgst_sgst"),
        ({"igst": "100.00"}, "invoice.gst_type"),
        ({"cgst": "9000.00", "sgst": "9000.00"}, "invoice.tax_breakdown"),
    ],
)
def test_gst_errors(changes: dict, rule: str) -> None:
    payload = matched_case()
    invoice_data(payload).update(changes)
    outcome = run(payload)
    assert statuses(outcome, rule) == ["mismatch"]
    assert "tax_mismatch" in discrepancy_types(outcome)


def test_only_one_of_cgst_and_sgst() -> None:
    payload = matched_case()
    invoice_data(payload)["sgst"] = None
    assert statuses(run(payload), "invoice.cgst_sgst") == ["missing"]


def test_igst_only_invoice_is_valid() -> None:
    payload = matched_case()
    for name in ("invoice", "purchase_order"):
        payload[name]["data"].update(cgst=None, sgst=None, igst="18450.00")
    assert run(payload).status == "matched"


def test_tax_can_come_from_the_components_alone() -> None:
    payload = matched_case()
    invoice_data(payload)["tax"] = None
    assert run(payload).status == "matched"


def test_billing_more_than_ordered_is_a_high_severity_mismatch() -> None:
    payload = matched_case()
    set_lines(payload, "invoice", [line(1, "BRK-01", "Steel Bracket", "100", "1100.00"),
                                   line(2, "BLT-08", "Hex Bolt M8", "500", "5.00")])  # fmt: skip
    outcome = run(payload)
    over = [d for d in outcome.discrepancies if d.rule_id == TOTAL_RULE]
    assert [(d.severity, d.expected_value, d.actual_value) for d in over] == [
        ("high", "120950.00", "132750.00")
    ]


def test_billing_less_than_ordered_needs_review() -> None:
    payload = matched_case()
    set_lines(payload, "invoice", [line(1, "BRK-01", "Steel Bracket", "50", "1000.00"),
                                   line(2, "BLT-08", "Hex Bolt M8", "500", "5.00")])  # fmt: skip
    outcome = run(payload)
    assert statuses(outcome, TOTAL_RULE) == ["needs_review"]
    assert outcome.status == "needs_review"


def po_without_tax(payload: dict) -> dict:
    data = payload["purchase_order"]["data"]
    data.update(subtotal=None, tax=None, cgst=None, sgst=None, total_amount="102500.00")
    return payload


def test_po_total_without_tax_information_needs_review() -> None:
    outcome = run(po_without_tax(matched_case()))
    assert statuses(outcome, TOTAL_RULE) == ["needs_review"]
    assert outcome.status == "needs_review"


def test_over_billing_before_tax_is_a_mismatch_even_if_po_tax_is_unknown() -> None:
    payload = po_without_tax(matched_case())
    set_lines(payload, "invoice", [line(1, "BRK-01", "Steel Bracket", "100", "1100.00"),
                                   line(2, "BLT-08", "Hex Bolt M8", "500", "5.00")])  # fmt: skip
    assert statuses(run(payload), TOTAL_RULE) == ["mismatch"]


def test_subtotals_are_compared_when_the_po_states_one() -> None:
    payload = matched_case()
    payload["purchase_order"]["data"].update(
        tax=None, cgst=None, sgst=None, total_amount="102500.00"
    )
    assert statuses(run(payload), "amount.subtotal") == ["matched"]
