"""Rule-based extraction: text with positions in, document data and evidence out."""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import ValidationError

from app.domain.enums import DocumentType
from app.extraction.fields import read_header
from app.extraction.layout import DocumentText, Segment
from app.extraction.tables import extract_lines
from app.schemas.documents import (
    DocumentData,
    FieldEvidence,
    GoodsReceiptData,
    InvoiceData,
    LineItem,
    PurchaseOrderData,
)
from app.schemas.extraction import IssueSeverity, ValidationIssue

SCHEMAS: dict[DocumentType, type[DocumentData]] = {
    DocumentType.INVOICE: InvoiceData,
    DocumentType.PURCHASE_ORDER: PurchaseOrderData,
    DocumentType.GOODS_RECEIPT: GoodsReceiptData,
}


@dataclass
class Extraction:
    data: DocumentData
    evidence: list[FieldEvidence] = field(default_factory=list)
    issues: list[ValidationIssue] = field(default_factory=list)


def _warning(name: str, code: str, message: str) -> ValidationIssue:
    return ValidationIssue(field=name, code=code, message=message, severity=IssueSeverity.WARNING)


def _evidence(
    document: DocumentText,
    document_id: UUID,
    name: str,
    page: int,
    segments: list[Segment],
    raw: str,
) -> FieldEvidence:
    confidences = [s.confidence for s in segments if s.confidence is not None]
    return FieldEvidence(
        document_id=document_id,
        field=name,
        page=page,
        method=document.page(page).method,
        raw_text=raw,
        bbox=(
            min(s.x0 for s in segments),
            min(s.y0 for s in segments),
            max(s.x1 for s in segments),
            max(s.y1 for s in segments),
        ),
        confidence=min(confidences) if confidences else None,
    )


def _accepted(
    schema: type, base: dict[str, Any], name: str, value: Any, issues: list, path: str
) -> bool:
    """Whether the schema can hold this value, so one bad value never fails a document."""
    try:
        schema.model_validate({**base, name: value})
    except ValidationError:
        issues.append(_warning(path, "unreadable", f"'{value}' is not a usable value."))
        return False
    return True


def extract(document: DocumentText, doc_type: DocumentType, document_id: UUID) -> Extraction:
    schema = SCHEMAS[doc_type]
    table = extract_lines(document.rows, doc_type)
    issues = [_warning("line_items", "table", note) for note in table.notes]
    evidence: list[FieldEvidence] = []

    header: dict[str, Any] = {}
    for name, found in read_header(document, doc_type, table.table_rows).items():
        if name in schema.model_fields and _accepted(schema, {}, name, found.value, issues, name):
            header[name] = found.value
            evidence.append(
                _evidence(document, document_id, name, found.page, [found.segment], found.raw)
            )

    lines: list[LineItem] = []
    for number, extracted in enumerate(table.lines, start=1):
        values: dict[str, Any] = {"line_no": number}
        for name, value in extracted.values.items():
            path = f"line_items[{number}].{name}"
            if (
                value is not None
                and name in LineItem.model_fields
                and _accepted(LineItem, {"line_no": number}, name, value, issues, path)
            ):
                values[name] = value
                cell = extracted.cells.get(name) or extracted.cells.get("quantity")
                if cell:
                    raw = format(value, "f") if isinstance(value, Decimal) else str(value)
                    evidence.append(
                        _evidence(
                            document,
                            document_id,
                            path,
                            extracted.page,
                            cell.segments,
                            cell.text if len(cell.text) < 500 else raw,
                        )
                    )
        for name, text in extracted.unreadable.items():
            issues.append(
                _warning(
                    f"line_items[{number}].{name}",
                    "unreadable",
                    f"'{text}' could not be read as a number.",
                )
            )
        lines.append(LineItem.model_validate(values))

    data = schema.model_validate({**header, "line_items": lines})
    return Extraction(data, evidence, issues)
