from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.domain.enums import AgentRunStatus
from app.models import (
    AgentProposal,
    AgentRun,
    Discrepancy,
    Document,
    ExtractedRecord,
    ReconciliationBatch,
)

_LOADED = (selectinload(AgentRun.steps), selectinload(AgentRun.proposals))


def get_run(session: Session, run_id: UUID) -> AgentRun | None:
    return session.scalar(select(AgentRun).where(AgentRun.id == run_id).options(*_LOADED))


def get_proposal(session: Session, proposal_id: UUID) -> AgentProposal | None:
    return session.scalar(
        select(AgentProposal)
        .where(AgentProposal.id == proposal_id)
        .options(selectinload(AgentProposal.run))
        .with_for_update()
    )


def runs_for_discrepancies(session: Session, discrepancy_ids: list[UUID]) -> list[AgentRun]:
    if not discrepancy_ids:
        return []
    query = (
        select(AgentRun)
        .where(AgentRun.discrepancy_id.in_(discrepancy_ids))
        .options(*_LOADED)
        .order_by(AgentRun.created_at.desc(), AgentRun.id)
    )
    return list(session.scalars(query))


def active_run(session: Session, discrepancy_id: UUID) -> AgentRun | None:
    return session.scalar(
        select(AgentRun).where(
            AgentRun.discrepancy_id == discrepancy_id,
            AgentRun.status.in_([AgentRunStatus.QUEUED, AgentRunStatus.RUNNING]),
        )
    )


def get_discrepancy(session: Session, discrepancy_id: UUID) -> Discrepancy | None:
    return session.scalar(
        select(Discrepancy)
        .where(Discrepancy.id == discrepancy_id)
        .options(selectinload(Discrepancy.result))
    )


def related_documents(
    session: Session, batch_id: UUID, numbers: list[str], po_numbers: list[str]
) -> list[tuple[str, Document, ExtractedRecord]]:
    """Documents in other batches that carry one of these document or PO numbers."""
    conditions = []
    if numbers:
        conditions.append(ExtractedRecord.doc_number_norm.in_(numbers))
    if po_numbers:
        conditions.append(ExtractedRecord.po_number_norm.in_(po_numbers))
        conditions.append(ExtractedRecord.doc_number_norm.in_(po_numbers))
    if not conditions:
        return []
    query = (
        select(ReconciliationBatch.reference, Document, ExtractedRecord)
        .join(Document, Document.batch_id == ReconciliationBatch.id)
        .join(ExtractedRecord, ExtractedRecord.document_id == Document.id)
        .where(ReconciliationBatch.id != batch_id, or_(*conditions))
        .order_by(ReconciliationBatch.created_at.desc(), Document.id)
        .limit(10)
    )
    return [(row[0], row[1], row[2]) for row in session.execute(query)]


def interrupted(session: Session) -> list[AgentRun]:
    return list(
        session.scalars(
            select(AgentRun).where(
                AgentRun.status.in_([AgentRunStatus.QUEUED, AgentRunStatus.RUNNING])
            )
        )
    )
