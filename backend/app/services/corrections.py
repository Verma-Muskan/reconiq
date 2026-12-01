"""Saving a person's corrections, keeping what was originally extracted."""

import logging
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.domain.enums import DocumentType, ExtractionMethod
from app.extraction.extractor import SCHEMAS
from app.models import ExtractedLineItem
from app.repositories import audit
from app.repositories import documents as repository
from app.repositories import results as result_repository
from app.schemas.document_api import RecordRead
from app.schemas.documents import LineItem
from app.schemas.result_api import RecordUpdate
from app.services import reconciliation
from app.services.locks import lock_editable_batch
from app.services.record_data import load_data
from app.services.records import get_record, set_search_columns
from app.services.validation import validate

logger = logging.getLogger(__name__)

# Issues that validation recalculates from the current values.
_RECALCULATED = {"missing", "invalid_format"}
_LINE_VALUES = [name for name in LineItem.model_fields if name != "line_no"]


def _manual_evidence(document_id: UUID, field: str, previous: dict | None) -> dict:
    """Keeps where the original text was, so a person can still compare against it."""
    previous = previous or {}
    return {
        "document_id": str(document_id),
        "field": field,
        "page": previous.get("page"),
        "method": ExtractionMethod.MANUAL.value,
        "raw_text": previous.get("raw_text"),
        "bbox": previous.get("bbox"),
        "confidence": None,
    }


def _updated_evidence(document_id: UUID, evidence: list, changed: list[str]) -> list:
    by_field = {item["field"]: item for item in evidence}
    for field in changed:
        by_field[field] = _manual_evidence(document_id, field, by_field.get(field))
    return list(by_field.values())


def update_record(
    session: Session, document_id: UUID, update: RecordUpdate, settings: Settings
) -> RecordRead:
    document = repository.get(session, document_id)
    if document is None:
        raise NotFoundError("Document not found.")
    batch = lock_editable_batch(session, document.batch_id)
    record = repository.get_record(session, document_id)
    if record is None:
        raise NotFoundError("This document has no extracted data yet.")
    if update.version != record.version:
        raise ConflictError("The data has changed since you loaded it. Reload and try again.")

    old = load_data(document.doc_type, record)
    if "line_items" in update.header:
        raise UnprocessableError("Send line items in `line_items`, not in `header`.")
    lines = old.line_items if update.line_items is None else update.line_items
    try:
        new = SCHEMAS[document.doc_type].model_validate(
            {**old.model_dump(exclude={"line_items"}), **update.header, "line_items": lines}
        )
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
            for item in error.errors()
        )
        raise UnprocessableError(f"Invalid values. {problems}") from error

    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    old_header = old.model_dump(mode="json", exclude={"line_items"})
    new_header = new.model_dump(mode="json", exclude={"line_items"})
    # Compare values, not text, so "1180" and "1180.00" are not a change.
    changed_header = [name for name in new_header if getattr(old, name) != getattr(new, name)]
    for name in changed_header:
        before[name], after[name] = old_header[name], new_header[name]

    old_lines = {line.line_no: line for line in old.line_items}
    new_lines = {line.line_no: line for line in new.line_items}
    removed = set(old_lines) - set(new_lines)
    changed_lines: dict[int, list[str]] = {}
    for number, line in new_lines.items():
        previous = old_lines.get(number)
        names = [
            name
            for name in _LINE_VALUES
            if getattr(line, name) != (getattr(previous, name) if previous else None)
        ]
        if names or previous is None:
            changed_lines[number] = names
            path = f"line_items[{number}]"
            before[path] = previous.model_dump(mode="json") if previous else None
            after[path] = line.model_dump(mode="json")
    for number in removed:
        before[f"line_items[{number}]"] = old_lines[number].model_dump(mode="json")
        after[f"line_items[{number}]"] = None

    if not before and not after:
        session.rollback()
        return get_record(session, document_id)

    old_keys = result_repository.invoice_keys(session, batch.id)

    record.header = new_header
    record.evidence = _updated_evidence(document_id, record.evidence, changed_header)
    stored = {item.line_no: item for item in record.line_items}
    for number in removed:
        record.line_items.remove(stored[number])
    for number, names in changed_lines.items():
        values = new_lines[number].model_dump()
        item = stored.get(number)
        if item is None:
            item = ExtractedLineItem(**values, evidence=[])
            record.line_items.append(item)
        else:
            for name, value in values.items():
                setattr(item, name, value)
        item.is_user_edited = True
        item.evidence = _updated_evidence(
            document_id, item.evidence, [f"line_items[{number}].{name}" for name in names]
        )

    touched = set(changed_header)
    touched_lines = [f"line_items[{number}]" for number in removed]
    touched |= {
        f"line_items[{number}].{name}" for number, names in changed_lines.items() for name in names
    }
    # Earlier notes remain only for values nobody has touched.
    kept = [
        issue
        for issue in record.validation_issues
        if issue["code"] not in _RECALCULATED
        and issue["field"] not in touched
        and not any(issue["field"].startswith(prefix) for prefix in touched_lines)
    ]
    recalculated = [issue.model_dump(mode="json") for issue in validate(document.doc_type, new)]
    record.validation_issues = kept + recalculated
    record.version += 1
    set_search_columns(record, document.doc_type, new)

    if removed:
        if document.doc_type is DocumentType.PURCHASE_ORDER:
            reconciliation.drop_order_line_matches(batch, removed)
        else:
            reconciliation.drop_line_matches(batch, document_id, set(new_lines))
    audit.record(
        session,
        batch_id=batch.id,
        entity_type="document",
        entity_id=document_id,
        action="corrected",
        before=before,
        after=after,
    )
    reconciliation.sync_result(session, batch, settings)
    if document.doc_type is DocumentType.INVOICE:
        keys = old_keys + result_repository.invoice_keys(session, batch.id)
        reconciliation.refresh_related(session, batch.id, keys, settings)
    session.commit()
    logger.info("Saved corrections to a document in batch %s", batch.reference)
    session.expire_all()
    return get_record(session, document_id)
