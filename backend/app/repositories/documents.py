from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import Document, ExtractedRecord


def get(session: Session, document_id: UUID) -> Document | None:
    return session.get(Document, document_id)


def list_for_batch(session: Session, batch_id: UUID) -> list[Document]:
    query = (
        select(Document)
        .where(Document.batch_id == batch_id)
        .order_by(Document.created_at, Document.original_filename, Document.id)
    )
    return list(session.scalars(query))


def get_record(session: Session, document_id: UUID) -> ExtractedRecord | None:
    query = (
        select(ExtractedRecord)
        .where(ExtractedRecord.document_id == document_id)
        .options(selectinload(ExtractedRecord.line_items))
    )
    return session.scalar(query)


def delete_record(session: Session, document_id: UUID) -> None:
    record = get_record(session, document_id)
    if record is not None:
        session.delete(record)
        session.flush()
