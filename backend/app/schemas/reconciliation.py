"""Inputs and outputs of the reconciliation engine."""

from datetime import date
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import Field, model_validator

from app.domain.enums import (
    CheckStatus,
    DiscrepancyType,
    DocumentType,
    ExtractionMethod,
    ResultStatus,
    Severity,
)
from app.schemas.common import DecimalValue, StrictModel
from app.schemas.documents import (
    FieldEvidence,
    GoodsReceiptData,
    InvoiceData,
    PurchaseOrderData,
)


class Tolerances(StrictModel):
    """A difference passes if it is within max(absolute, percent of the expected value).

    Percentages are expressed as 0-100.
    """

    total_abs: DecimalValue = Field(default=Decimal("1.00"), ge=0)
    total_pct: DecimalValue = Field(default=Decimal("0"), ge=0, le=100)
    unit_price_abs: DecimalValue = Field(default=Decimal("0.01"), ge=0)
    unit_price_pct: DecimalValue = Field(default=Decimal("0"), ge=0, le=100)
    quantity_abs: DecimalValue = Field(default=Decimal("0"), ge=0)
    quantity_pct: DecimalValue = Field(default=Decimal("0"), ge=0, le=100)


# --- Input -------------------------------------------------------------------------------


class _EngineDocument(StrictModel):
    document_id: UUID
    evidence: list[FieldEvidence] = Field(default_factory=list)


class InvoiceDocument(_EngineDocument):
    data: InvoiceData
    file_sha256: str | None = None


class PurchaseOrderDocument(_EngineDocument):
    data: PurchaseOrderData


class GoodsReceiptDocument(_EngineDocument):
    data: GoodsReceiptData


class PreviousInvoice(StrictModel):
    """An invoice from another batch, supplied so that duplicates can be detected."""

    batch_reference: str
    document_id: UUID
    vendor_name: str | None = None
    vendor_gstin: str | None = None
    invoice_number: str | None = None
    invoice_date: date | None = None
    total_amount: DecimalValue | None = None
    file_sha256: str | None = None


class LineMatchOverride(StrictModel):
    """A person's decision about one invoice or GRN line.

    `po_line_no=None` means the line must not be paired with any other line.
    """

    document_id: UUID
    line_no: int = Field(ge=1)
    po_line_no: int | None = Field(default=None, ge=1)


class ReconciliationInput(StrictModel):
    invoice: InvoiceDocument | None = None
    purchase_order: PurchaseOrderDocument | None = None
    goods_receipts: list[GoodsReceiptDocument] = Field(default_factory=list)
    previous_invoices: list[PreviousInvoice] = Field(default_factory=list)
    line_overrides: list[LineMatchOverride] = Field(default_factory=list)
    tolerances: Tolerances = Field(default_factory=Tolerances)
    default_currency: str = Field(default="INR", min_length=3, max_length=3)

    @model_validator(mode="after")
    def identifiers_are_unique(self) -> "ReconciliationInput":
        documents = [
            document
            for document in (self.invoice, self.purchase_order, *self.goods_receipts)
            if document is not None
        ]
        ids = [document.document_id for document in documents]
        if len(ids) != len(set(ids)):
            raise ValueError("Each document must have its own document_id.")
        for document in documents:
            numbers = [line.line_no for line in document.data.line_items]
            if len(numbers) != len(set(numbers)):
                raise ValueError(
                    f"Line numbers must be unique within document {document.document_id}."
                )
        return self


# --- Output ------------------------------------------------------------------------------


class SourceRef(StrictModel):
    """Points at the document and field behind a value. Page and method need evidence."""

    document_id: UUID
    document_type: DocumentType
    field: str
    page: int | None = None
    method: ExtractionMethod | None = None
    raw_text: str | None = None


class FieldCheck(StrictModel):
    """The outcome of one rule, with both values and the evidence behind them."""

    rule_id: str
    status: CheckStatus
    field: str
    line_key: str | None = None
    expected: str | None = None
    actual: str | None = None
    explanation: str
    sources: list[SourceRef] = Field(default_factory=list)
    # Shown to the user but ignored when deciding the overall status.
    informational: bool = False


class DiscrepancyItem(StrictModel):
    type: DiscrepancyType
    severity: Severity
    rule_id: str
    field: str
    line_key: str | None = None
    description: str
    expected_value: str | None = None
    actual_value: str | None = None
    source_refs: list[SourceRef] = Field(default_factory=list)
    suggested_action: str


class MatchMethod(StrEnum):
    MANUAL = "manual"
    ITEM_CODE = "item_code"
    DESCRIPTION = "description"
    # The two methods below always need a person to confirm the pairing.
    FUZZY = "fuzzy"
    AMBIGUOUS = "ambiguous"


class LineRef(StrictModel):
    document_id: UUID
    line_no: int


class LineSide(StrictModel):
    """What one document type says about an item, summed over its lines."""

    lines: list[LineRef]
    item_code: str | None = None
    description: str | None = None
    # None when any contributing line lacks the value.
    quantity: Decimal | None = None
    total_amount: Decimal | None = None
    # None when missing or when the lines disagree.
    unit: str | None = None
    unit_price: Decimal | None = None
    # How this side was paired. None for the side that started the row.
    match_method: MatchMethod | None = None


class LineComparison(StrictModel):
    line_key: str
    status: CheckStatus
    purchase_order: LineSide | None = None
    invoice: LineSide | None = None
    goods_receipt: LineSide | None = None


class ReconciliationOutcome(StrictModel):
    status: ResultStatus
    checks: list[FieldCheck]
    discrepancies: list[DiscrepancyItem]
    line_comparison: list[LineComparison]
    engine_version: str
