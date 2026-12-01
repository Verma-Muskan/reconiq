"""Rules about header amounts: arithmetic, GST breakdown and invoice against PO."""

from decimal import Decimal

from app.domain.enums import CheckStatus, DiscrepancyType, DocumentType, Severity
from app.domain.reconciliation.amounts import money, total_of, within
from app.domain.reconciliation.context import Context, Doc

LARGEST_ROUND_OFF = Decimal("1.00")

_INVALID = DiscrepancyType.MISSING_OR_INVALID_FIELD


def _close(ctx: Context, expected: Decimal, actual: Decimal) -> bool:
    tolerances = ctx.data.tolerances
    return within(expected, actual, tolerances.total_abs, tolerances.total_pct)


def _passed(expected: Decimal, actual: Decimal) -> str:
    return "matches" if expected == actual else "matches within tolerance"


def _arithmetic_kind(doc: Doc) -> DiscrepancyType:
    if doc.type is DocumentType.INVOICE:
        return DiscrepancyType.INVOICE_AMOUNT_MISMATCH
    return _INVALID


def _components(doc: Doc) -> list[Decimal]:
    data = doc.data
    return [value for value in (data.cgst, data.sgst, data.igst) if value is not None]


def _stated_tax(doc: Doc) -> Decimal | None:
    if doc.data.tax is not None:
        return doc.data.tax
    parts = _components(doc)
    return sum(parts, Decimal(0)) if parts else None


def _check_subtotal(ctx: Context, doc: Doc, line_sum: Decimal | None) -> None:
    subtotal = doc.data.subtotal
    rule = f"{doc.type}.subtotal_arithmetic"
    if subtotal is None:
        ctx.add(
            rule,
            CheckStatus.MISSING,
            "subtotal",
            f"The {doc.label} states no subtotal.",
            kind=_INVALID,
            sources=[doc.ref("subtotal")],
            informational=True,
        )
        return
    if line_sum is None:
        status = CheckStatus.MISSING
        text = f"The {doc.label} subtotal cannot be verified: a line total is missing."
    elif _close(ctx, line_sum, subtotal):
        status = CheckStatus.MATCHED
        text = f"The {doc.label} subtotal {_passed(line_sum, subtotal)} the sum of the lines."
    else:
        status = CheckStatus.MISMATCH
        text = f"The {doc.label} subtotal does not equal the sum of its line totals."
    ctx.add(
        rule,
        status,
        "subtotal",
        text,
        kind=_arithmetic_kind(doc),
        expected=money(line_sum),
        actual=money(subtotal),
        sources=[doc.ref("subtotal")],
        action="Check the line items and subtotal against the document.",
    )


def _check_gst(ctx: Context, doc: Doc) -> None:
    data = doc.data
    parts = _components(doc)
    if not parts:
        return

    def add(rule: str, status: CheckStatus, name: str, text: str, left, right) -> None:
        ctx.add(
            f"{doc.type}.{rule}",
            status,
            name,
            text,
            kind=DiscrepancyType.TAX_MISMATCH,
            expected=money(left),
            actual=money(right),
            sources=[doc.ref(item) for item in ("cgst", "sgst", "igst", "tax")],
            action="Check the GST breakdown on the document.",
        )

    zero = Decimal(0)
    cgst, sgst, igst = data.cgst, data.sgst, data.igst
    if (cgst or zero) != zero or (sgst or zero) != zero:
        if (igst or zero) != zero:
            add(
                "gst_type",
                CheckStatus.MISMATCH,
                "igst",
                f"The {doc.label} charges IGST together with CGST or SGST.",
                zero,
                igst,
            )
        if cgst is None or sgst is None:
            add(
                "cgst_sgst",
                CheckStatus.MISSING,
                "cgst" if cgst is None else "sgst",
                f"The {doc.label} shows only one of CGST and SGST.",
                cgst,
                sgst,
            )
        elif _close(ctx, cgst, sgst):
            add("cgst_sgst", CheckStatus.MATCHED, "sgst", "CGST equals SGST.", cgst, sgst)
        else:
            add(
                "cgst_sgst",
                CheckStatus.MISMATCH,
                "sgst",
                f"CGST and SGST differ on the {doc.label}.",
                cgst,
                sgst,
            )
    if data.tax is not None:
        component_sum = sum(parts, zero)
        matches = _close(ctx, component_sum, data.tax)
        add(
            "tax_breakdown",
            CheckStatus.MATCHED if matches else CheckStatus.MISMATCH,
            "tax",
            f"The {doc.label} tax {'matches' if matches else 'does not match'} "
            "the sum of its GST components.",
            component_sum,
            data.tax,
        )


def _check_total(ctx: Context, doc: Doc, line_sum: Decimal | None) -> None:
    data = doc.data
    rule = f"{doc.type}.total_arithmetic"
    total = data.total_amount
    base = data.subtotal if data.subtotal is not None else line_sum
    tax = _stated_tax(doc)
    expected = None
    if base is not None:
        expected = base + (tax or Decimal(0)) + (data.round_off or Decimal(0))

    if total is None:
        status, text = CheckStatus.MISSING, f"The {doc.label} has no total amount."
    elif expected is None:
        status = CheckStatus.MISSING
        text = f"The {doc.label} total cannot be verified: subtotal and line totals are missing."
    elif _close(ctx, expected, total):
        status = CheckStatus.MATCHED
        note = "" if tax is not None else " No tax is stated."
        text = f"The {doc.label} total {_passed(expected, total)} its components.{note}"
    elif tax is None:
        status = CheckStatus.MISSING
        text = f"The {doc.label} total differs from the amount before tax, and no tax is stated."
    else:
        status = CheckStatus.MISMATCH
        text = f"The {doc.label} total does not equal subtotal plus tax and round-off."
    ctx.add(
        rule,
        status,
        "total_amount",
        text,
        kind=_arithmetic_kind(doc),
        expected=money(expected),
        actual=money(total),
        sources=[doc.ref(name) for name in ("subtotal", "tax", "round_off", "total_amount")],
        action="Check subtotal, tax, round-off and total against the document.",
    )

    if data.round_off is not None and abs(data.round_off) > LARGEST_ROUND_OFF:
        ctx.add(
            f"{doc.type}.round_off",
            CheckStatus.NEEDS_REVIEW,
            "round_off",
            f"The {doc.label} round-off is unusually large.",
            kind=_arithmetic_kind(doc),
            actual=money(data.round_off),
            sources=[doc.ref("round_off")],
            action="Confirm that this is a rounding adjustment and not another charge.",
        )


def check_document_arithmetic(ctx: Context) -> None:
    for doc in (ctx.invoice, ctx.order):
        if doc is None:
            continue
        line_sum = total_of(line.total_amount for line in doc.data.line_items)
        _check_subtotal(ctx, doc, line_sum)
        _check_gst(ctx, doc)
        _check_total(ctx, doc, line_sum)


def _compare_amount(
    ctx: Context, field_name: str, title: str, *, over_is_mismatch: bool = True
) -> None:
    order, invoice = ctx.order, ctx.invoice
    expected = getattr(order.data, field_name)
    actual = getattr(invoice.data, field_name)
    if expected is None or actual is None:
        status = CheckStatus.MISSING
        text = f"The {title} cannot be compared because it is missing."
    elif _close(ctx, expected, actual):
        status = CheckStatus.MATCHED
        text = f"The invoice {title} {_passed(expected, actual)} the purchase order."
    elif actual > expected and over_is_mismatch:
        status = CheckStatus.MISMATCH
        text = f"The invoice {title} is higher than the purchase order."
    elif actual > expected:
        status = CheckStatus.NEEDS_REVIEW
        text = (
            f"The invoice {title} is higher than the purchase order, "
            "which does not state whether its total includes tax."
        )
    else:
        status = CheckStatus.NEEDS_REVIEW
        text = f"The invoice {title} is lower than the purchase order (possible part invoice)."
    ctx.add(
        f"amount.{field_name}",
        status,
        field_name,
        text,
        kind=DiscrepancyType.INVOICE_AMOUNT_MISMATCH,
        severity=Severity.HIGH,
        expected=money(expected),
        actual=money(actual),
        sources=[order.ref(field_name), invoice.ref(field_name)],
        action="Compare the billed amount with the ordered amount.",
    )


def check_invoice_against_order(ctx: Context) -> None:
    """Compare like with like. A PO total may or may not include tax."""
    order, invoice = ctx.order, ctx.invoice
    if order is None or invoice is None:
        return
    if order.data.subtotal is not None:
        _compare_amount(ctx, "subtotal", "subtotal")

    if _stated_tax(order) is not None:
        _compare_amount(ctx, "total_amount", "total")
        return

    # Tax basis unknown. An invoice that exceeds the PO even before tax is still too high.
    ordered = order.data.total_amount
    before_tax = invoice.data.subtotal
    exceeds_before_tax = (
        ordered is not None
        and before_tax is not None
        and before_tax > ordered
        and not _close(ctx, ordered, before_tax)
    )
    _compare_amount(ctx, "total_amount", "total", over_is_mismatch=exceeds_before_tax)
