from datetime import date
from decimal import Decimal

import pytest

from app.extraction.values import (
    amounts_in,
    currencies_in,
    find_date,
    find_gstins,
    parse_amount,
    parse_quantity,
)


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("1,39,240.00", "139240.00"),
        ("12,34,56,789.50", "123456789.50"),
        ("139,240.00", "139240.00"),
        ("1000", "1000"),
        ("Rs. 1,180.00", "1180.00"),
        ("Rs.1,180/-", "1180"),
        ("INR 500.00", "500.00"),
        ("₹ 45.5", "45.5"),
        ("-0.40", "-0.40"),
        ("(0.40)", "-0.40"),
        ("Rs. -12.00", "-12.00"),
    ],
)
def test_amounts(text: str, value: str) -> None:
    assert parse_amount(text) == Decimal(value)


@pytest.mark.parametrize(
    "text",
    ["", "abc", "12,34", "1.234,50", "1,2,3", "1 000", "12.123456", "10 pcs", "9%", "05/11/2026"],
)
def test_unclear_amounts_are_not_guessed(text: str) -> None:
    assert parse_amount(text) is None


def test_percentages_are_not_amounts() -> None:
    values = [value for _, value in amounts_in("CGST @ 9% : 9,225.00")]
    assert values == [Decimal("9225.00")]
    assert [value for _, value in amounts_in("Round Off - 0.40")] == [Decimal("-0.40")]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("100", (Decimal("100"), None)),
        ("100 Nos", (Decimal("100"), "Nos")),
        ("2.5kg", (Decimal("2.5"), "kg")),
        ("570 0", (None, None)),
        ("ten", (None, None)),
    ],
)
def test_quantities(text: str, expected: tuple) -> None:
    assert parse_quantity(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "05/11/2026",
        "5-11-2026",
        "05.11.2026",
        "05/11/26",
        "2026-11-05",
        "5 Nov 2026",
        "05-Nov-26",
        "5 November, 2026",
        "November 5, 2026",
        "Dated: 05/11/2026 (Thu)",
    ],
)
def test_dates_are_read_day_first(text: str) -> None:
    assert find_date(text)[1] == date(2026, 11, 5)


@pytest.mark.parametrize("text", ["", "31/02/2026", "05/13/2026", "INV/2026/00042", "1.5.2"])
def test_invalid_dates_are_not_reinterpreted(text: str) -> None:
    assert find_date(text) is None


def test_gstins() -> None:
    assert find_gstins("GSTIN/UIN: 27abcde1234f1z5.") == ["27ABCDE1234F1Z5"]
    assert find_gstins("X27ABCDE1234F1Z59") == []


@pytest.mark.parametrize(
    ("text", "codes"),
    [
        ("Rs. 100", {"INR"}),
        ("INR 5", {"INR"}),
        ("₹5", {"INR"}),
        ("USD 10", {"USD"}),
        ("Stores 10 pcs", set()),
        ("Engineers", set()),
    ],
)
def test_currency_marks(text: str, codes: set) -> None:
    assert currencies_in(text) == codes
