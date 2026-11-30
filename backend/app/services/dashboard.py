from sqlalchemy.orm import Session

from app.domain.enums import ResultStatus
from app.repositories import audit
from app.repositories import dashboard as repository
from app.schemas.dashboard import ActivityEntry, DashboardSummary


def get_summary(session: Session, *, activity_limit: int = 10) -> DashboardSummary:
    counts = repository.batch_counts_by_result(session)
    activity = [
        ActivityEntry.model_validate(entry).model_copy(update={"batch_reference": reference})
        for entry, reference in audit.recent(session, activity_limit)
    ]
    return DashboardSummary(
        total_batches=sum(counts.values()),
        matched_documents=repository.count_documents_in_matched_batches(session),
        pending_reviews=counts.get(ResultStatus.NEEDS_REVIEW, 0),
        mismatches=counts.get(ResultStatus.MISMATCH, 0),
        missing_document_batches=counts.get(ResultStatus.MISSING_DOCUMENT, 0),
        recent_activity=activity,
    )
