"""Turns an edited form back into a correction request.

Only what actually changed is sent. Invalid input produces messages and no request.
"""

from decimal import Decimal
from typing import Any

from formatting import label, parse_date, parse_number, plain_number, show_date

TEXT, DATE, NUMBER = "text", "date", "number"

_PARTIES = [("vendor_name", TEXT), ("vendor_gstin", TEXT)]
_MONEY = [
    ("vendor_id", TEXT), ("buyer_gstin", TEXT), ("currency", TEXT), ("subtotal", NUMBER),
    ("tax", NUMBER), ("cgst", NUMBER), ("sgst", NUMBER), ("igst", NUMBER),
    ("round_off", NUMBER), ("total_amount", NUMBER),
]  # fmt: skip
HEADER_FIELDS = {
    "invoice": [("invoice_number", TEXT), ("invoice_date", DATE), ("po_number", TEXT),
                *_PARTIES, *_MONEY],
    "purchase_order": [("po_number", TEXT), ("po_date", DATE), *_PARTIES, *_MONEY],
    "goods_receipt": [("grn_number", TEXT), ("grn_date", DATE), ("po_number", TEXT),
                      *_PARTIES, ("total_received_quantity", NUMBER)],
}  # fmt: skip

_ITEM = [("item_code", TEXT), ("description", TEXT)]
LINE_FIELDS = {
    doc_type: [*_ITEM, ("hsn_sac", TEXT), ("quantity", NUMBER), ("unit", TEXT),
               ("unit_price", NUMBER), ("total_amount", NUMBER)]
    for doc_type in ("invoice", "purchase_order")
}  # fmt: skip
LINE_FIELDS["goods_receipt"] = [*_ITEM, ("quantity", NUMBER), ("unit", TEXT)]


def form_value(kind: str, value: Any) -> str:
    if value is None:
        return ""
    if kind == DATE:
        return show_date(value)
    if kind == NUMBER:
        return plain_number(value)
    return str(value)


def _parse(kind: str, text: Any) -> str | None:
    # Table editors report empty cells as None or NaN.
    if text is None or text != text:
        return None
    text = str(text).strip()
    if kind == DATE:
        return parse_date(text)
    if kind == NUMBER:
        return parse_number(text)
    return text or None


def _same(kind: str, old: Any, new: str | None) -> bool:
    if old is None or new is None:
        return old is None and new is None
    if kind == NUMBER:
        return Decimal(str(old)) == Decimal(new)
    return str(old) == new


def header_changes(
    doc_type: str, header: dict, values: dict[str, str]
) -> tuple[dict[str, str | None], list[str]]:
    changes: dict[str, str | None] = {}
    errors: list[str] = []
    for name, kind in HEADER_FIELDS[doc_type]:
        if name not in values:
            continue
        # An untouched value is never reparsed, so it cannot be rejected or altered.
        if values[name] == form_value(kind, header.get(name)):
            continue
        try:
            new = _parse(kind, values[name])
        except ValueError as error:
            errors.append(f"{label(name)}: {error}")
            continue
        if not _same(kind, header.get(name), new):
            changes[name] = new
    return changes, errors


def line_rows(doc_type: str, lines: list[dict]) -> list[dict]:
    return [
        {
            "line_no": line["line_no"],
            **{name: form_value(kind, line.get(name)) for name, kind in LINE_FIELDS[doc_type]},
        }
        for line in lines
    ]


def line_changes(
    doc_type: str, original: list[dict], rows: list[dict]
) -> tuple[list[dict] | None, list[str]]:
    """The complete new line list if anything changed, otherwise None."""
    by_number = {line["line_no"]: line for line in original}
    shown = {row["line_no"]: row for row in line_rows(doc_type, original)}
    # New lines never reuse a number, even one that was just deleted.
    next_number = max(by_number, default=0) + 1
    result: list[dict] = []
    errors: list[str] = []
    changed = False
    seen: set[int] = set()

    for row in rows:
        number = row.get("line_no")
        is_new = number is None or number != number or int(number) not in by_number
        if is_new:
            if all(_blank(row.get(name)) for name, _ in LINE_FIELDS[doc_type]):
                continue
            number, next_number = next_number, next_number + 1
        number = int(number)
        previous = by_number.get(number)
        # Fields that are not shown for this document type are kept as they were.
        line = dict(previous) if previous else {}
        line["line_no"] = number
        for name, kind in LINE_FIELDS[doc_type]:
            text = row.get(name)
            if previous and not is_new and _text(text) == shown[number][name]:
                continue
            try:
                value = _parse(kind, text)
            except ValueError as error:
                errors.append(f"Line {number} {label(name).lower()}: {error}")
                continue
            if previous is None or not _same(kind, previous.get(name), value):
                changed = True
            line[name] = value
        if is_new:
            changed = True
        seen.add(number)
        result.append(line)

    if set(by_number) - seen:
        changed = True
    return (result if changed else None), errors


def _text(value: Any) -> str:
    return "" if value is None or value != value else str(value)


def _blank(value: Any) -> bool:
    return not _text(value).strip()
