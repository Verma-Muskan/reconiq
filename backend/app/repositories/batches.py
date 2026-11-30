from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.domain.enums import ResultStatus
from app.models import Document, ReconciliationBatch


def _with_document_count() -> Select[tuple[ReconciliationBatch, int]]:
    count = (
        select(func.count(Document.id))
        .where(Document.batch_id == ReconciliationBatch.id)
        .correlate(ReconciliationBatch)
        .scalar_subquery()
    )
    return select(ReconciliationBatch, count)


def add(session: Session, batch: ReconciliationBatch) -> None:
    session.add(batch)
    session.flush()


def get(session: Session, batch_id: UUID) -> tuple[ReconciliationBatch, int] | None:
    row = session.execute(
        _with_document_count().where(ReconciliationBatch.id == batch_id)
    ).one_or_none()
    return None if row is None else (row[0], row[1])


def get_for_update(session: Session, batch_id: UUID) -> ReconciliationBatch | None:
    return session.get(ReconciliationBatch, batch_id, with_for_update=True)


def list_page(
    session: Session, *, limit: int, offset: int, result_status: ResultStatus | None
) -> tuple[list[tuple[ReconciliationBatch, int]], int]:
    query = _with_document_count()
    total_query = select(func.count(ReconciliationBatch.id))
    if result_status is not None:
        condition = ReconciliationBatch.result_status == result_status
        query = query.where(condition)
        total_query = total_query.where(condition)
    rows = session.execute(
        query.order_by(ReconciliationBatch.created_at.desc(), ReconciliationBatch.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return [(row[0], row[1]) for row in rows], session.scalar(total_query) or 0


def delete(session: Session, batch: ReconciliationBatch) -> None:
    session.delete(batch)
