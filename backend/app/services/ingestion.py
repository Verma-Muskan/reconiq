"""Accepting, removing and retyping uploaded documents."""

import hashlib
import logging
import unicodedata
from uuid import UUID

import pymupdf
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import NotFoundError
from app.domain.enums import BatchStatus, DocumentStatus, DocumentType, TypeSource
from app.models import Document
from app.repositories import audit
from app.repositories import batches as batch_repository
from app.repositories import documents as repository
from app.repositories import results as result_repository
from app.schemas.document_api import DocumentRead, RejectedFile, UploadResult
from app.services import reconciliation
from app.services.locks import lock_editable_batch
from app.services.storage import FileStorage

logger = logging.getLogger(__name__)

MAX_DOCUMENTS_PER_BATCH = 20
MAX_IMAGE_PIXELS = 40_000_000
# The type is decided by the file's first bytes, not by its name.
_SIGNATURES = (
    (b"%PDF-", "application/pdf", ".pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
    (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
)


class _Rejected(Exception):
    pass


def clean_filename(name: str | None) -> str:
    """For display only. The file is stored under a generated name."""
    name = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(char for char in name if unicodedata.category(char)[0] != "C").strip()
    return name[-255:] or "document"


def _inspect(content: bytes, settings: Settings) -> tuple[str, str, int]:
    """Returns MIME type, extension and page count, or raises with the reason."""
    if not content:
        raise _Rejected("The file is empty.")
    if len(content) > settings.max_upload_mb * 1024 * 1024:
        raise _Rejected(f"The file is larger than {settings.max_upload_mb} MB.")
    match = next((item for item in _SIGNATURES if content.startswith(item[0])), None)
    if match is None:
        raise _Rejected("Only PDF, PNG and JPEG files are supported.")
    _, mime_type, extension = match

    if mime_type != "application/pdf":
        try:
            profile = pymupdf.image_profile(content)
        except Exception as error:
            raise _Rejected("The image is damaged.") from error
        if not profile:
            raise _Rejected("The image is damaged.")
        if profile["width"] * profile["height"] > MAX_IMAGE_PIXELS:
            raise _Rejected("The image has too many pixels.")
    try:
        with pymupdf.open(stream=content, filetype=extension[1:]) as document:
            if document.needs_pass:
                raise _Rejected("The PDF is password protected.")
            pages = document.page_count
    except _Rejected:
        raise
    except Exception as error:
        raise _Rejected("The file is damaged or is not a readable document.") from error
    if pages < 1:
        raise _Rejected("The file has no pages.")
    if pages > settings.max_pages_per_document:
        raise _Rejected(f"The file has more than {settings.max_pages_per_document} pages.")
    return mime_type, extension, pages


def add_documents(
    session: Session,
    storage: FileStorage,
    settings: Settings,
    batch_id: UUID,
    uploads: list[tuple[str | None, bytes]],
) -> UploadResult:
    batch = lock_editable_batch(session, batch_id)
    existing = repository.list_for_batch(session, batch_id)
    hashes = {document.sha256 for document in existing}
    created: list[Document] = []
    rejected: list[RejectedFile] = []
    try:
        for raw_name, content in uploads:
            name = clean_filename(raw_name)
            try:
                if len(existing) + len(created) >= MAX_DOCUMENTS_PER_BATCH:
                    raise _Rejected(
                        f"A batch can hold at most {MAX_DOCUMENTS_PER_BATCH} documents."
                    )
                mime_type, extension, pages = _inspect(content, settings)
                digest = hashlib.sha256(content).hexdigest()
                if digest in hashes:
                    raise _Rejected("This file is already in the batch.")
            except _Rejected as reason:
                rejected.append(RejectedFile(filename=name, reason=str(reason)))
                continue
            document = Document(
                batch_id=batch_id,
                original_filename=name,
                storage_path=storage.save(batch_id, extension, content),
                mime_type=mime_type,
                size_bytes=len(content),
                sha256=digest,
                page_count=pages,
            )
            hashes.add(digest)
            created.append(document)
            session.add(document)
            session.flush()
            audit.record(
                session,
                batch_id=batch_id,
                entity_type="document",
                entity_id=document.id,
                action="uploaded",
                after={"filename": name},
            )
        if created:
            batch.processing_status = BatchStatus.DRAFT
            # The stored result does not cover the new files.
            reconciliation.sync_result(session, batch, settings)
        session.commit()
    except Exception:
        for document in created:
            storage.delete(document.storage_path)
        raise
    for document in created:
        session.refresh(document)
    return UploadResult(
        created=[DocumentRead.model_validate(document) for document in created],
        rejected=rejected,
    )


def _find(session: Session, document_id: UUID) -> Document:
    document = repository.get(session, document_id)
    if document is None:
        raise NotFoundError("Document not found.")
    return document


def get_document(session: Session, document_id: UUID) -> DocumentRead:
    return DocumentRead.model_validate(_find(session, document_id))


def list_documents(session: Session, batch_id: UUID) -> list[DocumentRead]:
    if batch_repository.get(session, batch_id) is None:
        raise NotFoundError("Batch not found.")
    return [
        DocumentRead.model_validate(document)
        for document in repository.list_for_batch(session, batch_id)
    ]


def delete_document(
    session: Session, storage: FileStorage, settings: Settings, document_id: UUID
) -> None:
    document = _find(session, document_id)
    batch = lock_editable_batch(session, document.batch_id)
    path, name = document.storage_path, document.original_filename
    doc_type = document.doc_type
    invoice_keys = result_repository.invoice_keys(session, batch.id)
    reconciliation.drop_line_matches(batch, document.id)
    if doc_type is DocumentType.PURCHASE_ORDER:
        reconciliation.drop_order_line_matches(batch, None)
    audit.record(
        session,
        batch_id=batch.id,
        entity_type="document",
        entity_id=document.id,
        action="removed",
        before={"filename": name},
    )
    session.delete(document)
    session.flush()
    if not repository.list_for_batch(session, batch.id):
        batch.processing_status = BatchStatus.DRAFT
    reconciliation.sync_result(session, batch, settings)
    if doc_type is DocumentType.INVOICE:
        reconciliation.refresh_related(session, batch.id, invoice_keys, settings)
    session.commit()
    storage.delete(path)


def set_document_type(
    session: Session, document_id: UUID, doc_type: DocumentType, settings: Settings
) -> DocumentRead:
    """A person's choice of type. The document must then be processed again."""
    document = _find(session, document_id)
    batch = lock_editable_batch(session, document.batch_id)
    before = document.doc_type
    source = TypeSource.AUTO if doc_type is DocumentType.UNKNOWN else TypeSource.USER
    if (before, document.type_source) != (doc_type, source):
        invoice_keys = result_repository.invoice_keys(session, batch.id)
        reconciliation.drop_line_matches(batch, document.id)
        if before is DocumentType.PURCHASE_ORDER:
            reconciliation.drop_order_line_matches(batch, None)
        repository.delete_record(session, document.id)
        session.expire(document, ["record"])
        document.doc_type = doc_type
        document.type_source = source
        document.processing_status = DocumentStatus.UPLOADED
        document.stage = None
        document.error_message = None
        batch.processing_status = BatchStatus.DRAFT
        audit.record(
            session,
            batch_id=batch.id,
            entity_type="document",
            entity_id=document.id,
            action="type_changed",
            before={"doc_type": before.value},
            after={"doc_type": doc_type.value},
        )
        reconciliation.sync_result(session, batch, settings)
        if before is DocumentType.INVOICE:
            reconciliation.refresh_related(session, batch.id, invoice_keys, settings)
    session.commit()
    session.refresh(document)
    return DocumentRead.model_validate(document)
