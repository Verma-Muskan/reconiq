"""Runs the pipeline over a batch in the background and records progress.

Progress is stored in the database, so it survives page reloads. There is one server
process; work interrupted by a restart is marked as failed and can be retried.
"""

import logging
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError
from app.domain.enums import BatchStatus, DocumentStatus, DocumentType, TypeSource
from app.extraction.errors import DocumentError
from app.models import Document, ReconciliationBatch
from app.repositories import audit
from app.repositories import batches as batch_repository
from app.repositories import documents as repository
from app.repositories import results as result_repository
from app.schemas.document_api import DocumentRead, ProcessingStatusRead
from app.services import reconciliation
from app.services.locks import lock_editable_batch
from app.services.pipeline import DocumentPipeline
from app.services.records import save_record
from app.services.storage import FileStorage

logger = logging.getLogger(__name__)

INTERRUPTED = "Processing was interrupted. Process the batch again."
UNEXPECTED = "An unexpected error occurred. See the server log."


def get_status(session: Session, batch_id: UUID) -> ProcessingStatusRead:
    found = batch_repository.get(session, batch_id)
    if found is None:
        raise NotFoundError("Batch not found.")
    batch = found[0]
    documents = repository.list_for_batch(session, batch_id)
    blocked = None
    finished = batch.processing_status in (BatchStatus.PROCESSED, BatchStatus.FAILED)
    if finished and batch.result_status is None:
        blocked = reconciliation.blocking_reason(documents)
    return ProcessingStatusRead(
        batch_id=batch_id,
        processing_status=batch.processing_status,
        result_status=batch.result_status,
        reconciliation_blocked=blocked,
        documents=[DocumentRead.model_validate(document) for document in documents],
    )


def start(session: Session, settings: Settings, batch_id: UUID) -> ProcessingStatusRead:
    """Claims the batch. Documents already processed are left alone."""
    batch = lock_editable_batch(session, batch_id)
    documents = repository.list_for_batch(session, batch_id)
    pending = [d for d in documents if d.processing_status is not DocumentStatus.PROCESSED]
    if not documents:
        raise ConflictError("Upload documents before processing.")
    if not pending:
        raise ConflictError("Every document in this batch has already been processed.")
    batch.processing_status = BatchStatus.PROCESSING
    for document in pending:
        document.processing_status = DocumentStatus.PROCESSING
        document.stage = None
        document.error_message = None
    # Withdraw any earlier result while the documents are being read.
    reconciliation.sync_result(session, batch, settings)
    session.commit()
    return get_status(session, batch_id)


def _process_document(
    session: Session, storage: FileStorage, pipeline: DocumentPipeline, document_id: UUID
) -> None:
    document = session.get_one(Document, document_id)

    def set_stage(stage) -> None:
        document.stage = stage
        session.commit()

    def set_type(doc_type: DocumentType) -> None:
        document.doc_type = doc_type
        session.commit()

    try:
        analysis = pipeline.analyse(
            storage.path(document.storage_path),
            document.mime_type,
            document.id,
            document.doc_type if document.type_source is TypeSource.USER else None,
            set_stage,
            set_type,
        )
        save_record(session, document, analysis.extraction)
        document.processing_status = DocumentStatus.PROCESSED
        document.stage = None
        session.commit()
    except Exception as error:
        session.rollback()
        if isinstance(error, DocumentError):
            message = str(error)
        else:
            message = UNEXPECTED
            logger.exception("Processing failed for document %s", document_id)
        document = session.get_one(Document, document_id)
        document.processing_status = DocumentStatus.FAILED
        document.error_message = message
        session.commit()


def run(
    session_factory: sessionmaker[Session],
    storage: FileStorage,
    pipeline: DocumentPipeline,
    batch_id: UUID,
) -> None:
    try:
        with session_factory() as session:
            ids = session.scalars(
                select(Document.id)
                .where(
                    Document.batch_id == batch_id,
                    Document.processing_status == DocumentStatus.PROCESSING,
                )
                .order_by(Document.created_at, Document.id)
            ).all()
        for document_id in ids:
            with session_factory() as session:
                _process_document(session, storage, pipeline, document_id)
    finally:
        _finish(session_factory, pipeline.settings, batch_id)


def _reconcile(session: Session, batch: ReconciliationBatch, settings: Settings) -> None:
    """A failure here must not leave the batch locked or lose the extracted data."""
    try:
        with session.begin_nested():
            reconciliation.sync_result(session, batch, settings)
            keys = result_repository.invoice_keys(session, batch.id)
            reconciliation.refresh_related(session, batch.id, keys, settings)
    except Exception:
        logger.exception("Reconciliation failed for batch %s", batch.id)
        batch.processing_status = BatchStatus.FAILED


def _finish(session_factory: sessionmaker[Session], settings: Settings, batch_id: UUID) -> None:
    """Always releases the batch, so it can never stay locked in `processing`."""
    with session_factory() as session:
        batch = session.get(ReconciliationBatch, batch_id, with_for_update=True)
        if batch is None:
            return
        documents = repository.list_for_batch(session, batch_id)
        for document in documents:
            if document.processing_status is DocumentStatus.PROCESSING:
                document.processing_status = DocumentStatus.FAILED
                document.error_message = INTERRUPTED
        failed = sum(d.processing_status is DocumentStatus.FAILED for d in documents)
        batch.processing_status = BatchStatus.FAILED if failed else BatchStatus.PROCESSED
        audit.record(
            session,
            batch_id=batch_id,
            entity_type="batch",
            entity_id=batch_id,
            action="processed",
            after={"documents": len(documents), "failed": failed},
        )
        session.flush()
        _reconcile(session, batch, settings)
        session.commit()


def recover_interrupted(session: Session) -> int:
    """Called at startup: nothing can still be running in a new process."""
    session.execute(
        update(Document)
        .where(Document.processing_status == DocumentStatus.PROCESSING)
        .values(processing_status=DocumentStatus.FAILED, error_message=INTERRUPTED)
    )
    result = session.execute(
        update(ReconciliationBatch)
        .where(ReconciliationBatch.processing_status == BatchStatus.PROCESSING)
        .values(processing_status=BatchStatus.FAILED)
    )
    session.commit()
    return result.rowcount
