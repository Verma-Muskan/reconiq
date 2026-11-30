"""Inputs and outputs of the reconciliation engine."""

from decimal import Decimal

from pydantic import Field

from app.domain.enums import CheckStatus
from app.schemas.common import DecimalValue, StrictModel
from app.schemas.documents import FieldEvidence


class Tolerances(StrictModel):
    """A difference passes if it is within max(absolute, percent of the expected value).

    Percentages are expressed as 0-100.
    """

    total_abs: DecimalValue = Field(default=Decimal("1.00"), ge=0)
    total_pct: DecimalValue = Field(default=Decimal("0"), ge=0, le=100)
    unit_price_abs: DecimalValue = Field(default=Decimal("0.01"), ge=0)
    unit_price_pct: DecimalValue = Field(default=Decimal("0"), ge=0, le=100)
    quantity_abs: DecimalValue = Field(default=Decimal("0"), ge=0)
    quantity_pct: DecimalValue = Field(default=Decimal("0"), ge=0, le=100)


class FieldCheck(StrictModel):
    """The outcome of one rule, with both values and the evidence behind them."""

    rule_id: str
    status: CheckStatus
    field: str
    line_key: str | None = None
    expected: str | None = None
    actual: str | None = None
    explanation: str
    sources: list[FieldEvidence] = Field(default_factory=list)
