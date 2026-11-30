from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.domain.enums import BatchStatus, ResultStatus
from app.schemas.common import StrictModel
from app.schemas.reconciliation import Tolerances


class BatchCreate(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    tolerances: Tolerances = Field(default_factory=Tolerances)


class BatchRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    reference: str
    name: str
    processing_status: BatchStatus
    result_status: ResultStatus | None
    tolerances: Tolerances
    version: int
    document_count: int = 0
    created_at: datetime
    updated_at: datetime


class BatchList(BaseModel):
    items: list[BatchRead]
    total: int
    limit: int
    offset: int
