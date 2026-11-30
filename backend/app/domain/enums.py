"""Vocabulary shared by the database, API schemas and reconciliation engine."""

from enum import StrEnum


class DocumentType(StrEnum):
    INVOICE = "invoice"
    PURCHASE_ORDER = "purchase_order"
    GOODS_RECEIPT = "goods_receipt"
    UNKNOWN = "unknown"


class TypeSource(StrEnum):
    AUTO = "auto"
    USER = "user"


class ExtractionMethod(StrEnum):
    PDF_TEXT = "pdf_text"
    OCR = "ocr"
    LLM = "llm"
    MANUAL = "manual"


class BatchStatus(StrEnum):
    """Where a batch is in the processing workflow."""

    DRAFT = "draft"
    PROCESSING = "processing"
    PROCESSED = "processed"
    FAILED = "failed"


class DocumentStatus(StrEnum):
    UPLOADED = "uploaded"
    PROCESSING = "processing"
    PROCESSED = "processed"
    FAILED = "failed"


class ProcessingStage(StrEnum):
    UPLOADING = "uploading"
    CLASSIFICATION = "classification"
    EXTRACTION = "extraction"
    VALIDATION = "validation"
    RECONCILIATION = "reconciliation"


class ResultStatus(StrEnum):
    """Overall reconciliation outcome. It informs a person; it never approves anything."""

    MATCHED = "matched"
    NEEDS_REVIEW = "needs_review"
    MISMATCH = "mismatch"
    MISSING_DOCUMENT = "missing_document"


class CheckStatus(StrEnum):
    MATCHED = "matched"
    NEEDS_REVIEW = "needs_review"
    MISMATCH = "mismatch"
    MISSING = "missing"


class DiscrepancyType(StrEnum):
    MISSING_DOCUMENT = "missing_document"
    VENDOR_MISMATCH = "vendor_mismatch"
    PO_NUMBER_MISMATCH = "po_number_mismatch"
    CURRENCY_MISMATCH = "currency_mismatch"
    INVOICE_AMOUNT_MISMATCH = "invoice_amount_mismatch"
    TAX_MISMATCH = "tax_mismatch"
    QUANTITY_MISMATCH = "quantity_mismatch"
    UNIT_PRICE_MISMATCH = "unit_price_mismatch"
    DUPLICATE_INVOICE = "duplicate_invoice"
    MISSING_OR_INVALID_FIELD = "missing_or_invalid_field"
    UNMATCHED_LINE_ITEM = "unmatched_line_item"


class Severity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class AgentRunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class ProposalType(StrEnum):
    FIELD_CORRECTION = "field_correction"
    VENDOR_MESSAGE = "vendor_message"


class ProposalStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
