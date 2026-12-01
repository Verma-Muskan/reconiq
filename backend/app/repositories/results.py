from datetime import date
from decimal import Decimal
from typing import NamedTuple
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.domain.enums import BatchStatus, DocumentType
from app.models import (
    AuditLog,
    Discrepancy,
    Document,
    ExtractedRecord,
    ReconciliationBatch,
    ReconciliationResult,
)


class InvoiceKey(NamedTuple):
    """The values by which two invoices can be recognised as duplicates."""

    number: str | None
    day: date | None
    total: Decimal | None
    sha256: str


def current(session: Session, batch_id: UUID) -> ReconciliationResult | None:
    query = (
        select(ReconciliationResult)
        .where(ReconciliationResult.batch_id == batch_id, ReconciliationResult.is_current)
        .options(selectinload(ReconciliationResult.discrepancies))
    )
    return session.scalar(query)


def next_run_number(session: Session, batch_id: UUID) -> int:
    query = select(func.max(ReconciliationResult.run_no)).where(
        ReconciliationResult.batch_id == batch_id
    )
    return (session.scalar(query) or 0) + 1


def runs(session: Session, batch_id: UUID) -> list[tuple[ReconciliationResult, int]]:
    count = (
        select(func.count(Discrepancy.id))
        .where(Discrepancy.result_id == ReconciliationResult.id)
        .correlate(ReconciliationResult)
        .scalar_subquery()
    )
    query = (
        select(ReconciliationResult, count)
        .where(ReconciliationResult.batch_id == batch_id)
        .order_by(ReconciliationResult.run_no.desc())
    )
    return [(row[0], row[1]) for row in session.execute(query)]


def audit_entries(session: Session, batch_id: UUID, limit: int) -> list[AuditLog]:
    query = (
        select(AuditLog)
        .where(AuditLog.batch_id == batch_id)
        .order_by(AuditLog.created_at.desc(), AuditLog.id)
        .limit(limit)
    )
    return list(session.scalars(query))


def _matching(keys: list[InvoiceKey]):
    conditions = []
    for key in keys:
        conditions.append(Document.sha256 == key.sha256)
        if key.number:
            conditions.append(ExtractedRecord.doc_number_norm == key.number)
        if key.day is not None and key.total is not None:
            conditions.append(
                and_(ExtractedRecord.doc_date == key.day, ExtractedRecord.total_amount == key.total)
            )
    return or_(*conditions)


def invoice_keys(session: Session, batch_id: UUID) -> list[InvoiceKey]:
    query = (
        select(
            ExtractedRecord.doc_number_norm,
            ExtractedRecord.doc_date,
            ExtractedRecord.total_amount,
            Document.sha256,
        )
        .select_from(Document)
        .outerjoin(ExtractedRecord, ExtractedRecord.document_id == Document.id)
        .where(Document.batch_id == batch_id, Document.doc_type == DocumentType.INVOICE)
    )
    return [InvoiceKey(*row) for row in session.execute(query)]


def earlier_invoices(
    session: Session, invoice: Document, key: InvoiceKey
) -> list[tuple[Document, ExtractedRecord | None, str]]:
    """Invoices in other batches, uploaded before this one, that could be the same."""
    query = (
        select(Document, ExtractedRecord, ReconciliationBatch.reference)
        .join(ReconciliationBatch, ReconciliationBatch.id == Document.batch_id)
        .outerjoin(ExtractedRecord, ExtractedRecord.document_id == Document.id)
        .where(
            Document.batch_id != invoice.batch_id,
            Document.doc_type == DocumentType.INVOICE,
            or_(
                Document.created_at < invoice.created_at,
                and_(Document.created_at == invoice.created_at, Document.id < invoice.id),
            ),
            _matching([key]),
        )
        .order_by(Document.created_at, Document.id)
    )
    return [(row[0], row[1], row[2]) for row in session.execute(query)]


def batches_sharing(session: Session, keys: list[InvoiceKey], excluding: UUID) -> list[UUID]:
    """Other reconciled batches whose duplicate check may depend on these invoices."""
    if not keys:
        return []
    query = (
        select(Document.batch_id)
        .join(ReconciliationBatch, ReconciliationBatch.id == Document.batch_id)
        .outerjoin(ExtractedRecord, ExtractedRecord.document_id == Document.id)
        .where(
            Document.batch_id != excluding,
            Document.doc_type == DocumentType.INVOICE,
            ReconciliationBatch.result_status.is_not(None),
            ReconciliationBatch.processing_status != BatchStatus.PROCESSING,
            _matching(keys),
        )
        .distinct()
        .order_by(Document.batch_id)
    )
    return list(session.scalars(query))
