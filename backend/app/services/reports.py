"""The Excel report of a batch: summary, document comparison, discrepancies, line items.

The workbook is built from the stored result, never recalculated. Text from documents is
written as literal strings, so a value such as `=HYPERLINK(...)` is shown, not evaluated.
"""

import re
from datetime import UTC, datetime
from decimal import Decimal
from io import BytesIO
from typing import Any
from uuid import UUID

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.worksheet import Worksheet
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.domain.enums import DocumentType
from app.repositories import audit
from app.repositories import batches as batch_repository
from app.repositories import documents as document_repository
from app.schemas.result_api import ResultRead
from app.services import reconciliation
from app.services.record_data import load_data

MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# Indian digit grouping: 12,34,567.00
MONEY = r"[>=10000000]##\,##\,##\,##0.00;[>=100000]##\,##\,##0.00;##,##0.00"
_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_HEADER = PatternFill("solid", fgColor="1F3A5F")
_NAMES = {
    "matched": "Matched",
    "mismatch": "Mismatch",
    "needs_review": "Needs review",
    "missing": "Missing",
    "missing_document": "Missing document",
}
_KINDS = {
    DocumentType.INVOICE: "Invoice",
    DocumentType.PURCHASE_ORDER: "Purchase order",
    DocumentType.GOODS_RECEIPT: "Goods receipt",
}
_ORDER = [DocumentType.INVOICE, DocumentType.PURCHASE_ORDER, DocumentType.GOODS_RECEIPT]
_FIELD_ORDER = [
    "invoice_number", "invoice_date", "po_number", "po_date", "grn_number", "grn_date",
    "vendor_name", "vendor_gstin", "vendor_id", "buyer_gstin", "currency", "subtotal", "tax",
    "cgst", "sgst", "igst", "round_off", "total_amount", "total_received_quantity",
]  # fmt: skip
_AMOUNT_FIELDS = {
    "subtotal", "tax", "cgst", "sgst", "igst", "round_off", "total_amount",
}  # fmt: skip


def _name(value: Any) -> str:
    text = str(getattr(value, "value", value))
    return _NAMES.get(text, text.replace("_", " ").capitalize())


def _label(field: str) -> str:
    match = re.fullmatch(r"line_items\[(\d+)\]\.(\w+)", field)
    if match:
        return f"Line {match[1]} {match[2].replace('_', ' ')}"
    return field.replace("_", " ").capitalize()


def put(sheet: Worksheet, row: int, column: int, value: Any) -> None:
    """Writes one cell. Text is always a literal string; amounts are numbers."""
    cell = sheet.cell(row=row, column=column)
    if isinstance(value, Decimal):
        cell.value = float(value)
        cell.number_format = MONEY
    elif isinstance(value, bool) or value is None:
        cell.value = "" if value is None else str(value)
        cell.data_type = "s"
    elif isinstance(value, int | float):
        cell.value = value
    else:
        cell.value = _ILLEGAL.sub("", str(value))
        cell.data_type = "s"  # Never a formula, whatever the text starts with.
        cell.alignment = Alignment(wrap_text=True, vertical="top")


def _table(sheet: Worksheet, headings: list[str], rows: list[list[Any]], start: int = 1) -> None:
    for column, heading in enumerate(headings, start=1):
        put(sheet, start, column, heading)
        cell = sheet.cell(row=start, column=column)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = _HEADER
    for offset, values in enumerate(rows, start=1):
        for column, value in enumerate(values, start=1):
            put(sheet, start + offset, column, value)
    for column, heading in enumerate(headings, start=1):
        widest = max([len(str(heading))] + [len(str(r[column - 1])) for r in rows if r])
        sheet.column_dimensions[sheet.cell(row=1, column=column).column_letter].width = min(
            max(widest + 2, 10), 60
        )
    sheet.freeze_panes = sheet.cell(row=start + 1, column=1)


def _titles(documents: list) -> dict[UUID, str]:
    ordered = sorted(
        documents,
        key=lambda d: _ORDER.index(d.doc_type) if d.doc_type in _ORDER else len(_ORDER),
    )
    totals: dict[DocumentType, int] = {}
    for document in ordered:
        totals[document.doc_type] = totals.get(document.doc_type, 0) + 1
    seen: dict[DocumentType, int] = {}
    titles = {}
    for document in ordered:
        seen[document.doc_type] = seen.get(document.doc_type, 0) + 1
        suffix = f" {seen[document.doc_type]}" if totals[document.doc_type] > 1 else ""
        titles[document.id] = f"{_KINDS.get(document.doc_type, 'Document')}{suffix}"
    return titles


def _field_status(result: ResultRead, field: str) -> str:
    order = ["mismatch", "missing", "needs_review", "matched"]
    found = [
        check.status.value
        for check in result.checks
        if check.field == field
        and not check.informational
        and not check.line_key
        # "No duplicate found" is not a match between documents.
        and not (check.rule_id.startswith("duplicate.") and check.status.value == "matched")
    ]
    status = next((item for item in order if item in found), None)
    return _name(status) if status else ""


def _summary(
    sheet: Worksheet, batch: Any, result: ResultRead, documents: list, titles: dict
) -> None:
    sheet.title = "Summary"
    counts = {"matched": 0, "mismatch": 0, "needs_review": 0, "missing": 0}
    for check in result.checks:
        if not check.informational:
            counts[check.status.value] = counts.get(check.status.value, 0) + 1
    rows: list[list[Any]] = [
        ["Batch reference", batch.reference],
        ["Batch name", batch.name],
        ["Overall result", _name(result.status)],
        ["Reconciliation run", result.run_no],
        ["Engine version", result.engine_version],
        ["Result calculated", result.created_at.strftime("%d/%m/%Y %H:%M")],
        ["Report created", datetime.now(UTC).strftime("%d/%m/%Y %H:%M UTC")],
        ["Checks matched", counts["matched"]],
        ["Checks mismatched", counts["mismatch"]],
        ["Checks to review", counts["needs_review"]],
        ["Checks with missing information", counts["missing"]],
        ["Discrepancies", len(result.discrepancies)],
        [],
        ["Tolerances (the larger of the fixed and percentage limit applies)"],
    ]
    for name, value in result.tolerances.model_dump().items():
        rows.append([_label(name), Decimal(str(value))])
    rows += [
        [],
        ["This report supports a human decision. Nothing is approved or paid by ReconIQ."],
        [],
        ["Documents"],
        ["Document", "File", "Pages", "Processing"],
    ]
    for document in documents:
        rows.append(
            [
                titles[document.id],
                document.original_filename,
                document.page_count or "",
                _name(document.processing_status),
            ]
        )
    for number, values in enumerate(rows, start=1):
        for column, value in enumerate(values, start=1):
            put(sheet, number, column, value)
    for row in (1, 2, 3, 14, 16, 18, 19):
        sheet.cell(row=row, column=1).font = Font(bold=True)
    sheet.column_dimensions["A"].width = 38
    sheet.column_dimensions["B"].width = 42
    sheet.column_dimensions["C"].width = 10
    sheet.column_dimensions["D"].width = 14


def _comparison(
    sheet: Worksheet, session: Session, result: ResultRead, documents: list, titles: dict
) -> None:
    sheet.title = "Document comparison"
    by_id = {d.id: d for d in documents}
    columns = [(by_id[key], title) for key, title in titles.items()]
    values: dict[UUID, dict[str, Any]] = {}
    for document, _ in columns:
        record = document_repository.get_record(session, document.id)
        if record is not None:
            data = load_data(document.doc_type, record)
            values[document.id] = {
                name: getattr(data, name)
                for name in type(data).model_fields
                if name != "line_items"
            }
    fields = sorted(
        {name for found in values.values() for name in found},
        key=lambda name: _FIELD_ORDER.index(name) if name in _FIELD_ORDER else len(_FIELD_ORDER),
    )
    rows = []
    for name in fields:
        row: list[Any] = [_label(name)]
        for document, _ in columns:
            found = values.get(document.id, {})
            value = found.get(name) if name in found else ""
            if name in _AMOUNT_FIELDS and isinstance(value, Decimal):
                row.append(value)
            elif hasattr(value, "strftime"):
                row.append(value.strftime("%d/%m/%Y"))
            else:
                row.append("" if value is None else str(value))
        row.append(_field_status(result, name))
        if any(cell not in ("", None) for cell in row[1:-1]) or row[-1]:
            rows.append(row)
    _table(sheet, ["Field", *[title for _, title in columns], "Check"], rows)


def _discrepancies(sheet: Worksheet, result: ResultRead, titles: dict) -> None:
    sheet.title = "Discrepancies"
    rows = []
    for item in result.discrepancies:
        sources = "; ".join(
            f"{titles.get(ref.document_id, _KINDS[ref.document_type] + ' (other batch)')}"
            + (f", page {ref.page}" if ref.page else "")
            + f", {_label(ref.field)}"
            for ref in item.source_refs
        )
        rows.append(
            [
                _name(item.severity),
                _name(item.type),
                _label(item.field),
                item.line_key or "",
                item.description,
                item.expected_value or "",
                item.actual_value or "",
                sources,
                item.suggested_action,
            ]
        )
    headings = [
        "Severity", "Type", "Field", "Line", "Description", "Expected", "Actual",
        "Sources", "Suggested action",
    ]  # fmt: skip
    _table(sheet, headings, rows)
    if not rows:
        put(sheet, 2, 1, "No discrepancies were found.")


def _lines(sheet: Worksheet, result: ResultRead) -> None:
    sheet.title = "Line items"

    def number(side: Any, name: str) -> Any:
        value = getattr(side, name) if side else None
        return "" if value is None else value

    rows = []
    for item in result.line_comparison:
        methods = sorted(
            {
                _name(side.match_method)
                for side in (item.invoice, item.goods_receipt)
                if side and side.match_method
            }
        )
        rows.append(
            [
                item.line_key,
                number(item.purchase_order, "quantity"),
                number(item.invoice, "quantity"),
                number(item.goods_receipt, "quantity"),
                number(item.purchase_order, "unit_price"),
                number(item.invoice, "unit_price"),
                number(item.invoice, "total_amount"),
                ", ".join(methods),
                _name(item.status),
            ]
        )
    headings = [
        "Item", "Ordered", "Billed", "Received", "PO unit price", "Invoice unit price",
        "Invoice line total", "Paired by", "Status",
    ]  # fmt: skip
    _table(sheet, headings, rows)
    for row in sheet.iter_rows(min_row=2, min_col=2, max_col=4):
        for cell in row:
            if isinstance(cell.value, Decimal | float):
                cell.number_format = "#,##0.####"


def build(session: Session, batch_id: UUID) -> tuple[bytes, str]:
    """The workbook and a file name. Raises if the batch has no current result."""
    found = batch_repository.get(session, batch_id)
    if found is None:
        raise NotFoundError("Batch not found.")
    batch = found[0]
    result = reconciliation.get_result(session, batch_id)
    documents = document_repository.list_for_batch(session, batch_id)
    titles = _titles(documents)

    workbook = Workbook()
    _summary(workbook.active, batch, result, documents, titles)
    _comparison(workbook.create_sheet(), session, result, documents, titles)
    _discrepancies(workbook.create_sheet(), result, titles)
    _lines(workbook.create_sheet(), result)

    audit.record(
        session,
        batch_id=batch_id,
        entity_type="batch",
        entity_id=batch_id,
        action="report_exported",
        after={"run_no": result.run_no, "status": result.status.value},
    )
    session.commit()
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue(), f"{batch.reference}.xlsx"
