"""Structured content of the three business documents.

Every business field is optional so that incomplete documents can still be stored.
Which fields are required is decided by validation, which reports each gap.
"""

from datetime import date
from uuid import UUID

from pydantic import Field

from app.domain.enums import ExtractionMethod
from app.schemas.common import DecimalValue, StrictModel


class FieldEvidence(StrictModel):
    """Where a value came from."""

    document_id: UUID
    field: str
    page: int | None = Field(default=None, ge=1)
    method: ExtractionMethod
    raw_text: str | None = None
    bbox: tuple[float, float, float, float] | None = None
    # Stored only when the extraction provider supplies it.
    confidence: float | None = Field(default=None, ge=0, le=1)


class LineItem(StrictModel):
    line_no: int = Field(ge=1)
    item_code: str | None = Field(default=None, max_length=100)
    description: str | None = None
    hsn_sac: str | None = Field(default=None, max_length=20)
    # For a goods receipt this is the received quantity.
    quantity: DecimalValue | None = None
    unit: str | None = Field(default=None, max_length=30)
    unit_price: DecimalValue | None = None
    total_amount: DecimalValue | None = None


class DocumentData(StrictModel):
    vendor_name: str | None = None
    vendor_gstin: str | None = Field(default=None, max_length=20)
    line_items: list[LineItem] = Field(default_factory=list)


class CommercialDocumentData(DocumentData):
    """Fields shared by documents that carry money."""

    vendor_id: str | None = None
    buyer_gstin: str | None = Field(default=None, max_length=20)
    # None means the document did not state a currency.
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    subtotal: DecimalValue | None = None
    # Total tax, with the GST breakdown below when the document shows it.
    tax: DecimalValue | None = None
    cgst: DecimalValue | None = None
    sgst: DecimalValue | None = None
    igst: DecimalValue | None = None
    round_off: DecimalValue | None = None
    total_amount: DecimalValue | None = None


class InvoiceData(CommercialDocumentData):
    invoice_number: str | None = None
    invoice_date: date | None = None
    po_number: str | None = None


class PurchaseOrderData(CommercialDocumentData):
    po_number: str | None = None
    po_date: date | None = None


class GoodsReceiptData(DocumentData):
    grn_number: str | None = None
    grn_date: date | None = None
    po_number: str | None = None
    total_received_quantity: DecimalValue | None = None
