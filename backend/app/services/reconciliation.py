"""Connects stored documents to the engine and keeps stored results current.

A result is only ever current for the documents and values it was computed from.
Whenever they change it is recalculated, or withdrawn if it cannot be.
"""

import logging
from collections import Counter
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.domain.enums import BatchStatus, DocumentStatus, DocumentType
from app.domain.reconciliation import ENGINE_VERSION, reconcile
from app.models import (
    Discrepancy,
    Document,
    ExtractedRecord,
    ReconciliationBatch,
    ReconciliationResult,
)
from app.repositories import audit
from app.repositories import batches as batch_repository
from app.repositories import documents as document_repository
from app.repositories import results as repository
from app.repositories.results import InvoiceKey
from app.schemas.reconciliation import (
    LineMatchOverride,
    PreviousInvoice,
    ReconciliationInput,
    Tolerances,
)
from app.schemas.result_api import (
    AuditEntryRead,
    DiscrepancyRead,
    HistoryRead,
    LineMatchUpdate,
    ResultRead,
    RunSummary,
)
from app.services.locks import lock_editable_batch
from app.services.record_data import load_data, load_evidence

logger = logging.getLogger(__name__)

HISTORY_LIMIT = 200


def blocking_reason(documents: list[Document]) -> str | None:
    """Why these documents cannot be reconciled yet, or None if they can."""
    if not documents:
        return "Upload documents first."
    unprocessed = [d for d in documents if d.processing_status is not DocumentStatus.PROCESSED]
    if unprocessed:
        names = ", ".join(d.original_filename for d in unprocessed[:5])
        return f"Process or remove these documents first: {names}."
    counts = Counter(document.doc_type for document in documents)
    for doc_type, label in (
        (DocumentType.INVOICE, "invoice"),
        (DocumentType.PURCHASE_ORDER, "purchase order"),
    ):
        if counts[doc_type] > 1:
            return (
                f"A batch can hold only one {label}, but this one has {counts[doc_type]}. "
                "Remove the extra file or correct its document type."
            )
    return None


def _previous_invoices(
    session: Session, invoice: Document, record: ExtractedRecord
) -> list[PreviousInvoice]:
    key = InvoiceKey(record.doc_number_norm, record.doc_date, record.total_amount, invoice.sha256)
    previous = []
    for document, other, reference in repository.earlier_invoices(session, invoice, key):
        header = other.header if other else {}
        previous.append(
            PreviousInvoice(
                batch_reference=reference,
                document_id=document.id,
                vendor_name=header.get("vendor_name"),
                vendor_gstin=header.get("vendor_gstin"),
                invoice_number=header.get("invoice_number"),
                invoice_date=header.get("invoice_date"),
                total_amount=header.get("total_amount"),
                file_sha256=document.sha256,
            )
        )
    return previous


def build_input(
    session: Session,
    batch: ReconciliationBatch,
    documents: list[Document],
    settings: Settings,
) -> ReconciliationInput:
    invoice = order = None
    receipts = []
    previous: list[PreviousInvoice] = []
    for document in documents:
        record = document_repository.get_record(session, document.id)
        if record is None:
            raise ConflictError(f"{document.original_filename} has no extracted data.")
        item = {
            "document_id": document.id,
            "data": load_data(document.doc_type, record),
            "evidence": load_evidence(record),
        }
        if document.doc_type is DocumentType.INVOICE:
            invoice = {**item, "file_sha256": document.sha256}
            previous = _previous_invoices(session, document, record)
        elif document.doc_type is DocumentType.PURCHASE_ORDER:
            order = item
        else:
            receipts.append(item)
    return ReconciliationInput(
        invoice=invoice,
        purchase_order=order,
        goods_receipts=receipts,
        previous_invoices=previous,
        line_overrides=batch.line_match_overrides,
        tolerances=Tolerances.model_validate(batch.tolerances),
        default_currency=settings.default_currency,
    )


def _withdraw(session: Session, batch: ReconciliationBatch) -> None:
    result = repository.current(session, batch.id)
    if result is not None:
        result.is_current = False
        batch.version += 1
    batch.result_status = None
    session.flush()


def sync_result(
    session: Session, batch: ReconciliationBatch, settings: Settings, *, only_if_changed=False
) -> ReconciliationResult | None:
    """Recalculate the batch's result, or withdraw it. The caller holds the batch lock."""
    session.flush()
    documents = document_repository.list_for_batch(session, batch.id)
    # Removing a pending or failed file can leave nothing more to process.
    if documents and all(d.processing_status is DocumentStatus.PROCESSED for d in documents):
        batch.processing_status = BatchStatus.PROCESSED
    if blocking_reason(documents) is not None:
        _withdraw(session, batch)
        return None

    data = build_input(session, batch, documents, settings)
    snapshot = data.model_dump(mode="json")
    existing = repository.current(session, batch.id)
    if (
        only_if_changed
        and existing is not None
        and existing.input_snapshot == snapshot
        and existing.engine_version == ENGINE_VERSION
    ):
        return existing

    outcome = reconcile(data)
    if existing is not None:
        existing.is_current = False
        session.flush()  # Only one result may be current at any moment.
    result = ReconciliationResult(
        batch_id=batch.id,
        run_no=repository.next_run_number(session, batch.id),
        status=outcome.status,
        checks=[check.model_dump(mode="json") for check in outcome.checks],
        line_comparison=[row.model_dump(mode="json") for row in outcome.line_comparison],
        input_snapshot=snapshot,
        tolerances=data.tolerances.model_dump(mode="json"),
        engine_version=outcome.engine_version,
        discrepancies=[
            Discrepancy(position=position, **item.model_dump(mode="json"))
            for position, item in enumerate(outcome.discrepancies)
        ],
    )
    session.add(result)
    batch.result_status = outcome.status
    batch.version += 1
    audit.record(
        session,
        batch_id=batch.id,
        entity_type="batch",
        entity_id=batch.id,
        action="reconciled",
        after={"run_no": result.run_no, "status": outcome.status.value},
    )
    session.flush()
    return result


def refresh_related(
    session: Session, batch_id: UUID, keys: list[InvoiceKey], settings: Settings
) -> None:
    """Recalculate other batches whose duplicate check involves these invoices."""
    session.flush()
    for other_id in repository.batches_sharing(session, keys, batch_id):
        other = batch_repository.get_for_update(session, other_id)
        if other is not None:
            sync_result(session, other, settings, only_if_changed=True)


def _to_read(batch: ReconciliationBatch, result: ReconciliationResult) -> ResultRead:
    discrepancies = sorted(result.discrepancies, key=lambda item: item.position)
    return ResultRead(
        id=result.id,
        batch_id=batch.id,
        batch_version=batch.version,
        run_no=result.run_no,
        status=result.status,
        engine_version=result.engine_version,
        created_at=result.created_at,
        tolerances=result.tolerances,
        line_overrides=result.input_snapshot.get("line_overrides", []),
        checks=result.checks,
        line_comparison=result.line_comparison,
        discrepancies=[
            DiscrepancyRead.model_validate(
                {name: getattr(item, name) for name in DiscrepancyRead.model_fields}
            )
            for item in discrepancies
        ],
    )


def _require_batch(session: Session, batch_id: UUID) -> ReconciliationBatch:
    found = batch_repository.get(session, batch_id)
    if found is None:
        raise NotFoundError("Batch not found.")
    return found[0]


def get_result(session: Session, batch_id: UUID) -> ResultRead:
    batch = _require_batch(session, batch_id)
    result = repository.current(session, batch_id)
    if result is None:
        reason = blocking_reason(document_repository.list_for_batch(session, batch_id))
        if reason:
            raise ConflictError(reason)
        raise NotFoundError("This batch has not been reconciled yet.")
    return _to_read(batch, result)


def _require_reconcilable(session: Session, batch_id: UUID) -> None:
    reason = blocking_reason(document_repository.list_for_batch(session, batch_id))
    if reason:
        raise ConflictError(reason)


def _recalculate_and_commit(
    session: Session, batch: ReconciliationBatch, settings: Settings
) -> ResultRead:
    result = sync_result(session, batch, settings)
    session.commit()
    session.refresh(result)
    return _to_read(batch, result)


def run(
    session: Session, batch_id: UUID, settings: Settings, tolerances: Tolerances | None = None
) -> ResultRead:
    """Reconcile on request, optionally with new tolerances."""
    batch = lock_editable_batch(session, batch_id)
    _require_reconcilable(session, batch_id)
    if tolerances is not None:
        batch.tolerances = tolerances.model_dump(mode="json")
    return _recalculate_and_commit(session, batch, settings)


def _check_overrides(session: Session, batch_id: UUID, overrides: list[LineMatchOverride]) -> None:
    documents = {d.id: d for d in document_repository.list_for_batch(session, batch_id)}
    order = next((d for d in documents.values() if d.doc_type is DocumentType.PURCHASE_ORDER), None)

    def line_numbers(document: Document) -> set[int]:
        record = document_repository.get_record(session, document.id)
        return {line.line_no for line in record.line_items} if record else set()

    order_lines = line_numbers(order) if order else set()
    for item in overrides:
        document = documents.get(item.document_id)
        if document is None or document.doc_type not in (
            DocumentType.INVOICE,
            DocumentType.GOODS_RECEIPT,
        ):
            raise UnprocessableError("Pair only invoice or goods receipt lines of this batch.")
        if item.line_no not in line_numbers(document):
            raise UnprocessableError(f"{document.original_filename} has no line {item.line_no}.")
        if item.po_line_no is not None and item.po_line_no not in order_lines:
            raise UnprocessableError(f"The purchase order has no line {item.po_line_no}.")


def set_line_matches(
    session: Session, batch_id: UUID, update: LineMatchUpdate, settings: Settings
) -> ResultRead:
    """Save manual pairings and recalculate."""
    batch = lock_editable_batch(session, batch_id)
    if update.version != batch.version:
        raise ConflictError("The batch has changed since you loaded it. Reload and try again.")
    _require_reconcilable(session, batch_id)
    _check_overrides(session, batch_id, update.overrides)
    before = batch.line_match_overrides
    batch.line_match_overrides = [item.model_dump(mode="json") for item in update.overrides]
    audit.record(
        session,
        batch_id=batch.id,
        entity_type="batch",
        entity_id=batch.id,
        action="line_matches_changed",
        before={"overrides": before},
        after={"overrides": batch.line_match_overrides},
    )
    return _recalculate_and_commit(session, batch, settings)


def drop_line_matches(
    batch: ReconciliationBatch, document_id: UUID, keep_lines: set[int] | None = None
) -> None:
    """Forget pairings of a document's lines that no longer exist.

    A new line that reuses an old number must not inherit its pairing.
    """
    kept = keep_lines or set()
    batch.line_match_overrides = [
        item
        for item in batch.line_match_overrides
        if item["document_id"] != str(document_id) or item["line_no"] in kept
    ]


def drop_order_line_matches(batch: ReconciliationBatch, removed_lines: set[int] | None) -> None:
    """`removed_lines=None` removes every pairing to a purchase order line."""
    batch.line_match_overrides = [
        item
        for item in batch.line_match_overrides
        if item["po_line_no"] is None
        or (removed_lines is not None and item["po_line_no"] not in removed_lines)
    ]


def history(session: Session, batch_id: UUID) -> HistoryRead:
    _require_batch(session, batch_id)
    return HistoryRead(
        runs=[
            RunSummary(
                run_no=result.run_no,
                status=result.status,
                is_current=result.is_current,
                discrepancy_count=count,
                engine_version=result.engine_version,
                created_at=result.created_at,
            )
            for result, count in repository.runs(session, batch_id)
        ],
        audit=[
            AuditEntryRead.model_validate(entry)
            for entry in repository.audit_entries(session, batch_id, HISTORY_LIMIT)
        ],
    )
