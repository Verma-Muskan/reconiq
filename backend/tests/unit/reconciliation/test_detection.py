"""No material change to a clean set of documents may go unnoticed."""

import pytest

from tests.factories import matched_case, run

DOCUMENTS = {
    "invoice": ("invoice", "data"),
    "po": ("purchase_order", "data"),
    "grn": ("goods_receipts", 0, "data"),
}
MONEY_FIELDS = ["subtotal", "tax", "cgst", "sgst", "igst", "total_amount"]

HEADER_CHANGES = [
    *[(doc, name, "777.00") for doc in ("invoice", "po") for name in MONEY_FIELDS],
    *[(doc, "po_number", "PO-9999") for doc in DOCUMENTS],
    *[(doc, "vendor_gstin", "07ZZZZZ9999Z1Z9") for doc in DOCUMENTS],
    *[(doc, "buyer_gstin", "07ZZZZZ9999Z1Z9") for doc in ("invoice", "po")],
    *[(doc, "currency", "USD") for doc in ("invoice", "po")],
    ("grn", "vendor_name", "Gupta Hardware Stores"),
    ("grn", "total_received_quantity", "1"),
]

LINE_CHANGES = [
    (doc, index, name, value)
    for doc in DOCUMENTS
    for index in (0, 1)
    for name, value in (
        ("quantity", "1"),
        ("quantity", "9999"),
        ("unit", "box"),
        ("item_code", "ZZZ-1"),
        ("unit_price", "777.00"),
        ("total_amount", "777.00"),
    )
    # Goods receipts carry no prices, so a lone price there has nothing to contradict.
    if not (doc == "grn" and name in ("unit_price", "total_amount"))
]


def data_of(payload: dict, document: str) -> dict:
    target = payload
    for key in DOCUMENTS[document]:
        target = target[key]
    return target


@pytest.mark.parametrize(("document", "name", "value"), HEADER_CHANGES)
def test_header_change_is_detected(document: str, name: str, value: str) -> None:
    payload = matched_case()
    data_of(payload, document)[name] = value
    assert run(payload).status != "matched"


@pytest.mark.parametrize(("document", "index", "name", "value"), LINE_CHANGES)
def test_line_change_is_detected(document: str, index: int, name: str, value: str) -> None:
    payload = matched_case()
    data_of(payload, document)["line_items"][index][name] = value
    assert run(payload).status != "matched"


@pytest.mark.parametrize("document", DOCUMENTS)
@pytest.mark.parametrize("change", ["drop", "duplicate", "add"])
def test_added_or_removed_line_is_detected(document: str, change: str) -> None:
    payload = matched_case()
    lines = data_of(payload, document)["line_items"]
    if change == "drop":
        lines.pop()
    elif change == "duplicate":
        lines.append({**lines[0], "line_no": 3})
    else:
        lines.append({**lines[0], "line_no": 3, "item_code": "NEW-1", "description": "Washer"})
    assert run(payload).status != "matched"
