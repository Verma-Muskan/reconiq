"""The database must reject inconsistent data even if application code has a bug."""

from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.enums import DocumentType, ResultStatus
from app.models import (
    Document,
    ExtractedLineItem,
    ExtractedRecord,
    ReconciliationBatch,
    ReconciliationResult,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def batch(session: Session) -> ReconciliationBatch:
    batch = ReconciliationBatch(reference="RQ-TEST-1", name="Test", tolerances={})
    session.add(batch)
    session.commit()
    return batch


def make_document(batch: ReconciliationBatch, sha: str = "a", size: int = 10) -> Document:
    return Document(
        batch_id=batch.id,
        original_filename="po.pdf",
        storage_path="po.pdf",
        mime_type="application/pdf",
        size_bytes=size,
        sha256=sha * 64,
        doc_type=DocumentType.PURCHASE_ORDER,
    )


def make_result(batch: ReconciliationBatch, run_no: int, current: bool) -> ReconciliationResult:
    return ReconciliationResult(
        batch_id=batch.id,
        run_no=run_no,
        status=ResultStatus.MATCHED,
        checks=[],
        line_comparison=[],
        input_snapshot={},
        tolerances={},
        engine_version="test",
        is_current=current,
    )


def test_same_file_cannot_be_added_twice_to_a_batch(
    session: Session, batch: ReconciliationBatch
) -> None:
    session.add_all([make_document(batch), make_document(batch)])
    with pytest.raises(IntegrityError):
        session.commit()


def test_empty_file_is_rejected(session: Session, batch: ReconciliationBatch) -> None:
    session.add(make_document(batch, size=0))
    with pytest.raises(IntegrityError):
        session.commit()


def test_invalid_status_text_is_rejected(session: Session, batch: ReconciliationBatch) -> None:
    with pytest.raises(IntegrityError):
        session.execute(text("UPDATE reconciliation_batches SET result_status = 'approved'"))


def test_only_one_current_result_per_batch(session: Session, batch: ReconciliationBatch) -> None:
    session.add_all([make_result(batch, 1, False), make_result(batch, 2, True)])
    session.commit()
    session.add(make_result(batch, 3, True))
    with pytest.raises(IntegrityError):
        session.commit()


def test_amounts_round_trip_as_decimals_and_missing_stays_null(
    session: Session, batch: ReconciliationBatch
) -> None:
    document = make_document(batch)
    document.record = ExtractedRecord(
        header={},
        original_payload={},
        total_amount=Decimal("12345678901234.5678"),
        line_items=[ExtractedLineItem(line_no=1, quantity=Decimal("0.1"), unit_price=None)],
    )
    session.add(document)
    session.commit()
    session.expire_all()

    record = session.get_one(ExtractedRecord, document.record.id)
    assert record.total_amount == Decimal("12345678901234.5678")
    assert record.line_items[0].quantity == Decimal("0.1000")
    assert record.line_items[0].unit_price is None
