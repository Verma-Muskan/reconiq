"""Checks one extracted document on its own, so gaps are visible before comparison."""

from app.domain.enums import DocumentType
from app.domain.reconciliation import normalize
from app.schemas.documents import DocumentData
from app.schemas.extraction import IssueSeverity, ValidationIssue

REQUIRED_HEADER = {
    DocumentType.INVOICE: (
        "invoice_number", "invoice_date", "vendor_name", "po_number", "total_amount",
    ),
    DocumentType.PURCHASE_ORDER: ("po_number", "po_date", "vendor_name", "total_amount"),
    DocumentType.GOODS_RECEIPT: ("grn_number", "grn_date", "po_number"),
}  # fmt: skip
REQUIRED_LINE = {
    DocumentType.INVOICE: ("quantity", "unit_price", "total_amount"),
    DocumentType.PURCHASE_ORDER: ("quantity", "unit_price", "total_amount"),
    DocumentType.GOODS_RECEIPT: ("quantity",),
}


def _error(field: str, code: str, message: str) -> ValidationIssue:
    return ValidationIssue(field=field, code=code, message=message, severity=IssueSeverity.ERROR)


def validate(doc_type: DocumentType, data: DocumentData) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    for name in REQUIRED_HEADER[doc_type]:
        if getattr(data, name) is None:
            issues.append(_error(name, "missing", f"{name.replace('_', ' ')} was not found."))

    if not data.line_items:
        issues.append(_error("line_items", "missing", "No line items were found."))
    for line in data.line_items:
        prefix = f"line_items[{line.line_no}]"
        if line.item_code is None and line.description is None:
            issues.append(
                _error(f"{prefix}.description", "missing", "The line has no item identification.")
            )
        for name in REQUIRED_LINE[doc_type]:
            if getattr(line, name) is None:
                issues.append(
                    _error(f"{prefix}.{name}", "missing", f"{name.replace('_', ' ')} is missing.")
                )

    for name in ("vendor_gstin", "buyer_gstin"):
        value = getattr(data, name, None)
        if value is not None and not normalize.gstin_is_well_formed(value):
            issues.append(_error(name, "invalid_format", f"'{value}' is not a valid GSTIN format."))
    return issues
