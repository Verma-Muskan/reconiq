from decimal import Decimal

import pytest

from app.domain.reconciliation import normalize
from app.domain.reconciliation.amounts import money, plain, to_paisa, total_of, within

D = Decimal


@pytest.mark.parametrize("variant", ["PO-1001", "po 1001", " PO/1001 ", "Po.1001"])
def test_identifiers_ignore_case_spacing_and_punctuation(variant: str) -> None:
    assert normalize.identifier(variant) == "PO1001"


def test_leading_zeros_are_significant() -> None:
    assert normalize.identifier("INV-0042") != normalize.identifier("INV-42")


@pytest.mark.parametrize("value", [None, "", "  ", "--/"])
def test_identifier_without_content_is_missing(value: str | None) -> None:
    assert normalize.identifier(value) is None


@pytest.mark.parametrize(
    "variant",
    [
        "Sharma Traders Private Limited",
        "SHARMA TRADERS PVT. LTD.",
        "M/s Sharma Traders Pvt Ltd",
        "Sharma Traders (P) Ltd",
    ],
)
def test_vendor_name_variants_are_equal(variant: str) -> None:
    assert normalize.vendor_name(variant) == "sharma traders private limited"


def test_ampersand_equals_and() -> None:
    assert normalize.vendor_name("Rao & Sons") == normalize.vendor_name("Rao and Sons")


def test_core_name_drops_only_the_legal_form() -> None:
    assert normalize.vendor_core_name("sharma traders private limited") == "sharma traders"
    assert normalize.vendor_core_name("limited") == "limited"


def test_decimal_points_are_preserved_in_descriptions() -> None:
    assert normalize.description("Wire 1.5 mm") != normalize.description("Wire 15 mm")
    assert normalize.numbers_in("wire 1.5 mm") == ("1.5",)


def test_devanagari_vowel_signs_are_not_dropped() -> None:
    assert normalize.description("कील") != normalize.description("काल")


@pytest.mark.parametrize(("alias", "unit"), [("Nos.", "pcs"), ("EACH", "pcs"), ("Kgs", "kg")])
def test_unit_synonyms(alias: str, unit: str) -> None:
    assert normalize.unit(alias) == unit


def test_units_are_never_converted() -> None:
    assert normalize.unit("g") != normalize.unit("kg")
    assert normalize.unit("box") != normalize.unit("pcs")


def test_similarity_does_not_depend_on_argument_order() -> None:
    left, right = "steel bracket heavy duty", "heavy duty steel brackets"
    assert normalize.similarity(left, right) == normalize.similarity(right, left)


@pytest.mark.parametrize(
    ("value", "valid"),
    [
        ("27ABCDE1234F1Z5", True),
        ("27 abcde 1234 f1z5", True),
        ("27ABCDE1234F1Z", False),
        ("XXABCDE1234F1Z5", False),
        ("27ABCDE1234F1A5", False),
    ],
)
def test_gstin_format(value: str, valid: bool) -> None:
    assert normalize.gstin_is_well_formed(value) is valid


@pytest.mark.parametrize(
    ("actual", "absolute", "percent", "expected_result"),
    [
        ("101.00", "1", "0", True),  # exactly on the limit
        ("101.01", "1", "0", False),
        ("99.00", "1", "0", True),  # below counts the same way
        ("102.00", "0", "2", True),
        ("102.01", "0", "2", False),
        ("105.00", "1", "5", True),  # the larger limit applies
        ("100.01", "0", "0", False),
    ],
)
def test_tolerance(actual: str, absolute: str, percent: str, expected_result: bool) -> None:
    assert within(D("100"), D(actual), D(absolute), D(percent)) is expected_result


def test_percentage_tolerance_of_zero_expected_is_zero() -> None:
    assert not within(D("0"), D("1"), D("0"), D("50"))


def test_rounding_to_paisa_is_half_up() -> None:
    assert to_paisa(D("2.675")) == D("2.68")


def test_total_is_unknown_if_any_value_is_missing() -> None:
    assert total_of([D("1"), None]) is None
    assert total_of([]) is None
    assert total_of([D("0.1"), D("0.2")]) == D("0.3")


def test_formatting() -> None:
    assert money(D("1180")) == "1180.00"
    assert money(D("0.0050")) == "0.005"
    assert plain(D("100.0000")) == "100"
    assert plain(D("1E+3")) == "1000"
    assert money(None) is None
