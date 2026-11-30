"""Records of the investigation agent: every run, tool call and proposal."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.domain.enums import AgentRunStatus, ProposalStatus, ProposalType
from app.models.base import Base, CreatedAtMixin, IdMixin, TimestampMixin, enum_type
from app.models.batch import ReconciliationBatch


class AgentRun(IdMixin, TimestampMixin, Base):
    __tablename__ = "agent_runs"

    batch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reconciliation_batches.id", ondelete="CASCADE"), index=True
    )
    discrepancy_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("discrepancies.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[AgentRunStatus] = mapped_column(
        enum_type(AgentRunStatus, "status"), default=AgentRunStatus.QUEUED
    )
    provider: Mapped[str] = mapped_column(String(30))
    model: Mapped[str] = mapped_column(String(100))
    finding: Mapped[str | None] = mapped_column(Text)
    suggested_action: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]

    batch: Mapped[ReconciliationBatch] = relationship(back_populates="agent_runs")
    steps: Mapped[list["AgentStep"]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="AgentStep.step_no",
    )
    proposals: Mapped[list["AgentProposal"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", passive_deletes=True
    )


class AgentStep(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "agent_steps"
    __table_args__ = (UniqueConstraint("run_id", "step_no"),)

    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_runs.id", ondelete="CASCADE"))
    step_no: Mapped[int]
    tool_name: Mapped[str] = mapped_column(String(60))
    arguments: Mapped[dict[str, Any]]
    output: Mapped[dict[str, Any] | None]
    error_message: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None]

    run: Mapped[AgentRun] = relationship(back_populates="steps")


class AgentProposal(IdMixin, TimestampMixin, Base):
    """A suggestion that has no effect until a person accepts it."""

    __tablename__ = "agent_proposals"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="CASCADE"), index=True
    )
    proposal_type: Mapped[ProposalType] = mapped_column(enum_type(ProposalType, "proposal_type"))
    payload: Mapped[dict[str, Any]]
    evidence: Mapped[list[Any]] = mapped_column(default=list)
    verified_in_source: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    status: Mapped[ProposalStatus] = mapped_column(
        enum_type(ProposalStatus, "status"), default=ProposalStatus.PENDING
    )
    decided_at: Mapped[datetime | None]

    run: Mapped[AgentRun] = relationship(back_populates="proposals")
