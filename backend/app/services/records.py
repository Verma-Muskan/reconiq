"""Storing and reading extracted data."""

from uuid import UUID

from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.domain.enums import DocumentType
from app.domain.reconciliation import normalize
from app.extraction.extractor import Extraction
from app.models import Document, ExtractedLineItem, ExtractedRecord
from app.repositories import documents as repository
from app.schemas.document_api import RecordRead
from app.schemas.documents import DocumentData
from app.services.record_data import load_evidence, load_lines

_NUMBER_AND_DATE = {
    DocumentType.INVOICE: ("invoice_number", "invoice_date"),
    DocumentType.PURCHASE_ORDER: ("po_number", "po_date"),
    DocumentType.GOODS_RECEIPT: ("grn_number", "grn_date"),
}


def _limited(value: str | None, length: int) -> str | None:
    return value[:length] if value else value


def set_search_columns(record: ExtractedRecord, doc_type: DocumentType, data: DocumentData) -> None:
    """Normalised copies used to find duplicates. Call after every change to the data."""
    number_field, date_field = _NUMBER_AND_DATE[doc_type]
    record.doc_number_norm = _limited(normalize.identifier(getattr(data, number_field)), 100)
    record.vendor_norm = _limited(normalize.vendor_name(data.vendor_name), 255)
    record.po_number_norm = _limited(normalize.identifier(getattr(data, "po_number", None)), 100)
    record.doc_date = getattr(data, date_field)
    record.total_amount = getattr(data, "total_amount", None)


def save_record(session: Session, document: Document, extraction: Extraction) -> None:
    repository.delete_record(session, document.id)
    data = extraction.data
    evidence = [item.model_dump(mode="json") for item in extraction.evidence]

    def line_evidence(line_no: int) -> list:
        prefix = f"line_items[{line_no}]."
        return [item for item in evidence if item["field"].startswith(prefix)]

    record = ExtractedRecord(
        document_id=document.id,
        header=data.model_dump(mode="json", exclude={"line_items"}),
        original_payload=data.model_dump(mode="json"),
        evidence=[item for item in evidence if not item["field"].startswith("line_items[")],
        validation_issues=[issue.model_dump(mode="json") for issue in extraction.issues],
        line_items=[
            ExtractedLineItem(**line.model_dump(), evidence=line_evidence(line.line_no))
            for line in data.line_items
        ],
    )
    set_search_columns(record, document.doc_type, data)
    session.add(record)


def get_record(session: Session, document_id: UUID) -> RecordRead:
    document = repository.get(session, document_id)
    if document is None:
        raise NotFoundError("Document not found.")
    record = repository.get_record(session, document_id)
    if record is None:
        raise NotFoundError("This document has no extracted data yet.")
    return RecordRead(
        document_id=document_id,
        doc_type=document.doc_type,
        header=record.header,
        line_items=load_lines(record),
        evidence=load_evidence(record),
        validation_issues=record.validation_issues,
        version=record.version,
    )
