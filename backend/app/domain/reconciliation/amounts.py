"""Exact decimal helpers."""

from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal

PAISA = Decimal("0.01")


def within(expected: Decimal, actual: Decimal, absolute: Decimal, percent: Decimal) -> bool:
    limit = max(absolute, abs(expected) * percent / Decimal(100))
    return abs(actual - expected) <= limit


def to_paisa(value: Decimal) -> Decimal:
    return value.quantize(PAISA, rounding=ROUND_HALF_UP)


def total_of(values: Iterable[Decimal | None]) -> Decimal | None:
    """The sum, or None if there are no values or any value is missing."""
    items = list(values)
    if not items or any(value is None for value in items):
        return None
    return sum(items, Decimal(0))


def money(value: Decimal | None) -> str | None:
    """At least two decimal places, without hiding further precision."""
    if value is None:
        return None
    rounded = to_paisa(value)
    return f"{rounded:f}" if rounded == value else plain(value)


def plain(value: Decimal | None) -> str | None:
    """No exponent and no trailing zeros."""
    if value is None:
        return None
    text = f"{value:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text
