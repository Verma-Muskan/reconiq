"""Indian number and date presentation, and parsing what a person types.

Pure functions, so they can be tested without Streamlit.
"""

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

EMPTY = "—"

# (label, tone). Tones are CSS classes; every status also shows its label as text.
STATUS = {
    "matched": ("Matched", "good"),
    "needs_review": ("Needs review", "warn"),
    "mismatch": ("Mismatch", "bad"),
    "missing_document": ("Missing document", "missing"),
    "missing": ("Missing", "missing"),
    "draft": ("Draft", "neutral"),
    "processing": ("Processing", "info"),
    "processed": ("Processed", "neutral"),
    "uploaded": ("Uploaded", "neutral"),
    "failed": ("Failed", "bad"),
    None: ("Not reconciled", "neutral"),
}
SEVERITY = {"high": ("High", "bad"), "medium": ("Medium", "warn"), "low": ("Low", "neutral")}
DOCUMENT_TYPES = {
    "invoice": "Invoice",
    "purchase_order": "Purchase order",
    "goods_receipt": "Goods receipt",
    "unknown": "Unknown",
}
METHODS = {"pdf_text": "PDF text", "ocr": "OCR", "llm": "LLM", "manual": "Corrected manually"}
_ACRONYMS = {"po": "PO", "grn": "GRN", "gstin": "GSTIN", "cgst": "CGST", "sgst": "SGST",
             "igst": "IGST", "hsn": "HSN", "sac": "SAC", "id": "ID", "llm": "LLM"}  # fmt: skip

_GROUPED = re.compile(r"-?(?:\d{1,2}(?:,\d{2})*,\d{3}|\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")


def label(name: str) -> str:
    """ "line_items[2].unit_price" -> "Line 2 unit price"."""
    match = re.fullmatch(r"line_items\[(\d+)\]\.(\w+)", name)
    if match:
        return f"Line {match[1]} {label(match[2]).lower()}"
    words = [_ACRONYMS.get(word, word) for word in name.split("_")]
    text = " ".join(words)
    return text[:1].upper() + text[1:]


def _decimal(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def plain_number(value: object) -> str:
    """For editing: no grouping, no trailing zeros beyond what is meaningful."""
    number = _decimal(value)
    if number is None:
        return ""
    text = f"{number:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def indian(value: object, places: int = 2) -> str:
    """1234567.5 -> 12,34,567.50. Extra precision is never hidden."""
    number = _decimal(value)
    if number is None:
        return EMPTY
    exact = plain_number(number)
    decimals = len(exact.partition(".")[2])
    text = f"{abs(number):.{max(places, decimals)}f}"
    whole, point, fraction = text.partition(".")
    head, tail = whole[:-3], whole[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    sign = "-" if number < 0 else ""
    return sign + ",".join([*groups, tail]) + point + fraction


_AMOUNT_TYPES = {"invoice_amount_mismatch", "unit_price_mismatch", "tax_mismatch"}


def discrepancy_value(kind: str, value: str | None) -> str:
    """Amounts get Indian grouping; other values are shown as the engine reports them."""
    if value is None:
        return EMPTY
    if kind in _AMOUNT_TYPES:
        parts = [part.strip() for part in value.split(", ")]
        if all(_decimal(part) is not None for part in parts):
            return ", ".join(indian(part) for part in parts)
    return value


def money(value: object, currency: str | None = None) -> str:
    text = indian(value)
    if text == EMPTY:
        return text
    if currency in (None, "INR"):
        return f"₹{text}"
    return f"{currency} {text}"


def parse_number(text: str | None) -> str | None:
    """What a person typed, as a plain decimal string. Raises ValueError if unclear."""
    cleaned = (text or "").strip()
    if not cleaned:
        return None
    cleaned = re.sub(r"(?i)^(?:₹|rs\.?|inr)\s*", "", cleaned)
    if not _GROUPED.fullmatch(cleaned):
        raise ValueError(f"'{text}' is not a number. Use a form such as 1,20,950.00.")
    return cleaned.replace(",", "")


def show_date(value: str | None) -> str:
    if not value:
        return ""
    try:
        return date.fromisoformat(value).strftime("%d/%m/%Y")
    except ValueError:
        return value


def parse_date(text: str | None) -> str | None:
    """DD/MM/YYYY (or with - or .), or YYYY-MM-DD. Returns ISO format."""
    cleaned = (text or "").strip()
    if not cleaned:
        return None
    for pattern in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(cleaned, pattern).date()
        except ValueError:
            continue
        if parsed.year >= 1900:
            return parsed.isoformat()
    raise ValueError(f"'{text}' is not a date. Use DD/MM/YYYY.")


def show_time(value: str | None) -> str:
    """A timestamp from the API in the machine's local time."""
    if not value:
        return EMPTY
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return value
    return moment.astimezone().strftime("%d %b %Y, %H:%M")
