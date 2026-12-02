from decimal import Decimal

import pytest

from app.agent.calculator import CalculationError, calculate


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("12*1500.50", "18006.0000"),
        ("(100+18)*0.18", "21.2400"),
        ("-5 + 2", "-3.0000"),
        ("0.1+0.2", "0.3000"),  # exact, unlike binary floating point
        ("10/4", "2.5000"),
    ],
)
def test_calculates_exactly(expression: str, expected: str) -> None:
    assert calculate(expression) == Decimal(expected)


@pytest.mark.parametrize(
    "expression",
    [
        "",
        "1/0",
        "2**10",
        "__import__('os')",
        "abs(-1)",
        "1,000+1",
        "a+1",
        "'x'*3",
        "1+" + "1" * 300,
    ],
)
def test_rejects_anything_but_arithmetic(expression: str) -> None:
    with pytest.raises(CalculationError):
        calculate(expression)
