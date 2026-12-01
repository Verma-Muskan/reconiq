from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.domain.enums import (
    BatchStatus,
    DocumentStatus,
    DocumentType,
    ProcessingStage,
    ResultStatus,
    TypeSource,
)
from app.schemas.common import StrictModel
from app.schemas.documents import FieldEvidence, LineItem
from app.schemas.extraction import ValidationIssue


class DocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    batch_id: UUID
    original_filename: str
    mime_type: str
    size_bytes: int
    page_count: int | None
    doc_type: DocumentType
    type_source: TypeSource
    processing_status: DocumentStatus
    stage: ProcessingStage | None
    error_message: str | None
    created_at: datetime


class RejectedFile(BaseModel):
    filename: str
    reason: str


class UploadResult(BaseModel):
    created: list[DocumentRead]
    rejected: list[RejectedFile]


class DocumentTypeUpdate(StrictModel):
    """`unknown` asks for automatic classification again."""

    doc_type: DocumentType


class ProcessingStatusRead(BaseModel):
    batch_id: UUID
    processing_status: BatchStatus
    result_status: ResultStatus | None
    # Why a processed batch has no result, for example two invoices.
    reconciliation_blocked: str | None = None
    documents: list[DocumentRead]


class RecordRead(BaseModel):
    document_id: UUID
    doc_type: DocumentType
    header: dict[str, Any]
    line_items: list[LineItem]
    evidence: list[FieldEvidence]
    validation_issues: list[ValidationIssue]
    version: int
