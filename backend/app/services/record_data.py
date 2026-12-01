"""Converts stored records back into document schemas."""

from app.domain.enums import DocumentType
from app.extraction.extractor import SCHEMAS
from app.models import ExtractedRecord
from app.schemas.documents import DocumentData, FieldEvidence, LineItem


def load_lines(record: ExtractedRecord) -> list[LineItem]:
    return [
        LineItem.model_validate({name: getattr(item, name) for name in LineItem.model_fields})
        for item in sorted(record.line_items, key=lambda item: item.line_no)
    ]


def load_data(doc_type: DocumentType, record: ExtractedRecord) -> DocumentData:
    return SCHEMAS[doc_type].model_validate({**record.header, "line_items": load_lines(record)})


def load_evidence(record: ExtractedRecord) -> list[FieldEvidence]:
    items = list(record.evidence)
    for line in sorted(record.line_items, key=lambda item: item.line_no):
        items += line.evidence
    return [FieldEvidence.model_validate(item) for item in items]
