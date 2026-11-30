import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.domain.enums import DocumentStatus, DocumentType, ProcessingStage, TypeSource
from app.models.base import Base, IdMixin, TimestampMixin, enum_type
from app.models.batch import ReconciliationBatch


class Document(IdMixin, TimestampMixin, Base):
    """Metadata for an uploaded file. The file itself lives in file storage."""

    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("batch_id", "sha256"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
    )

    batch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reconciliation_batches.id", ondelete="CASCADE"), index=True
    )
    original_filename: Mapped[str] = mapped_column(String(255))
    storage_path: Mapped[str] = mapped_column(String(500))
    mime_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    page_count: Mapped[int | None]
    doc_type: Mapped[DocumentType] = mapped_column(
        enum_type(DocumentType, "doc_type"), default=DocumentType.UNKNOWN
    )
    type_source: Mapped[TypeSource] = mapped_column(
        enum_type(TypeSource, "type_source"), default=TypeSource.AUTO
    )
    processing_status: Mapped[DocumentStatus] = mapped_column(
        enum_type(DocumentStatus, "processing_status"), default=DocumentStatus.UPLOADED
    )
    stage: Mapped[ProcessingStage | None] = mapped_column(enum_type(ProcessingStage, "stage"))
    error_message: Mapped[str | None] = mapped_column(Text)

    batch: Mapped[ReconciliationBatch] = relationship(back_populates="documents")
    record: Mapped["ExtractedRecord | None"] = relationship(
        back_populates="document", cascade="all, delete-orphan", passive_deletes=True
    )


class ExtractedRecord(IdMixin, TimestampMixin, Base):
    __tablename__ = "extracted_records"

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), unique=True
    )
    header: Mapped[dict[str, Any]]
    # What extraction produced. Corrections never change it.
    original_payload: Mapped[dict[str, Any]]
    evidence: Mapped[list[Any]] = mapped_column(default=list)
    validation_issues: Mapped[list[Any]] = mapped_column(default=list)
    # Normalised copies of header values, used for duplicate detection.
    doc_number_norm: Mapped[str | None] = mapped_column(String(100), index=True)
    vendor_norm: Mapped[str | None] = mapped_column(String(255), index=True)
    po_number_norm: Mapped[str | None] = mapped_column(String(100), index=True)
    doc_date: Mapped[date | None]
    total_amount: Mapped[Decimal | None]
    version: Mapped[int] = mapped_column(default=1, server_default=text("1"))

    document: Mapped[Document] = relationship(back_populates="record")
    line_items: Mapped[list["ExtractedLineItem"]] = relationship(
        back_populates="record",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ExtractedLineItem.line_no",
    )


class ExtractedLineItem(IdMixin, TimestampMixin, Base):
    __tablename__ = "extracted_line_items"
    __table_args__ = (
        UniqueConstraint("record_id", "line_no"),
        CheckConstraint("line_no >= 1", name="line_no_positive"),
    )

    record_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("extracted_records.id", ondelete="CASCADE")
    )
    line_no: Mapped[int]
    item_code: Mapped[str | None] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(Text)
    hsn_sac: Mapped[str | None] = mapped_column(String(20))
    quantity: Mapped[Decimal | None]
    unit: Mapped[str | None] = mapped_column(String(30))
    unit_price: Mapped[Decimal | None]
    total_amount: Mapped[Decimal | None]
    evidence: Mapped[list[Any]] = mapped_column(default=list)
    is_user_edited: Mapped[bool] = mapped_column(default=False, server_default=text("false"))

    record: Mapped[ExtractedRecord] = relationship(back_populates="line_items")
