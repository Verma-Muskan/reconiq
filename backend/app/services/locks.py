from uuid import UUID

from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.domain.enums import BatchStatus
from app.models import ReconciliationBatch
from app.repositories import batches as repository


def lock_editable_batch(session: Session, batch_id: UUID) -> ReconciliationBatch:
    """Locks the batch row so that changes and processing cannot interleave."""
    batch = repository.get_for_update(session, batch_id)
    if batch is None:
        raise NotFoundError("Batch not found.")
    if batch.processing_status is BatchStatus.PROCESSING:
        raise ConflictError("The batch is being processed. Try again when it has finished.")
    return batch
