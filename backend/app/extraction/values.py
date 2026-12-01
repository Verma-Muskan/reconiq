"""Parses the text of a single value.

Every function returns None rather than guessing when the text is unclear.
"""

import re
from datetime import date
from decimal import Decimal

# 1,39,240.00 (Indian) | 139,240.00 (western) | 139240.00
_NUMBER = re.compile(r"(?:\d{1,2}(?:,\d{2})*,\d{3}|\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,4})?")
_CURRENCY_MARK = re.compile(r"(?i)^(?:inr|rs\.?|₹|usd|\$|eur|€|gbp|£)")
_GSTIN = re.compile(r"(?<![A-Z0-9])\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]{3}(?![A-Z0-9])")

_MONTHS = {
    name: number
    for number, names in enumerate(
        [
            ("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"),
            ("may",), ("jun", "june"), ("jul", "july"), ("aug", "august"),
            ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"),
            ("dec", "december"),
        ],
        start=1,
    )
    for name in names
}  # fmt: skip
_ISO_DATE = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")
_NUMERIC_DATE = re.compile(r"(?<![\d/.-])(\d{1,2})([/.-])(\d{1,2})\2(\d{4}|\d{2})(?![\d/.-])")
_DAY_MONTH_NAME = re.compile(r"(?<!\d)(\d{1,2})[ -]?([A-Za-z]{3,9})[ ,'-]*(\d{4}|\d{2})(?!\d)")
_MONTH_NAME_DAY = re.compile(r"(?<![A-Za-z])([A-Za-z]{3,9})[ -]+(\d{1,2}),?[ -]+(\d{4})(?!\d)")

_CURRENCIES = {
    "INR": re.compile(r"₹|(?<![A-Za-z])(?:INR(?![A-Za-z])|Rs\.?(?![A-Za-z]))", re.I),
    "USD": re.compile(r"\$|(?<![A-Za-z])USD(?![A-Za-z])", re.I),
    "EUR": re.compile(r"€|(?<![A-Za-z])EUR(?![A-Za-z])", re.I),
    "GBP": re.compile(r"£|(?<![A-Za-z])GBP(?![A-Za-z])", re.I),
}


def parse_amount(text: str) -> Decimal | None:
    """The whole text must be one number, optionally with a currency mark and sign."""
    cleaned = text.strip()
    negative = False
    if cleaned.startswith("(") and cleaned.endswith(")"):
        negative, cleaned = True, cleaned[1:-1].strip()
    cleaned = cleaned.removesuffix("/-").strip()
    for _ in range(2):  # The sign may come before or after the currency mark.
        if cleaned.startswith(("-", "+")):
            negative = negative or cleaned[0] == "-"
            cleaned = cleaned[1:].strip()
        cleaned = _CURRENCY_MARK.sub("", cleaned).strip()
    if not _NUMBER.fullmatch(cleaned):
        return None
    digits = cleaned.replace(",", "")
    if len(digits.split(".")[0]) > 14:
        return None
    value = Decimal(digits)
    return -value if negative else value


def amounts_in(text: str) -> list[tuple[str, Decimal]]:
    """All amounts in a longer text, ignoring percentages such as "@ 9%"."""
    text = re.sub(r"\d+(?:\.\d+)?\s*%", " ", text)
    text = re.sub(r"(?<![\w.])-\s+(?=\d)", "-", text)
    found = []
    for token in text.split():
        token = token.strip(":;|=")
        value = parse_amount(token)
        if value is not None:
            found.append((token, value))
    return found


def parse_quantity(text: str) -> tuple[Decimal | None, str | None]:
    """A quantity, with the unit if it is written in the same cell."""
    match = re.fullmatch(r"\s*(\S+?)\s*([A-Za-z]{1,10}\.?)?\s*", text)
    if not match:
        return None, None
    value = parse_amount(match.group(1))
    return (value, match.group(2)) if value is not None else (None, None)


def _make_date(year: int, month: int, day: int) -> date | None:
    if year < 100:
        year += 2000
    try:
        return date(year, month, day)
    except ValueError:
        return None


def find_date(text: str) -> tuple[str, date] | None:
    """The first valid date. Numeric dates are read day first (DD/MM/YYYY)."""
    candidates: list[tuple[int, str, date | None]] = []
    for match in _ISO_DATE.finditer(text):
        year, month, day = (int(part) for part in match.groups())
        candidates.append((match.start(), match.group(0), _make_date(year, month, day)))
    for match in _NUMERIC_DATE.finditer(text):
        day, month, year = int(match[1]), int(match[3]), int(match[4])
        candidates.append((match.start(), match.group(0), _make_date(year, month, day)))
    for match in _DAY_MONTH_NAME.finditer(text):
        month = _MONTHS.get(match[2].lower())
        if month:
            value = _make_date(int(match[3]), month, int(match[1]))
            candidates.append((match.start(), match.group(0), value))
    for match in _MONTH_NAME_DAY.finditer(text):
        month = _MONTHS.get(match[1].lower())
        if month:
            value = _make_date(int(match[3]), month, int(match[2]))
            candidates.append((match.start(), match.group(0), value))
    for _, raw, value in sorted(candidates, key=lambda item: item[0]):
        if value is not None:
            return raw, value
    return None


def find_gstins(text: str) -> list[str]:
    return _GSTIN.findall(text.upper())


def currencies_in(text: str) -> set[str]:
    return {code for code, pattern in _CURRENCIES.items() if pattern.search(text)}
