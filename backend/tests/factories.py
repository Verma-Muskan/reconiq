"""Synthetic engine inputs. `matched_case()` reconciles cleanly; tests break one thing."""

from decimal import Decimal
from typing import Any

from app.domain.reconciliation import reconcile
from app.schemas.reconciliation import ReconciliationInput, ReconciliationOutcome

INVOICE_ID = "11111111-1111-1111-1111-111111111111"
ORDER_ID = "22222222-2222-2222-2222-222222222222"
GRN_ID = "33333333-3333-3333-3333-333333333333"
GRN2_ID = "44444444-4444-4444-4444-444444444444"
OTHER_ID = "99999999-9999-9999-9999-999999999999"

VENDOR = "Sharma Traders Pvt Ltd"
VENDOR_GSTIN = "27ABCDE1234F1Z5"
BUYER_GSTIN = "29PQRSX5678L1Z2"

Payload = dict[str, Any]


def line(
    line_no: int,
    item_code: str | None,
    description: str | None,
    quantity: str | None,
    unit_price: str | None = None,
    unit: str | None = "pcs",
) -> Payload:
    total = None
    if quantity is not None and unit_price is not None:
        total = str((Decimal(quantity) * Decimal(unit_price)).quantize(Decimal("0.01")))
    return {
        "line_no": line_no,
        "item_code": item_code,
        "description": description,
        "quantity": quantity,
        "unit": unit,
        "unit_price": unit_price,
        "total_amount": total,
    }


def priced_lines() -> list[Payload]:
    return [
        line(1, "BRK-01", "Steel Bracket", "100", "1000.00"),
        line(2, "BLT-08", "Hex Bolt M8", "500", "5.00"),
    ]


def received_lines() -> list[Payload]:
    return [
        line(1, "BRK-01", "Steel Bracket", "100"),
        line(2, "BLT-08", "Hex Bolt M8", "500"),
    ]


def commercial_header() -> Payload:
    return {
        "vendor_name": VENDOR,
        "vendor_gstin": VENDOR_GSTIN,
        "buyer_gstin": BUYER_GSTIN,
        "currency": "INR",
        "subtotal": "102500.00",
        "tax": "18450.00",
        "cgst": "9225.00",
        "sgst": "9225.00",
        "total_amount": "120950.00",
        "line_items": priced_lines(),
    }


def receipt(document_id: str, number: str, lines: list[Payload]) -> Payload:
    return {
        "document_id": document_id,
        "data": {
            "grn_number": number,
            "grn_date": "2026-11-08",
            "po_number": "PO-1001",
            "vendor_name": VENDOR,
            "line_items": lines,
        },
    }


def matched_case() -> Payload:
    return {
        "invoice": {
            "document_id": INVOICE_ID,
            "data": {
                **commercial_header(),
                "invoice_number": "INV-501",
                "invoice_date": "2026-11-10",
                "po_number": "PO-1001",
            },
        },
        "purchase_order": {
            "document_id": ORDER_ID,
            "data": {**commercial_header(), "po_number": "PO-1001", "po_date": "2026-11-01"},
        },
        "goods_receipts": [receipt(GRN_ID, "GRN-301", received_lines())],
    }


def set_lines(payload: Payload, document: str, lines: list[Payload]) -> None:
    """Replace the lines of one document and make its header amounts consistent."""
    target = payload["goods_receipts"][0] if document == "grn" else payload[document]
    data = target["data"]
    data["line_items"] = lines
    if document == "grn":
        return
    subtotal = sum((Decimal(item["total_amount"]) for item in lines), Decimal(0))
    half = (subtotal * Decimal("0.09")).quantize(Decimal("0.01"))
    data.update(
        subtotal=str(subtotal),
        cgst=str(half),
        sgst=str(half),
        tax=str(half * 2),
        total_amount=str(subtotal + half * 2),
    )


def run(payload: Payload) -> ReconciliationOutcome:
    return reconcile(ReconciliationInput.model_validate(payload))


def statuses(outcome: ReconciliationOutcome, rule_id: str) -> list[str]:
    return [check.status.value for check in outcome.checks if check.rule_id == rule_id]


def discrepancy_types(outcome: ReconciliationOutcome) -> list[str]:
    return sorted({item.type.value for item in outcome.discrepancies})
