from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.enums import ResultStatus
from app.schemas.common import StrictModel
from app.schemas.documents import LineItem
from app.schemas.reconciliation import (
    DiscrepancyItem,
    FieldCheck,
    LineComparison,
    LineMatchOverride,
    Tolerances,
)


class RecordUpdate(StrictModel):
    """A person's corrections.

    Only the header fields supplied are changed; null clears a value. `line_items`, when
    supplied, replaces the whole list. A line keeps its `line_no`; new lines use new numbers.
    """

    version: int = Field(ge=1)
    header: dict[str, Any] = Field(default_factory=dict)
    line_items: list[LineItem] | None = None

    @model_validator(mode="after")
    def line_numbers_are_unique(self) -> "RecordUpdate":
        numbers = [line.line_no for line in self.line_items or []]
        if len(numbers) != len(set(numbers)):
            raise ValueError("Line numbers must be unique.")
        return self


class ReconcileRequest(StrictModel):
    tolerances: Tolerances | None = None


class LineMatchUpdate(StrictModel):
    """Replaces every manual pairing of the batch."""

    version: int = Field(ge=1)
    overrides: list[LineMatchOverride]

    @model_validator(mode="after")
    def one_decision_per_line(self) -> "LineMatchUpdate":
        lines = [(item.document_id, item.line_no) for item in self.overrides]
        if len(lines) != len(set(lines)):
            raise ValueError("Each line can have only one manual pairing.")
        return self


class DiscrepancyRead(DiscrepancyItem):
    id: UUID


class ResultRead(BaseModel):
    id: UUID
    batch_id: UUID
    # Send this back when changing line pairings.
    batch_version: int
    run_no: int
    status: ResultStatus
    engine_version: str
    created_at: datetime
    tolerances: Tolerances
    line_overrides: list[LineMatchOverride]
    checks: list[FieldCheck]
    line_comparison: list[LineComparison]
    discrepancies: list[DiscrepancyRead]


class RunSummary(BaseModel):
    run_no: int
    status: ResultStatus
    is_current: bool
    discrepancy_count: int
    engine_version: str
    created_at: datetime


class AuditEntryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    entity_type: str
    entity_id: UUID
    action: str
    actor: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    created_at: datetime


class HistoryRead(BaseModel):
    runs: list[RunSummary]
    audit: list[AuditEntryRead]
