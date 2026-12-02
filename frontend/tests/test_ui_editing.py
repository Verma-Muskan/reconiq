from editing import header_changes, line_changes, line_rows

HEADER = {
    "invoice_number": "INV-1",
    "invoice_date": "2026-11-05",
    "total_amount": "120950.00",
    "po_number": None,
}
LINES = [
    {"line_no": 1, "item_code": "A", "description": "Washer", "hsn_sac": None,
     "quantity": "10.0000", "unit": "pcs", "unit_price": "2.5000", "total_amount": "25.0000"},
    {"line_no": 3, "item_code": "B", "description": "Bolt", "hsn_sac": "7318",
     "quantity": "5.0000", "unit": "pcs", "unit_price": "1.0000", "total_amount": "5.0000"},
]  # fmt: skip


def form(**changes: str) -> dict[str, str]:
    values = {
        "invoice_number": "INV-1",
        "invoice_date": "05/11/2026",
        "total_amount": "120950",
        "po_number": "",
    }
    return {**values, **changes}


def test_untouched_form_changes_nothing() -> None:
    assert header_changes("invoice", HEADER, form()) == ({}, [])


def test_reformatting_a_value_is_not_a_change() -> None:
    values = form(total_amount="1,20,950.00", invoice_date="5-11-2026")
    assert header_changes("invoice", HEADER, values) == ({}, [])


def test_only_changed_fields_are_sent() -> None:
    values = form(total_amount="1,21,000", po_number=" PO-9 ", invoice_number="")
    changes, errors = header_changes("invoice", HEADER, values)
    assert errors == []
    assert changes == {"total_amount": "121000", "po_number": "PO-9", "invoice_number": None}


def test_invalid_input_is_reported() -> None:
    values = form(total_amount="12,34", invoice_date="31/02/2026")
    changes, errors = header_changes("invoice", HEADER, values)
    assert changes == {}
    assert len(errors) == 2


def rows() -> list[dict]:
    return line_rows("invoice", LINES)


def test_untouched_lines_are_not_sent() -> None:
    assert line_changes("invoice", LINES, rows()) == (None, [])


def test_edited_line_sends_the_whole_list() -> None:
    edited = rows()
    edited[0]["quantity"] = "12"
    lines, errors = line_changes("invoice", LINES, edited)
    assert errors == []
    assert [line["quantity"] for line in lines] == ["12", "5.0000"]


def test_removed_line() -> None:
    lines, _ = line_changes("invoice", LINES, rows()[:1])
    assert [line["line_no"] for line in lines] == [1]


def test_new_line_gets_an_unused_number() -> None:
    # Line 3 is deleted and a row added: the new row must not take over number 3.
    added = {"line_no": None, "description": "Nut", "quantity": "4", "unit_price": None}
    lines, errors = line_changes("invoice", LINES, [rows()[0], added])
    assert errors == []
    assert [(line["line_no"], line["description"]) for line in lines] == [(1, "Washer"), (4, "Nut")]
    assert lines[1]["unit_price"] is None


def test_blank_new_row_is_ignored() -> None:
    blank = {"line_no": float("nan"), "description": " ", "quantity": float("nan")}
    assert line_changes("invoice", LINES, [*rows(), blank]) == (None, [])


def test_invalid_cell_is_reported_with_its_line() -> None:
    edited = rows()
    edited[1]["unit_price"] = "one rupee"
    _, errors = line_changes("invoice", LINES, edited)
    assert errors[0].startswith("Line 3 unit price")


def test_columns_hidden_for_receipts_are_preserved() -> None:
    edited = line_rows("goods_receipt", LINES)
    assert "unit_price" not in edited[0]
    edited[0]["quantity"] = "9"
    lines, _ = line_changes("goods_receipt", LINES, edited)
    assert lines[0]["unit_price"] == "2.5000"
