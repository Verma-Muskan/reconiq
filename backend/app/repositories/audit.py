from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, ReconciliationBatch


def record(
    session: Session,
    *,
    batch_id: UUID | None,
    entity_type: str,
    entity_id: UUID,
    action: str,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> None:
    session.add(
        AuditLog(
            batch_id=batch_id,
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            before=before,
            after=after,
        )
    )


def recent(session: Session, limit: int) -> list[tuple[AuditLog, str | None]]:
    """Latest entries with the batch reference, which is None for deleted batches."""
    rows = session.execute(
        select(AuditLog, ReconciliationBatch.reference)
        .outerjoin(ReconciliationBatch, ReconciliationBatch.id == AuditLog.batch_id)
        .order_by(AuditLog.created_at.desc(), AuditLog.id)
        .limit(limit)
    ).all()
    return [(row[0], row[1]) for row in rows]
