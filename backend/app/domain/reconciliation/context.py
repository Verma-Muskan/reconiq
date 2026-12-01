"""Collects the results of rules and turns failed checks into discrepancies."""

from dataclasses import dataclass, field

from app.domain.enums import CheckStatus, DiscrepancyType, DocumentType, ResultStatus, Severity
from app.schemas.documents import DocumentData
from app.schemas.reconciliation import (
    DiscrepancyItem,
    FieldCheck,
    GoodsReceiptDocument,
    InvoiceDocument,
    PurchaseOrderDocument,
    ReconciliationInput,
    SourceRef,
)

EngineDocument = InvoiceDocument | PurchaseOrderDocument | GoodsReceiptDocument

LABELS = {
    DocumentType.INVOICE: "invoice",
    DocumentType.PURCHASE_ORDER: "purchase order",
    DocumentType.GOODS_RECEIPT: "goods receipt",
}


@dataclass(frozen=True)
class Doc:
    """A document together with its type, with access to its evidence."""

    type: DocumentType
    source: EngineDocument

    @property
    def data(self) -> DocumentData:
        return self.source.data

    @property
    def label(self) -> str:
        return LABELS[self.type]

    def ref(self, field_name: str, line_no: int | None = None) -> SourceRef:
        path = field_name if line_no is None else f"line_items[{line_no}].{field_name}"
        evidence = next((item for item in self.source.evidence if item.field == path), None)
        return SourceRef(
            document_id=self.source.document_id,
            document_type=self.type,
            field=path,
            page=evidence.page if evidence else None,
            method=evidence.method if evidence else None,
            raw_text=evidence.raw_text if evidence else None,
        )


@dataclass
class Context:
    data: ReconciliationInput
    checks: list[FieldCheck] = field(default_factory=list)
    discrepancies: list[DiscrepancyItem] = field(default_factory=list)

    def __post_init__(self) -> None:
        invoice = self.data.invoice
        order = self.data.purchase_order
        self.invoice = Doc(DocumentType.INVOICE, invoice) if invoice else None
        self.order = Doc(DocumentType.PURCHASE_ORDER, order) if order else None
        self.receipts = [
            Doc(DocumentType.GOODS_RECEIPT, receipt) for receipt in self.data.goods_receipts
        ]

    @property
    def documents(self) -> list[Doc]:
        return [doc for doc in (self.invoice, self.order, *self.receipts) if doc is not None]

    def add(
        self,
        rule_id: str,
        status: CheckStatus,
        field_name: str,
        explanation: str,
        *,
        kind: DiscrepancyType,
        action: str = "",
        severity: Severity = Severity.MEDIUM,
        expected: str | None = None,
        actual: str | None = None,
        sources: list[SourceRef] | None = None,
        line_key: str | None = None,
        informational: bool = False,
    ) -> CheckStatus:
        """Record a check.

        `severity` and `kind` apply to mismatches. A review note is low severity. A missing
        value is always reported as a missing field with medium severity; a missing
        document keeps its own type and severity.
        """
        sources = sources or []
        self.checks.append(
            FieldCheck(
                rule_id=rule_id,
                status=status,
                field=field_name,
                line_key=line_key,
                expected=expected,
                actual=actual,
                explanation=explanation,
                sources=sources,
                informational=informational,
            )
        )
        if status is CheckStatus.MATCHED or informational:
            return status
        if status is CheckStatus.NEEDS_REVIEW:
            severity = Severity.LOW
        elif status is CheckStatus.MISSING and kind is not DiscrepancyType.MISSING_DOCUMENT:
            # An absent value is not evidence of a mismatch or a duplicate.
            severity = Severity.MEDIUM
            kind = DiscrepancyType.MISSING_OR_INVALID_FIELD
        self.discrepancies.append(
            DiscrepancyItem(
                type=kind,
                severity=severity,
                rule_id=rule_id,
                field=field_name,
                line_key=line_key,
                description=explanation,
                expected_value=expected,
                actual_value=actual,
                source_refs=sources,
                suggested_action=action or "Check the source documents and correct the value.",
            )
        )
        return status

    def overall_status(self) -> ResultStatus:
        """First match wins: mismatch, missing document, needs review, matched."""
        statuses = {check.status for check in self.checks if not check.informational}
        if CheckStatus.MISMATCH in statuses:
            return ResultStatus.MISMATCH
        if self.invoice is None or self.order is None or not self.receipts:
            return ResultStatus.MISSING_DOCUMENT
        if statuses & {CheckStatus.NEEDS_REVIEW, CheckStatus.MISSING}:
            return ResultStatus.NEEDS_REVIEW
        return ResultStatus.MATCHED
