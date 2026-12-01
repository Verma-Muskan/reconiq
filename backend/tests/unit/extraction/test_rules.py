"""Layout, table, field and classification rules on hand-placed text."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from app.domain.enums import DocumentType
from app.extraction.classifier import classify
from app.extraction.extractor import extract
from app.extraction.layout import DocumentText, group_rows, merge_words
from app.extraction.tables import extract_lines
from tests.unit.extraction.helpers import document, page_text, segment

INVOICE = DocumentType.INVOICE
PO = DocumentType.PURCHASE_ORDER
GRN = DocumentType.GOODS_RECEIPT

HEADING = [(40, 100, "Description"), (240, 100, "Qty"), (340, 100, "Rate"), (440, 100, "Amount")]


def item(y: float, name: str, qty: str, rate: str, amount: str) -> list:
    return [(40, y, name), (240, y, qty), (340, y, rate), (440, y, amount)]


def test_words_merge_into_cells_but_not_across_columns() -> None:
    words = [segment(40, 10, "Steel"), segment(68, 10, "Bracket"), segment(300, 10, "100")]
    assert [s.text for s in merge_words(words)] == ["Steel Bracket", "100"]


def test_slightly_uneven_text_forms_one_row() -> None:
    rows = group_rows([segment(10, 100, "a"), segment(200, 103, "b"), segment(10, 120, "c")])
    assert [row.text for row in rows] == ["a  b", "c"]


def test_table_lines_and_totals() -> None:
    result = extract_lines(
        document(
            *HEADING,
            *item(120, "Steel Bracket", "100", "1,000.00", "1,00,000.00"),
            *item(140, "Hex Bolt", "5", "2.00", "10.00"),
            (340, 160, "Total"),
            (440, 160, "1,00,010.00"),
        ).rows,
        INVOICE,
    )
    assert [line.values["description"] for line in result.lines] == ["Steel Bracket", "Hex Bolt"]
    assert result.lines[0].values["total_amount"] == Decimal("100000.00")


def test_wrapped_description_is_joined() -> None:
    result = extract_lines(
        document(
            *HEADING, *item(120, "Steel Bracket", "1", "2.00", "2.00"), (40, 133, "heavy duty")
        ).rows,
        INVOICE,
    )
    assert result.lines[0].values["description"] == "Steel Bracket heavy duty"


def test_unreadable_number_keeps_the_line_and_reports_it() -> None:
    source = document(*HEADING, *item(120, "Steel Bracket", "1O0", "2.00", "200.00"))
    result = extract(source, INVOICE, uuid4())
    assert result.data.line_items[0].quantity is None
    assert [issue.field for issue in result.issues] == ["line_items[1].quantity"]


def test_unfamiliar_column_does_not_leak_into_its_neighbour() -> None:
    result = extract_lines(
        document(
            (40, 100, "Description"),
            (240, 100, "Qty"),
            (340, 100, "Shelf Number"),
            (40, 120, "Washer"),
            (240, 120, "7"),
            (340, 120, "12"),
            (40, 100, "Description"),
        ).rows,
        INVOICE,
    )
    # Needs a third recognised column to count as a table.
    assert result.lines == []
    result = extract_lines(
        document(
            (40, 100, "Description"),
            (240, 100, "Qty"),
            (300, 100, "Unit"),
            (380, 100, "Shelf Number"),
            (40, 120, "Washer"),
            (240, 120, "7"),
            (300, 120, "pcs"),
            (380, 120, "12"),
        ).rows,
        INVOICE,
    )
    assert result.lines[0].values == {"description": "Washer", "quantity": 7, "unit": "pcs"}


@pytest.mark.parametrize(("doc_type", "quantity"), [(GRN, 8), (PO, 10)])
def test_quantity_column_depends_on_the_document(doc_type: DocumentType, quantity: int) -> None:
    rows = document(
        (40, 100, "Description"),
        (240, 100, "Ordered Qty"),
        (340, 100, "Received Qty"),
        (440, 100, "Unit"),
        (40, 120, "Washer"),
        (240, 120, "10"),
        (340, 120, "8"),
        (440, 120, "pcs"),
    ).rows
    assert extract_lines(rows, doc_type).lines[0].values["quantity"] == quantity


def test_ordered_quantity_is_never_used_as_received() -> None:
    source = document(
        (40, 100, "Description"),
        (240, 100, "Ordered Qty"),
        (340, 100, "Unit"),
        (40, 120, "Washer"),
        (240, 120, "10"),
        (340, 120, "pcs"),
    )
    result = extract(source, GRN, uuid4())
    assert result.data.line_items[0].quantity is None
    assert any("received quantity" in issue.message for issue in result.issues)


def test_table_continues_on_the_next_page() -> None:
    source = DocumentText(
        [
            page_text(*HEADING, *item(120, "First", "1", "2.00", "2.00")),
            page_text(*HEADING, *item(120, "Second", "1", "2.00", "2.00"), number=2),
        ]
    )
    lines = extract_lines(source.rows, INVOICE).lines
    assert [(line.page, line.values["description"]) for line in lines] == [
        (1, "First"),
        (2, "Second"),
    ]


def test_header_fields_beside_and_below_labels() -> None:
    source = document(
        (40, 40, "Invoice No"),
        (200, 40, "Invoice Date"),
        (40, 54, "INV-77"),
        (200, 54, "05/11/2026"),
        (40, 90, "PO Number:"),
        (120, 90, "PO-12"),
        (300, 200, "Total Tax"),
        (440, 200, "180.00"),
        (300, 220, "Grand Total"),
        (440, 220, "1,180.00"),
    )
    data = extract(source, INVOICE, uuid4()).data
    assert (data.invoice_number, data.invoice_date) == ("INV-77", date(2026, 11, 5))
    assert data.po_number == "PO-12"
    assert (data.tax, data.total_amount) == (Decimal("180.00"), Decimal("1180.00"))
    assert data.subtotal is None


def test_gstins_are_assigned_by_heading() -> None:
    source = document(
        (40, 40, "Bill To:"),
        (40, 54, "GSTIN: 29PQRSX5678L1Z2"),
        (40, 100, "Vendor:"),
        (40, 114, "GSTIN: 27ABCDE1234F1Z5"),
    )
    data = extract(source, PO, uuid4()).data
    assert data.vendor_gstin == "27ABCDE1234F1Z5"
    assert data.buyer_gstin == "29PQRSX5678L1Z2"


def test_vendor_is_not_guessed_on_a_purchase_order() -> None:
    letterhead = document((40, 40, "Northwind Manufacturing Pvt Ltd"), (40, 60, "PURCHASE ORDER"))
    assert extract(letterhead, PO, uuid4()).data.vendor_name is None
    assert extract(letterhead, INVOICE, uuid4()).data.vendor_name is not None


@pytest.mark.parametrize(
    ("texts", "expected"),
    [
        (["TAX INVOICE", "Invoice No: 1", "PO Number: 2"], INVOICE),
        (["PURCHASE ORDER", "PO Date: 1"], PO),
        (["Goods Receipt Note", "GRN No: 5", "PO Number: 2"], GRN),
        (["Invoice (Original for Recipient)", "Invoice Date: 1"], INVOICE),
        (["Quarterly newsletter"], DocumentType.UNKNOWN),
        (["Please quote the Purchase Order Number on your invoice"], DocumentType.UNKNOWN),
    ],
)
def test_classification(texts: list[str], expected: DocumentType) -> None:
    source = document(*[(40, 40 + 20 * index, text) for index, text in enumerate(texts)])
    assert classify(source) is expected
