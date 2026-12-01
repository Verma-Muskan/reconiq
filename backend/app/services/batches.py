import logging
import secrets
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.domain.enums import BatchStatus, ResultStatus
from app.models import ReconciliationBatch
from app.repositories import audit
from app.repositories import batches as repository
from app.schemas.batch import BatchCreate, BatchList, BatchRead
from app.services.storage import FileStorage

logger = logging.getLogger(__name__)


def _new_reference() -> str:
    return f"RQ-{datetime.now(UTC):%Y%m%d}-{secrets.token_hex(4).upper()}"


def _to_read(batch: ReconciliationBatch, document_count: int) -> BatchRead:
    return BatchRead.model_validate(batch).model_copy(update={"document_count": document_count})


def create_batch(session: Session, payload: BatchCreate) -> BatchRead:
    batch = ReconciliationBatch(
        reference=_new_reference(),
        name=payload.name,
        tolerances=payload.tolerances.model_dump(mode="json"),
    )
    repository.add(session, batch)
    audit.record(
        session,
        batch_id=batch.id,
        entity_type="batch",
        entity_id=batch.id,
        action="created",
        after={"reference": batch.reference, "name": batch.name},
    )
    session.commit()
    session.refresh(batch)
    logger.info("Created batch %s", batch.reference)
    return _to_read(batch, 0)


def get_batch(session: Session, batch_id: UUID) -> BatchRead:
    found = repository.get(session, batch_id)
    if found is None:
        raise NotFoundError("Batch not found.")
    return _to_read(*found)


def list_batches(
    session: Session, *, limit: int, offset: int, result_status: ResultStatus | None = None
) -> BatchList:
    rows, total = repository.list_page(
        session, limit=limit, offset=offset, result_status=result_status
    )
    return BatchList(
        items=[_to_read(*row) for row in rows], total=total, limit=limit, offset=offset
    )


def delete_batch(session: Session, storage: FileStorage, batch_id: UUID) -> None:
    batch = repository.get_for_update(session, batch_id)
    if batch is None:
        raise NotFoundError("Batch not found.")
    if batch.processing_status is BatchStatus.PROCESSING:
        raise ConflictError("The batch is being processed and cannot be deleted yet.")
    reference = batch.reference
    audit.record(
        session,
        batch_id=batch.id,
        entity_type="batch",
        entity_id=batch.id,
        action="deleted",
        before={"reference": reference, "name": batch.name},
    )
    repository.delete(session, batch)
    session.commit()
    # Files go only after the database change is durable.
    storage.delete_batch(batch_id)
    logger.info("Deleted batch %s", reference)
