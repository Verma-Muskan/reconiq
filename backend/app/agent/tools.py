"""The agent's tools. All of them read; the only effects are proposals for a person to judge.

Everything a tool returns can contain text copied from a document. It is passed back to the
model as data and is never executed or trusted.
"""

import json
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.agent.calculator import CalculationError, calculate
from app.core.config import Settings
from app.domain.enums import ProposalType
from app.domain.reconciliation import normalize
from app.extraction.extractor import SCHEMAS
from app.extraction.layout import DocumentText
from app.extraction.llm_assist import SourceText
from app.extraction.ocr import OcrEngine
from app.extraction.text_source import read_document
from app.extraction.values import find_date, parse_amount
from app.models import AgentProposal, Document
from app.repositories import agent as repository
from app.repositories import documents as document_repository
from app.schemas.documents import LineItem
from app.services.record_data import load_data, load_lines

MAX_TEXT = 3000
MAX_HITS = 8
MAX_FIELD_CORRECTIONS = 3
LINE_FIELD = "line_items["
DECIMAL_FIELDS = {
    "subtotal", "tax", "cgst", "sgst", "igst", "round_off", "total_amount",
    "total_received_quantity", "quantity", "unit_price",
}  # fmt: skip
# Fields that identify a person's own value, not something a document states.
LOCKED_FIELDS = {"line_no"}


class ToolError(Exception):
    """Reported to the model so that it can try something else."""


def _clip(text: str, limit: int = MAX_TEXT) -> str:
    return text if len(text) <= limit else text[:limit] + " …[cut]"


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def parse_field(field: str) -> tuple[int | None, str]:
    """`total_amount` or `line_items[2].unit_price` -> (line number or None, name)."""
    if not field.startswith(LINE_FIELD):
        return None, field
    head, _, name = field.partition("].")
    number = head.removeprefix(LINE_FIELD)
    if not number.isdigit() or not name:
        raise ToolError("Use a field such as total_amount or line_items[2].unit_price.")
    return int(number), name


def convert_for_field(name: str, raw: str) -> Any:
    value: Any
    if name.endswith("_date"):
        found = find_date(raw)
        value = found[1] if found else None
    elif name in DECIMAL_FIELDS:
        value = parse_amount(raw)
    elif name == "currency":
        value = raw.strip().upper()
    else:
        value = raw.strip()
    if value is None or value == "":
        raise ToolError(f"{raw!r} could not be read as a value for {name}.")
    return value


def storable(value: Any) -> str:
    return value.isoformat() if isinstance(value, date) else str(value)


class Toolbox:
    def __init__(
        self,
        session: Session,
        *,
        documents: list[Document],
        path_of: Callable[[Document], Path],
        ocr: OcrEngine | None,
        settings: Settings,
        run_id: UUID,
    ) -> None:
        self.session = session
        self.documents = documents
        self.proposals: list[AgentProposal] = []
        self._path_of = path_of
        self._ocr = ocr
        self._settings = settings
        self._run_id = run_id
        self._texts: dict[UUID, DocumentText] = {}

    # --- helpers -----------------------------------------------------------------------

    def _document(self, reference: str | None) -> Document:
        if not reference:
            raise ToolError("Say which document, using its id.")
        for document in self.documents:
            if str(document.id) == reference:
                return document
        # Small models often name the type instead of copying an id.
        same_type = [d for d in self.documents if d.doc_type.value == reference.strip().lower()]
        if len(same_type) == 1:
            return same_type[0]
        raise ToolError("No such document in this batch. Use an id from the documents list.")

    def _text(self, document: Document) -> DocumentText:
        if document.id not in self._texts:
            try:
                self._texts[document.id] = read_document(
                    self._path_of(document),
                    document.mime_type,
                    ocr=self._ocr,
                    dpi=self._settings.ocr_dpi,
                    max_pages=self._settings.max_pages_per_document,
                )
            except Exception as error:
                raise ToolError(f"The document text could not be read: {error}") from error
        return self._texts[document.id]

    # --- tools -------------------------------------------------------------------------

    def get_record(self, document: str | None) -> dict[str, Any]:
        target = self._document(document)
        record = document_repository.get_record(self.session, target.id)
        if record is None:
            raise ToolError("This document has no extracted data.")
        data = load_data(target.doc_type, record)
        return _json_safe(
            {
                "document_id": target.id,
                "type": target.doc_type.value,
                "header": data.model_dump(mode="json", exclude={"line_items"}),
                "line_items": [line.model_dump(mode="json") for line in load_lines(record)][:60],
                "validation_issues": [i["message"] for i in record.validation_issues][:10],
            }
        )

    def search_document_text(self, document: str | None, query: str | None) -> dict[str, Any]:
        target = self._document(document)
        needle = (query or "").strip().casefold()
        if len(needle) < 2:
            raise ToolError("Give a search text of at least 2 characters.")
        compact = normalize.identifier(needle)
        hits = []
        for row in self._text(target).rows:
            text = row.text
            if needle in text.casefold() or (compact and compact in normalize.identifier(text)):
                hits.append({"page": row.page, "text": _clip(text, 300)})
        return {"matches": hits[:MAX_HITS], "total_matches": len(hits)}

    def get_page_text(self, document: str | None, page: int | None) -> dict[str, Any]:
        target = self._document(document)
        text = self._text(target)
        if page is None or not any(item.number == page for item in text.pages):
            raise ToolError(f"Choose a page from 1 to {len(text.pages)}.")
        rows = [row.text for row in text.page(page).rows]
        return {"page": page, "text": _clip("\n".join(rows))}

    def calculate(self, expression: str | None) -> dict[str, Any]:
        try:
            return {"result": str(calculate(expression or ""))}
        except CalculationError as error:
            raise ToolError(str(error)) from error

    def find_related_batches(self, batch_id: UUID) -> dict[str, Any]:
        numbers, po_numbers = [], []
        for document in self.documents:
            record = document_repository.get_record(self.session, document.id)
            if record is None:
                continue
            if record.doc_number_norm:
                numbers.append(record.doc_number_norm)
            if record.po_number_norm:
                po_numbers.append(record.po_number_norm)
        found = repository.related_documents(self.session, batch_id, numbers, po_numbers)
        return _json_safe(
            {
                "batches": [
                    {
                        "batch": reference,
                        "document_id": document.id,
                        "type": document.doc_type.value,
                        "number": record.header.get(
                            {"invoice": "invoice_number", "purchase_order": "po_number"}.get(
                                document.doc_type.value, "grn_number"
                            )
                        ),
                        "total_amount": record.total_amount,
                    }
                    for reference, document, record in found
                ]
            }
        )

    def propose_correction(
        self, document: str | None, field: str | None, value: str | None, reason: str | None
    ) -> dict[str, Any]:
        """Records a proposal only if the document text itself contains the value."""
        target = self._document(document)
        if sum(p.proposal_type is ProposalType.FIELD_CORRECTION for p in self.proposals) >= (
            MAX_FIELD_CORRECTIONS
        ):
            raise ToolError("Enough corrections have been proposed. Finish the investigation.")
        if not field or not value:
            raise ToolError("Give both the field and the value.")
        record = document_repository.get_record(self.session, target.id)
        if record is None:
            raise ToolError("This document has no extracted data.")
        line_no, name = parse_field(field.strip())
        data = load_data(target.doc_type, record)
        lines = {line.line_no: line for line in data.line_items}
        if line_no is None:
            if name not in SCHEMAS[target.doc_type].model_fields or name == "line_items":
                raise ToolError(f"{name} is not a field of this document.")
            current: Any = getattr(data, name)
        else:
            if line_no not in lines or name not in LineItem.model_fields or name in LOCKED_FIELDS:
                raise ToolError("That line or field does not exist.")
            current = getattr(lines[line_no], name)
        converted = convert_for_field(name, value)
        if converted == current:
            raise ToolError("The document already holds this value.")
        located = SourceText(self._text(target)).locate(name, converted)
        if located is None:
            raise ToolError(
                "That value does not appear in the document text, so it cannot be proposed. "
                "Search the document for the value first."
            )
        proposal = AgentProposal(
            run_id=self._run_id,
            proposal_type=ProposalType.FIELD_CORRECTION,
            payload={
                "document_id": str(target.id),
                "field": field.strip(),
                "value": storable(converted),
                "current_value": None if current is None else storable(current),
                "record_version": record.version,
                "reason": _clip(reason or "", 500),
            },
            evidence=[
                {"document_id": str(target.id), "page": located.page, "text": _clip(located.text)}
            ],
            verified_in_source=True,
        )
        self.proposals.append(proposal)
        self.session.add(proposal)
        return {"recorded": True, "found_on_page": located.page}

    def draft_vendor_message(self, subject: str | None, message: str | None) -> dict[str, Any]:
        if any(p.proposal_type is ProposalType.VENDOR_MESSAGE for p in self.proposals):
            raise ToolError("A message has already been drafted.")
        if not subject or not message:
            raise ToolError("Give both a subject and a message.")
        proposal = AgentProposal(
            run_id=self._run_id,
            proposal_type=ProposalType.VENDOR_MESSAGE,
            payload={"subject": _clip(subject, 200), "message": _clip(message, 2000)},
            evidence=[],
            verified_in_source=False,
        )
        self.proposals.append(proposal)
        self.session.add(proposal)
        return {"recorded": True}
