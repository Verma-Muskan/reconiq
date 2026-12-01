"""Line pairing, quantities, prices and partial or split deliveries."""

import pytest

from tests.factories import (
    GRN2_ID,
    GRN_ID,
    INVOICE_ID,
    discrepancy_types,
    line,
    matched_case,
    receipt,
    run,
    set_lines,
    statuses,
)

INV_PO = "line.quantity.invoice_vs_purchase_order"
GRN_PO = "line.quantity.goods_receipt_vs_purchase_order"
INV_GRN = "line.quantity.invoice_vs_goods_receipt"
BRACKET = line(1, "BRK-01", "Steel Bracket", "100", "1000.00")
BOLT = line(2, "BLT-08", "Hex Bolt M8", "500", "5.00")


def grn_lines(payload: dict) -> list:
    return payload["goods_receipts"][0]["data"]["line_items"]


def row(outcome, key: str):
    return next(item for item in outcome.line_comparison if item.line_key == key)


def test_partial_receipt_billed_in_full() -> None:
    payload = matched_case()
    grn_lines(payload)[0]["quantity"] = "80"
    outcome = run(payload)
    assert outcome.status == "mismatch"
    assert statuses(outcome, GRN_PO) == ["needs_review", "matched"]
    assert statuses(outcome, INV_GRN) == ["mismatch", "matched"]
    item = next(d for d in outcome.discrepancies if d.rule_id == INV_GRN)
    assert (item.expected_value, item.actual_value, item.severity) == ("80", "100", "high")
    assert row(outcome, "BRK-01").status == "mismatch"
    assert row(outcome, "BLT-08").status == "matched"


def test_partial_receipt_billed_as_received_needs_review_only() -> None:
    payload = matched_case()
    grn_lines(payload)[0]["quantity"] = "80"
    set_lines(payload, "invoice", [line(1, "BRK-01", "Steel Bracket", "80", "1000.00"), BOLT])
    outcome = run(payload)
    assert outcome.status == "needs_review"
    assert statuses(outcome, INV_GRN) == ["matched", "matched"]


def test_over_receipt_is_a_mismatch() -> None:
    payload = matched_case()
    grn_lines(payload)[0]["quantity"] = "120"
    outcome = run(payload)
    assert statuses(outcome, GRN_PO)[0] == "mismatch"
    item = next(d for d in outcome.discrepancies if d.rule_id == GRN_PO)
    assert item.severity == "medium"


def test_split_deliveries_are_summed() -> None:
    payload = matched_case()
    payload["goods_receipts"] = [
        receipt(GRN_ID, "GRN-301", [line(1, "BRK-01", "Steel Bracket", "60")]),
        receipt(
            GRN2_ID,
            "GRN-302",
            [
                line(1, "BRK-01", "Steel Bracket", "40"),
                line(2, "BLT-08", "Hex Bolt M8", "500"),
            ],
        ),
    ]
    outcome = run(payload)
    assert outcome.status == "matched"
    side = row(outcome, "BRK-01").goods_receipt
    assert (side.quantity, len(side.lines)) == (100, 2)


def test_repeated_invoice_lines_are_summed() -> None:
    payload = matched_case()
    set_lines(
        payload,
        "invoice",
        [
            line(1, "BRK-01", "Steel Bracket", "60", "1000.00"),
            line(2, "BLT-08", "Hex Bolt M8", "500", "5.00"),
            line(3, "BRK-01", "Steel Bracket", "40", "1000.00"),
        ],
    )
    assert run(payload).status == "matched"


@pytest.mark.parametrize(
    ("tolerance", "status"), [({"quantity_pct": "2"}, "matched"), ({}, "mismatch")]
)
def test_quantity_tolerance(tolerance: dict, status: str) -> None:
    payload = matched_case()
    grn_lines(payload)[0]["quantity"] = "102"
    payload["tolerances"] = tolerance
    assert statuses(run(payload), GRN_PO)[0] == status


@pytest.mark.parametrize(
    ("price", "status"),
    [("1000.01", "matched"), ("1000.02", "mismatch"), ("990.00", "mismatch")],
)
def test_unit_price(price: str, status: str) -> None:
    payload = matched_case()
    payload["invoice"]["data"]["line_items"][0]["unit_price"] = price
    assert statuses(run(payload), "line.unit_price")[0] == status


def test_two_prices_for_one_item_need_review() -> None:
    payload = matched_case()
    set_lines(
        payload,
        "invoice",
        [
            line(1, "BRK-01", "Steel Bracket", "50", "1000.00"),
            line(2, "BLT-08", "Hex Bolt M8", "500", "5.00"),
            line(3, "BRK-01", "Steel Bracket", "50", "1200.00"),
        ],
    )
    outcome = run(payload)
    assert statuses(outcome, "line.unit_price")[0] == "needs_review"


def test_different_units_are_not_compared() -> None:
    payload = matched_case()
    grn_lines(payload)[0].update(unit="box", quantity="10")
    outcome = run(payload)
    assert statuses(outcome, GRN_PO)[0] == "needs_review"
    assert statuses(outcome, INV_GRN)[0] == "needs_review"
    assert outcome.status == "needs_review"


def test_unit_synonyms_compare_normally() -> None:
    payload = matched_case()
    grn_lines(payload)[0]["unit"] = "Nos."
    assert run(payload).status == "matched"


def test_unstated_unit_is_shown_but_does_not_block() -> None:
    payload = matched_case()
    grn_lines(payload)[0]["unit"] = None
    outcome = run(payload)
    assert outcome.status == "matched"
    note = next(c for c in outcome.checks if c.rule_id == "line.unit_not_stated")
    assert note.informational
    assert "goods receipt" in note.explanation


def test_billed_item_not_on_po() -> None:
    payload = matched_case()
    set_lines(
        payload,
        "invoice",
        [BRACKET, BOLT, line(3, "FRT-1", "Freight charges", "1", "900.00")],
    )
    outcome = run(payload)
    assert statuses(outcome, "line.billed_not_ordered") == ["mismatch"]
    assert statuses(outcome, INV_GRN)[-1] == "mismatch"
    assert outcome.status == "mismatch"


def test_ordered_item_neither_billed_nor_received() -> None:
    payload = matched_case()
    set_lines(payload, "invoice", [BRACKET])
    set_lines(payload, "grn", [line(1, "BRK-01", "Steel Bracket", "100")])
    outcome = run(payload)
    assert statuses(outcome, "line.ordered_not_billed") == ["needs_review"]
    assert statuses(outcome, "line.ordered_not_received") == ["needs_review"]
    assert outcome.status == "needs_review"


def test_billed_item_that_was_never_received() -> None:
    payload = matched_case()
    set_lines(payload, "grn", [line(1, "BRK-01", "Steel Bracket", "100")])
    outcome = run(payload)
    assert statuses(outcome, INV_GRN)[-1] == "mismatch"
    assert "quantity_mismatch" in discrepancy_types(outcome)


def test_description_matches_when_there_is_no_item_code() -> None:
    payload = matched_case()
    grn_lines(payload)[0].update(item_code=None, description="STEEL  BRACKET")
    outcome = run(payload)
    assert outcome.status == "matched"
    assert row(outcome, "BRK-01").goods_receipt.match_method == "description"


def test_similar_description_is_never_an_automatic_match() -> None:
    payload = matched_case()
    grn_lines(payload)[0].update(item_code=None, description="Steel Brackets")
    outcome = run(payload)
    assert outcome.status == "needs_review"
    assert row(outcome, "BRK-01").goods_receipt.match_method == "fuzzy"
    assert discrepancy_types(outcome) == ["unmatched_line_item"]


def test_same_description_with_conflicting_codes_needs_review() -> None:
    payload = matched_case()
    grn_lines(payload)[0]["item_code"] = "OTHER-9"
    outcome = run(payload)
    assert row(outcome, "BRK-01").goods_receipt.match_method == "fuzzy"
    assert outcome.status == "needs_review"


def test_different_sizes_are_not_paired() -> None:
    payload = matched_case()
    grn_lines(payload)[1].update(item_code=None, description="Hex Bolt M10")
    outcome = run(payload)
    assert row(outcome, "BLT-08").goods_receipt is None
    assert statuses(outcome, "line.received_not_ordered") == ["mismatch"]


def test_equally_good_candidates_are_flagged_as_ambiguous() -> None:
    payload = matched_case()
    set_lines(
        payload,
        "purchase_order",
        [
            line(1, "A-1", "Steel Bracket", "100", "1000.00"),
            line(2, "A-2", "Steel Bracket", "100", "1000.00"),
        ],
    )
    set_lines(payload, "invoice", [line(1, None, "Steel Bracket", "100", "1000.00")])
    set_lines(payload, "grn", [line(1, "A-1", "Steel Bracket", "100")])
    outcome = run(payload)
    assert row(outcome, "A-1").invoice.match_method == "ambiguous"
    assert statuses(outcome, "line.pairing.invoice") == ["needs_review"]


def override(document_id: str, line_no: int, po_line_no: int | None) -> dict:
    return {"document_id": document_id, "line_no": line_no, "po_line_no": po_line_no}


def test_manual_pairing_resolves_a_different_description() -> None:
    payload = matched_case()
    payload["invoice"]["data"]["line_items"][0].update(
        item_code=None, description="L-shaped support"
    )
    assert run(payload).status == "mismatch"

    payload["line_overrides"] = [override(INVOICE_ID, 1, 1)]
    outcome = run(payload)
    assert outcome.status == "matched"
    assert row(outcome, "BRK-01").invoice.match_method == "manual"


def test_manual_unpairing_is_respected_by_other_documents() -> None:
    payload = matched_case()
    payload["line_overrides"] = [override(INVOICE_ID, 1, None)]
    outcome = run(payload)
    alone = next(r for r in outcome.line_comparison if r.line_key == "BRK-01 #2")
    assert alone.purchase_order is None
    assert alone.goods_receipt is None
    assert row(outcome, "BRK-01").invoice is None
    assert outcome.status == "mismatch"


@pytest.mark.parametrize("bad", [override(INVOICE_ID, 1, 42), override(INVOICE_ID, 42, 1)])
def test_stale_manual_pairing_is_reported(bad: dict) -> None:
    payload = matched_case()
    payload["line_overrides"] = [bad]
    outcome = run(payload)
    assert statuses(outcome, "line.override_not_applied") == ["needs_review"]
    assert outcome.status == "needs_review"


@pytest.mark.parametrize(("stated", "check"), [("600", "matched"), ("650", "mismatch")])
def test_grn_total_received_quantity(stated: str, check: str) -> None:
    payload = matched_case()
    payload["goods_receipts"][0]["data"]["total_received_quantity"] = stated
    assert statuses(run(payload), "grn.total_received_quantity") == [check]
