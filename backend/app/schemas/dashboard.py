from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class ActivityEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    batch_id: UUID | None
    entity_type: str
    action: str
    actor: str
    created_at: datetime
    batch_reference: str | None = None


class DashboardSummary(BaseModel):
    total_batches: int
    # Documents that belong to batches whose current result is "matched".
    matched_documents: int
    pending_reviews: int
    mismatches: int
    missing_document_batches: int
    recent_activity: list[ActivityEntry]
