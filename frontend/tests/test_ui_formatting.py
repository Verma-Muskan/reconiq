import pytest

from formatting import (
    discrepancy_value,
    indian,
    label,
    money,
    parse_date,
    parse_number,
    plain_number,
    show_date,
)


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ("0", "0.00"),
        ("999", "999.00"),
        ("1000", "1,000.00"),
        ("139240", "1,39,240.00"),
        ("123456789.5", "12,34,56,789.50"),
        ("-1500.25", "-1,500.25"),
        ("0.1255", "0.1255"),  # precision is never hidden
        ("1180.0000", "1,180.00"),
        (None, "—"),
        ("abc", "—"),
    ],
)
def test_indian_grouping(value: str | None, text: str) -> None:
    assert indian(value) == text


def test_money() -> None:
    assert money("1000", "INR") == "₹1,000.00"
    assert money("1000", None) == "₹1,000.00"
    assert money("1000", "USD") == "USD 1,000.00"


def test_plain_number_keeps_large_values_exact() -> None:
    assert plain_number("12345678901234.5678") == "12345678901234.5678"
    assert plain_number("100.0000") == "100"
    assert plain_number(None) == ""


@pytest.mark.parametrize(
    ("typed", "value"),
    [
        ("1,20,950.00", "120950.00"),
        ("120,950", "120950"),
        ("₹ 45.50", "45.50"),
        ("Rs.100", "100"),
        ("-0.40", "-0.40"),
        ("  ", None),
        (None, None),
    ],
)
def test_numbers_a_person_types(typed: str | None, value: str | None) -> None:
    assert parse_number(typed) == value


@pytest.mark.parametrize("typed", ["12,34", "1.234,50", "ten", "1 000", "NaN", "1e5"])
def test_unclear_numbers_are_refused(typed: str) -> None:
    with pytest.raises(ValueError, match="not a number"):
        parse_number(typed)


@pytest.mark.parametrize("typed", ["05/11/2026", "5-11-2026", "05.11.2026", "2026-11-05"])
def test_dates_are_day_first(typed: str) -> None:
    assert parse_date(typed) == "2026-11-05"
    assert show_date("2026-11-05") == "05/11/2026"


@pytest.mark.parametrize("typed", ["31/02/2026", "11/31/2026", "05/11/26", "yesterday"])
def test_invalid_dates_are_refused(typed: str) -> None:
    with pytest.raises(ValueError, match="DD/MM/YYYY"):
        parse_date(typed)


def test_labels() -> None:
    assert label("po_number_mismatch") == "PO number mismatch"
    assert label("vendor_gstin") == "Vendor GSTIN"
    assert label("line_items[2].unit_price") == "Line 2 unit price"


def test_discrepancy_values() -> None:
    assert discrepancy_value("unit_price_mismatch", "1000.00, 1180.00") == "1,000.00, 1,180.00"
    assert discrepancy_value("quantity_mismatch", "1000") == "1000"
    assert discrepancy_value("tax_mismatch", None) == "—"
