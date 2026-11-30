from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.batch import BatchCreate
from app.schemas.documents import FieldEvidence, InvoiceData, LineItem
from app.schemas.reconciliation import Tolerances


def test_incomplete_invoice_is_accepted_with_fields_left_missing() -> None:
    invoice = InvoiceData(invoice_number="INV-1")
    assert invoice.total_amount is None
    assert invoice.currency is None
    assert invoice.line_items == []


def test_blank_text_is_treated_as_missing() -> None:
    invoice = InvoiceData(invoice_number="   ", vendor_name="", total_amount=" ")
    assert invoice.invoice_number is None
    assert invoice.vendor_name is None
    assert invoice.total_amount is None


def test_amounts_are_exact_decimals() -> None:
    invoice = InvoiceData.model_validate_json('{"subtotal": "0.10", "tax": 0.2}')
    assert isinstance(invoice.tax, Decimal)
    assert invoice.subtotal + invoice.tax == Decimal("0.30")


def test_zero_is_a_value_and_not_missing() -> None:
    assert LineItem(line_no=1, quantity=0).quantity == Decimal("0")


@pytest.mark.parametrize("value", ["1.23456", "NaN", "Infinity", "100000000000000.5", "abc"])
def test_values_the_database_cannot_hold_exactly_are_rejected(value: str) -> None:
    with pytest.raises(ValidationError):
        LineItem(line_no=1, unit_price=value)


def test_unknown_field_is_rejected() -> None:
    with pytest.raises(ValidationError):
        InvoiceData(invoice_no="INV-1")


def test_confidence_is_optional_and_bounded() -> None:
    evidence = FieldEvidence(document_id=uuid4(), field="total_amount", method="pdf_text")
    assert evidence.confidence is None
    with pytest.raises(ValidationError):
        FieldEvidence(document_id=uuid4(), field="x", method="ocr", confidence=1.5)


def test_default_tolerances() -> None:
    tolerances = Tolerances()
    assert tolerances.total_abs == Decimal("1.00")
    assert tolerances.unit_price_abs == Decimal("0.01")
    assert tolerances.quantity_abs == Decimal("0")


@pytest.mark.parametrize("values", [{"total_abs": "-1"}, {"quantity_pct": "101"}])
def test_invalid_tolerances_are_rejected(values: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        Tolerances(**values)


@pytest.mark.parametrize("name", ["", "   ", "x" * 201])
def test_batch_name_is_required_and_limited(name: str) -> None:
    with pytest.raises(ValidationError):
        BatchCreate(name=name)
