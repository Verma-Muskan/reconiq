from typing import TYPE_CHECKING, Any

from sqlalchemy import String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.domain.enums import BatchStatus, ResultStatus
from app.models.base import Base, IdMixin, TimestampMixin, enum_type

if TYPE_CHECKING:
    from app.models.agent import AgentRun
    from app.models.document import Document
    from app.models.result import ReconciliationResult


class ReconciliationBatch(IdMixin, TimestampMixin, Base):
    __tablename__ = "reconciliation_batches"

    reference: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    processing_status: Mapped[BatchStatus] = mapped_column(
        enum_type(BatchStatus, "processing_status"), default=BatchStatus.DRAFT, index=True
    )
    # NULL until the batch has been reconciled at least once.
    result_status: Mapped[ResultStatus | None] = mapped_column(
        enum_type(ResultStatus, "result_status"), index=True
    )
    tolerances: Mapped[dict[str, Any]]
    line_match_overrides: Mapped[list[Any]] = mapped_column(
        default=list, server_default=text("'[]'::jsonb")
    )
    version: Mapped[int] = mapped_column(default=1, server_default=text("1"))

    documents: Mapped[list["Document"]] = relationship(
        back_populates="batch", cascade="all, delete-orphan", passive_deletes=True
    )
    results: Mapped[list["ReconciliationResult"]] = relationship(
        back_populates="batch", cascade="all, delete-orphan", passive_deletes=True
    )
    agent_runs: Mapped[list["AgentRun"]] = relationship(
        back_populates="batch", cascade="all, delete-orphan", passive_deletes=True
    )
