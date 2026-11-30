from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.domain.enums import ResultStatus
from app.models import Document, ReconciliationBatch


def batch_counts_by_result(session: Session) -> dict[ResultStatus | None, int]:
    rows = session.execute(
        select(ReconciliationBatch.result_status, func.count(ReconciliationBatch.id)).group_by(
            ReconciliationBatch.result_status
        )
    ).all()
    return {row[0]: row[1] for row in rows}


def count_documents_in_matched_batches(session: Session) -> int:
    query = (
        select(func.count(Document.id))
        .join(ReconciliationBatch, ReconciliationBatch.id == Document.batch_id)
        .where(ReconciliationBatch.result_status == ResultStatus.MATCHED)
    )
    return session.scalar(query) or 0
