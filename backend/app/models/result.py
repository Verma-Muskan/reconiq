import uuid
from typing import Any

from sqlalchemy import ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.domain.enums import DiscrepancyType, ResultStatus, Severity
from app.models.base import Base, CreatedAtMixin, IdMixin, enum_type
from app.models.batch import ReconciliationBatch


class ReconciliationResult(IdMixin, CreatedAtMixin, Base):
    """One run of the engine. Recalculation adds a row instead of overwriting."""

    __tablename__ = "reconciliation_results"
    __table_args__ = (
        UniqueConstraint("batch_id", "run_no"),
        # At most one current result per batch.
        Index(
            "uq_reconciliation_results_current",
            "batch_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
    )

    batch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reconciliation_batches.id", ondelete="CASCADE")
    )
    run_no: Mapped[int]
    status: Mapped[ResultStatus] = mapped_column(enum_type(ResultStatus, "status"))
    checks: Mapped[list[Any]]
    line_comparison: Mapped[list[Any]]
    input_snapshot: Mapped[dict[str, Any]]
    tolerances: Mapped[dict[str, Any]]
    engine_version: Mapped[str] = mapped_column(String(20))
    is_current: Mapped[bool] = mapped_column(default=True, server_default=text("true"))

    batch: Mapped[ReconciliationBatch] = relationship(back_populates="results")
    discrepancies: Mapped[list["Discrepancy"]] = relationship(
        back_populates="result", cascade="all, delete-orphan", passive_deletes=True
    )


class Discrepancy(IdMixin, CreatedAtMixin, Base):
    __tablename__ = "discrepancies"

    result_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reconciliation_results.id", ondelete="CASCADE"), index=True
    )
    # Order in which the engine listed it, most serious first.
    position: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    # With `field` and `line_key`, identifies the same finding across recalculations.
    rule_id: Mapped[str] = mapped_column(String(100), default="", server_default=text("''"))
    type: Mapped[DiscrepancyType] = mapped_column(enum_type(DiscrepancyType, "type"), index=True)
    severity: Mapped[Severity] = mapped_column(enum_type(Severity, "severity"))
    field: Mapped[str | None] = mapped_column(String(100))
    line_key: Mapped[str | None] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text)
    expected_value: Mapped[str | None] = mapped_column(Text)
    actual_value: Mapped[str | None] = mapped_column(Text)
    source_refs: Mapped[list[Any]] = mapped_column(default=list)
    suggested_action: Mapped[str] = mapped_column(Text)

    result: Mapped[ReconciliationResult] = relationship(back_populates="discrepancies")
