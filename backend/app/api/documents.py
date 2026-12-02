import math
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, File, Path, Response, UploadFile, status
from fastapi.responses import FileResponse

from app.api.deps import PipelineDep, SessionDep, SessionFactoryDep, SettingsDep, StorageDep
from app.core.errors import AppError, NotFoundError, UnprocessableError
from app.extraction.errors import DocumentError
from app.extraction.text_source import preview_page
from app.models import Document
from app.schemas.document_api import (
    DocumentRead,
    DocumentTypeUpdate,
    ProcessingStatusRead,
    RecordRead,
    UploadResult,
)
from app.schemas.result_api import RecordUpdate
from app.services import corrections, ingestion, processing, records

router = APIRouter(tags=["documents"])

PREVIEW_DPI = 110


@router.post(
    "/batches/{batch_id}/documents",
    response_model=UploadResult,
    status_code=status.HTTP_201_CREATED,
)
def upload_documents(
    batch_id: UUID,
    files: Annotated[list[UploadFile], File()],
    session: SessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    response: Response,
) -> UploadResult:
    if len(files) > ingestion.MAX_DOCUMENTS_PER_BATCH:
        raise AppError(f"Upload at most {ingestion.MAX_DOCUMENTS_PER_BATCH} files at a time.")
    # Read one byte past the limit, so oversized files are detected without loading them.
    limit = settings.max_upload_mb * 1024 * 1024 + 1
    uploads = [(file.filename, file.file.read(limit)) for file in files]
    result = ingestion.add_documents(session, storage, settings, batch_id, uploads)
    if not result.created:
        response.status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    return result


@router.get("/batches/{batch_id}/documents", response_model=list[DocumentRead])
def list_documents(batch_id: UUID, session: SessionDep) -> list[DocumentRead]:
    return ingestion.list_documents(session, batch_id)


@router.post(
    "/batches/{batch_id}/process",
    response_model=ProcessingStatusRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def process_batch(
    batch_id: UUID,
    background: BackgroundTasks,
    session: SessionDep,
    session_factory: SessionFactoryDep,
    storage: StorageDep,
    pipeline: PipelineDep,
    settings: SettingsDep,
) -> ProcessingStatusRead:
    """Reads the documents in the background, then reconciles them."""
    result = processing.start(session, settings, batch_id)
    background.add_task(processing.run, session_factory, storage, pipeline, batch_id)
    return result


@router.get("/batches/{batch_id}/status", response_model=ProcessingStatusRead)
def processing_status(batch_id: UUID, session: SessionDep) -> ProcessingStatusRead:
    return processing.get_status(session, batch_id)


@router.get("/documents/{document_id}", response_model=DocumentRead)
def get_document(document_id: UUID, session: SessionDep) -> DocumentRead:
    return ingestion.get_document(session, document_id)


@router.patch("/documents/{document_id}", response_model=DocumentRead)
def set_document_type(
    document_id: UUID, payload: DocumentTypeUpdate, session: SessionDep, settings: SettingsDep
) -> DocumentRead:
    return ingestion.set_document_type(session, document_id, payload.doc_type, settings)


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    document_id: UUID, session: SessionDep, storage: StorageDep, settings: SettingsDep
) -> None:
    ingestion.delete_document(session, storage, settings, document_id)


def _stored_file(session: SessionDep, storage: StorageDep, document_id: UUID):
    document = session.get(Document, document_id)
    if document is None:
        raise NotFoundError("Document not found.")
    path = storage.path(document.storage_path)
    if not path.is_file():
        raise NotFoundError("The stored file is missing.")
    return document, path


@router.get("/documents/{document_id}/file", response_class=FileResponse)
def download_document(document_id: UUID, session: SessionDep, storage: StorageDep):
    document, path = _stored_file(session, storage, document_id)
    return FileResponse(
        path,
        media_type=document.mime_type,
        filename=document.original_filename,
        headers={"X-Content-Type-Options": "nosniff"},
    )


def _parse_area(text: str | None) -> tuple[float, float, float, float] | None:
    if text is None:
        return None
    try:
        values = tuple(float(part) for part in text.split(","))
    except ValueError:
        values = ()
    if len(values) != 4 or not all(math.isfinite(v) and abs(v) < 100_000 for v in values):
        raise UnprocessableError("highlight must be four numbers: x0,y0,x1,y1.")
    return values


@router.get("/documents/{document_id}/pages/{page_number}", response_class=Response)
def page_image(
    document_id: UUID,
    page_number: Annotated[int, Path(ge=1)],
    session: SessionDep,
    storage: StorageDep,
    highlight: str | None = None,
) -> Response:
    """The page as an image, optionally marking where a value was found."""
    _, path = _stored_file(session, storage, document_id)
    area = _parse_area(highlight)
    try:
        image = preview_page(path, page_number, PREVIEW_DPI, area)
    except DocumentError as error:
        raise NotFoundError(str(error)) from error
    if image is None:
        raise NotFoundError("The document does not have that page.")
    return Response(image, media_type="image/png")


@router.get("/documents/{document_id}/record", response_model=RecordRead)
def get_record(document_id: UUID, session: SessionDep) -> RecordRead:
    return records.get_record(session, document_id)


@router.put("/documents/{document_id}/record", response_model=RecordRead)
def correct_record(
    document_id: UUID, payload: RecordUpdate, session: SessionDep, settings: SettingsDep
) -> RecordRead:
    """Saves corrections and recalculates the reconciliation."""
    return corrections.update_record(session, document_id, payload, settings)
