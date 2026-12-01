"""Reads header fields by their labels.

A value is looked for after the label, then to its right, then directly below it.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.domain.enums import DocumentType
from app.extraction.layout import DocumentText, Row, Segment
from app.extraction.values import amounts_in, currencies_in, find_date, find_gstins

INVOICE = DocumentType.INVOICE
PO = DocumentType.PURCHASE_ORDER
GRN = DocumentType.GOODS_RECEIPT


@dataclass(frozen=True)
class Found:
    value: Any
    raw: str
    page: int
    segment: Segment


@dataclass(frozen=True)
class _Hit:
    """A label found in the document."""

    row_index: int
    row: Row
    segment: Segment
    remainder: str


Parser = Callable[[str], tuple[Any, str] | None]

_NUMBER_WORD = r"\s*(?:no\b|number\b|num\b|#|ref(?:erence)?\b(?:\s*no\b)?)\.?"


def _identifier(text: str) -> tuple[str, str] | None:
    match = re.match(r"[\s:#.\-]*([A-Za-z0-9][A-Za-z0-9/\-_.]*)", text)
    if not match:
        return None
    value = match.group(1).rstrip(".-/")
    if not any(char.isdigit() for char in value):
        return None
    found = find_date(value)
    if found and found[0] == value:  # A date is not a document number.
        return None
    return value, value


def _date(text: str) -> tuple[Any, str] | None:
    found = find_date(text[:40])
    return (found[1], found[0]) if found else None


def _amount(text: str) -> tuple[Any, str] | None:
    found = amounts_in(text)
    if not found:
        return None
    raw, value = found[-1]
    return value, raw


def _name(text: str) -> tuple[str, str] | None:
    value = text.strip(" :-.")
    if not value or find_gstins(value) or _looks_like_label(value):
        return None
    if sum(char.isalpha() for char in value) < 3:
        return None
    return value, value


# Labels in order of preference. Each is anchored at the start of a segment.
_DOCUMENT_NUMBER = {
    INVOICE: [rf"(?:tax\s+)?invoice{_NUMBER_WORD}", rf"inv\.?{_NUMBER_WORD}",
              rf"bill{_NUMBER_WORD}"],
    GRN: [rf"grn{_NUMBER_WORD}", rf"goods\s+rece(?:ipt|ived)(?:\s+note)?{_NUMBER_WORD}",
          rf"(?:material\s+)?receipt(?:\s+note)?{_NUMBER_WORD}", rf"(?:gr|mrn){_NUMBER_WORD}"],
}  # fmt: skip
_REFERRING = r"(?:(?:against|your|our|ref\.?)\s+)?"
_PO_REFERENCE = [
    rf"{_REFERRING}purchase\s+order{_NUMBER_WORD}", rf"{_REFERRING}p\.?\s?o\.?{_NUMBER_WORD}",
    rf"{_REFERRING}(?:buyer'?s?\s+)?order{_NUMBER_WORD}", r"p\.?o\.?(?=\s*[:#])",
]  # fmt: skip
_DATES = {
    INVOICE: [r"invoice\s+date\b", r"inv\.?\s+date\b", r"bill\s+date\b",
              r"date\s+of\s+invoice\b", r"dated?\b"],
    PO: [r"p\.?\s?o\.?\s+date\b", r"(?:purchase\s+)?order\s+date\b", r"dated?\b"],
    GRN: [r"grn\s+date\b", r"(?:goods\s+)?receipt\s+date\b", r"date\s+of\s+receipt\b",
          r"received\s+(?:date|on)\b", r"dated?\b"],
}  # fmt: skip
_AMOUNTS = {
    "subtotal": [r"sub[\s-]?total\b", r"taxable\s+(?:value|amount)\b",
                 r"(?:total|amount)\s+before\s+tax\b"],
    "tax": [r"total\s+(?:tax|gst)(?:\s+amount)?\b", r"(?:tax|gst)\s+(?:amount|total)\b",
            r"(?:tax|gst)\b(?!\s*invoice)"],
    "cgst": [r"c\.?gst\b"],
    "sgst": [r"(?:s|ut)\.?gst\b"],
    "igst": [r"i\.?gst\b"],
    "round_off": [r"round(?:ed|ing)?(?:\s*off)?\b"],
    "total_amount": [
        r"grand\s+total\b",
        r"(?:invoice|po|order|purchase\s+order)\s+(?:total|value|amount)\b",
        r"total\s+(?:amount|value)(?:\s+payable)?\b", r"total\s+payable\b",
        r"(?:net\s+)?amount\s+payable\b", r"net\s+(?:payable|amount|total)\b",
        r"total\b(?!\s*(?:tax|gst|qty|quantity|received|accepted|before|items?))",
    ],
}  # fmt: skip
_VENDOR_NAME = [
    r"(?:vendor|supplier)\s+name\b",
    r"(?:vendor|supplier|seller)\b(?!\s*(?:id|code|gstin|ref|no\b))",
    r"sold\s+by\b",
    r"received\s+from\b",
    r"from\b(?=\s*:|$)",
]
_VENDOR_ID = [r"(?:vendor|supplier)\s+(?:id|code|no)\b\.?"]
_RECEIVED_TOTAL = [
    r"total\s+(?:received|accepted)(?:\s+(?:qty|quantity))?\b",
    r"total\s+(?:qty|quantity)(?:\s+(?:received|accepted))?\b",
]

_BUYER_ANCHOR = re.compile(r"(bill(?:ed)?\s*to|buyer|ship\s*to|customer|consignee|deliver\s*to)",
                           re.I)  # fmt: skip
_VENDOR_ANCHOR = re.compile(r"^(vendor|supplier|seller|sold\s*by|received\s*from|from\b)", re.I)
_COMPANY = re.compile(
    r"\b(pvt|private|ltd|limited|llp|traders?|enterprises?|industries|stores?|company|"
    r"corporation|agenc(?:y|ies)|works|solutions|suppliers?|hardware|distributors?)\b",
    re.I,
)
# Words that suggest a sentence rather than a letterhead name.
_SENTENCE = re.compile(r"\b(by|from|to|please|your|our|for|the|subject)\b|:", re.I)
_ANY_LABEL = re.compile(
    r"^(?:(?:invoice|inv|bill|po|p\.o|purchase order|grn|order|receipt)\s*(?:no|number|date|#|ref)|"
    r"date\b|gstin\b|vendor\b|supplier\b|seller\b|buyer\b|bill\s*to|ship\s*to|currency\b|"
    r"state\b|phone\b|email\b|address\b)",
    re.I,
)


def _looks_like_label(text: str) -> bool:
    return bool(_ANY_LABEL.match(text.strip())) or text.rstrip().endswith(":")


class FieldReader:
    def __init__(self, document: DocumentText, skip_rows: set[int] | None = None) -> None:
        self.document = document
        self.rows = document.rows
        self.skip = skip_rows or set()

    def _hits(self, label: str) -> list[_Hit]:
        pattern = re.compile(rf"^\W{{0,2}}(?:{label})", re.I)
        hits = []
        for index, row in enumerate(self.rows):
            if index in self.skip:
                continue
            for segment in row.segments:
                match = pattern.match(segment.text)
                if match:
                    hits.append(_Hit(index, row, segment, segment.text[match.end() :]))
        return hits

    def _value(self, hit: _Hit, parser: Parser, rightmost: bool) -> Found | None:
        def found(parsed: tuple[Any, str] | None, segment: Segment) -> Found | None:
            if parsed is None:
                return None
            return Found(parsed[0], parsed[1], hit.row.page, segment)

        right = [item for item in hit.row.segments if item.x0 >= hit.segment.x1 - 1]
        if rightmost:
            # Amount columns: "CGST @ 9%  ...  9,225.00".
            for segment in reversed(right):
                result = found(parser(segment.text), segment)
                if result:
                    return result
            return found(parser(hit.remainder), hit.segment) or self._below(hit, parser)

        result = found(parser(hit.remainder), hit.segment)
        if result:
            return result
        if hit.remainder.strip(" :-.#"):
            # Text follows the label but is not a value, so this was another phrase.
            return None
        for segment in right:
            if segment.text.strip(" :-"):
                return found(parser(segment.text), segment) or self._below(hit, parser)
        return self._below(hit, parser)

    def _below(self, hit: _Hit, parser: Parser) -> Found | None:
        index = hit.row_index + 1
        if index >= len(self.rows) or index in self.skip:
            return None
        row = self.rows[index]
        if row.page != hit.row.page or row.top - hit.row.bottom > 2 * hit.segment.height:
            return None
        for segment in row.segments:
            if segment.overlaps_horizontally(hit.segment):
                parsed = parser(segment.text)
                if parsed:
                    return Found(parsed[0], parsed[1], row.page, segment)
        return None

    def find(
        self, labels: list[str], parser: Parser, *, rightmost: bool = False, last: bool = False
    ) -> Found | None:
        """Try each label in turn; `last` prefers the occurrence lowest in the document."""
        for label in labels:
            hits = self._hits(label)
            for hit in reversed(hits) if last else hits:
                result = self._value(hit, parser, rightmost)
                if result:
                    return result
        return None

    # --- Parties --------------------------------------------------------------------------

    def vendor_name(self, doc_type: DocumentType) -> Found | None:
        found = self.find(_VENDOR_NAME, _name)
        if found or doc_type is not INVOICE:
            return found
        # An invoice is issued by the vendor, so its letterhead names them.
        first = self.document.pages[0]
        for row in first.rows:
            if row.top > first.height * 0.25 or any(
                _BUYER_ANCHOR.search(segment.text) for segment in row.segments
            ):
                break
            for segment in row.segments:
                if (
                    _COMPANY.search(segment.text)
                    and not _looks_like_label(segment.text)
                    and not _SENTENCE.search(segment.text)
                    and len(segment.text.split()) <= 8
                ):
                    return Found(segment.text, segment.text, first.number, segment)
        return None

    def gstins(self, doc_type: DocumentType) -> dict[str, Found]:
        anchors: list[tuple[int, Segment, str]] = []
        for index, row in enumerate(self.rows):
            for segment in row.segments:
                if _BUYER_ANCHOR.search(segment.text):
                    anchors.append((index, segment, "buyer_gstin"))
                elif _VENDOR_ANCHOR.match(segment.text.strip()):
                    anchors.append((index, segment, "vendor_gstin"))

        result: dict[str, Found] = {}
        for index, row in enumerate(self.rows):
            for segment in row.segments:
                for value in find_gstins(segment.text):
                    role = self._gstin_role(doc_type, index, row, segment, anchors)
                    if role and role not in result:
                        result[role] = Found(value, segment.text, row.page, segment)
        return result

    def _gstin_role(self, doc_type, index, row, segment, anchors) -> str | None:
        """Whose GSTIN this is, from its own label or the nearest heading in its column."""
        label = " ".join(item.text for item in row.segments if item.x1 <= segment.x1)
        own = segment.text if segment.text.upper().find("GSTIN") != 0 else label
        if re.search(r"(buyer|customer|consignee|recipient)", own, re.I):
            return "buyer_gstin"
        if re.search(r"(vendor|supplier|seller)", own, re.I):
            return "vendor_gstin"
        width = self.document.page(row.page).width
        above = [
            (index - anchor_index, role)
            for anchor_index, anchor, role in anchors
            if anchor_index <= index
            and self.rows[anchor_index].page == row.page
            and abs(anchor.x0 - segment.x0) < width * 0.25
        ]
        if above:
            return min(above)[1]
        # With no heading above it, the GSTIN is in the letterhead of whoever issued it.
        if any(anchor_index < index for anchor_index, _, _ in anchors):
            return None
        return {INVOICE: "vendor_gstin", PO: "buyer_gstin"}.get(doc_type)

    def currency(self) -> Found | None:
        def code(text: str) -> tuple[str, str] | None:
            match = re.match(r"[\s:\-]*([A-Z]{3})\b", text)
            return (match.group(1), match.group(1)) if match else None

        stated = self.find([r"currency\b"], code)
        if stated:
            return stated
        marks = [
            (found, row, segment)
            for row in self.rows
            for segment in row.segments
            for found in currencies_in(segment.text)
        ]
        if len({found for found, _, _ in marks}) != 1:
            return None
        value, row, segment = marks[0]
        return Found(value, segment.text, row.page, segment)


def read_header(
    document: DocumentText, doc_type: DocumentType, skip_rows: set[int]
) -> dict[str, Found]:
    reader = FieldReader(document, skip_rows)
    found: dict[str, Found | None] = {}

    if doc_type is INVOICE:
        found["invoice_number"] = reader.find(_DOCUMENT_NUMBER[INVOICE], _identifier)
        found["invoice_date"] = reader.find(_DATES[INVOICE], _date)
        found["po_number"] = reader.find(_PO_REFERENCE, _identifier)
    elif doc_type is PO:
        found["po_number"] = reader.find(_PO_REFERENCE, _identifier)
        found["po_date"] = reader.find(_DATES[PO], _date)
    elif doc_type is GRN:
        found["grn_number"] = reader.find(_DOCUMENT_NUMBER[GRN], _identifier)
        found["grn_date"] = reader.find(_DATES[GRN], _date)
        found["po_number"] = reader.find(_PO_REFERENCE, _identifier)
        found["total_received_quantity"] = reader.find(
            _RECEIVED_TOTAL, _amount, rightmost=True, last=True
        )

    found["vendor_name"] = reader.vendor_name(doc_type)
    gstins = reader.gstins(doc_type)
    found["vendor_gstin"] = gstins.get("vendor_gstin")

    if doc_type in (INVOICE, PO):
        found["buyer_gstin"] = gstins.get("buyer_gstin")
        found["vendor_id"] = reader.find(_VENDOR_ID, _identifier)
        found["currency"] = reader.currency()
        for name, labels in _AMOUNTS.items():
            found[name] = reader.find(labels, _amount, rightmost=True, last=True)

    return {name: value for name, value in found.items() if value is not None}
