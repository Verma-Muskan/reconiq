"""Exact arithmetic for the agent. The model never calculates; it asks for a result."""

import ast
import operator
from decimal import Decimal, DivisionByZero, InvalidOperation

MAX_LENGTH = 200
_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_UNARY = {ast.USub: operator.neg, ast.UAdd: operator.pos}


class CalculationError(ValueError):
    pass


def _evaluate(node: ast.AST, source: str) -> Decimal:
    if isinstance(node, ast.Expression):
        return _evaluate(node.body, source)
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        text = ast.get_source_segment(source, node)
        return Decimal(text or "")
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        return _BINARY[type(node.op)](_evaluate(node.left, source), _evaluate(node.right, source))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_evaluate(node.operand, source))
    raise CalculationError("Only numbers, + - * / and brackets are allowed.")


def calculate(expression: str) -> Decimal:
    """Evaluates plain arithmetic with Decimal. Amounts must be written without commas."""
    text = expression.strip()
    if not text or len(text) > MAX_LENGTH:
        raise CalculationError("Give an expression of up to 200 characters.")
    try:
        tree = ast.parse(text, mode="eval")
        return _evaluate(tree, text).quantize(Decimal("0.0001"))
    except CalculationError:
        raise
    except (SyntaxError, InvalidOperation, DivisionByZero, ValueError, TypeError) as error:
        raise CalculationError("The expression could not be calculated.") from error
