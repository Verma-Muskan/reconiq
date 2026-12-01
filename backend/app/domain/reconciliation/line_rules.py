"""Rules about line items: pairing, presence, quantity, unit price and line arithmetic."""

from app.domain.enums import CheckStatus, DiscrepancyType, DocumentType, Severity
from app.domain.reconciliation.amounts import money, plain, to_paisa, total_of, within
from app.domain.reconciliation.context import LABELS, Context
from app.domain.reconciliation.matching import Group, Row, build_rows
from app.schemas.reconciliation import LineComparison, MatchMethod, SourceRef

PO = DocumentType.PURCHASE_ORDER
INVOICE = DocumentType.INVOICE
GRN = DocumentType.GOODS_RECEIPT

_UNMATCHED = DiscrepancyType.UNMATCHED_LINE_ITEM
_QUANTITY = DiscrepancyType.QUANTITY_MISMATCH
_STATUS_ORDER = (CheckStatus.MISMATCH, CheckStatus.MISSING, CheckStatus.NEEDS_REVIEW)


def _sources(group: Group | None, field_name: str) -> list[SourceRef]:
    if group is None:
        return []
    return [doc.ref(field_name, line.line_no) for doc, line in group.lines]


def _any_receipt_lines(ctx: Context) -> bool:
    return any(receipt.data.line_items for receipt in ctx.receipts)


def _check_pairing(ctx: Context, row: Row) -> None:
    for side, method in row.methods.items():
        if method not in (MatchMethod.FUZZY, MatchMethod.AMBIGUOUS):
            continue
        reason = (
            "was paired by a similar, not identical, identification"
            if method is MatchMethod.FUZZY
            else "has more than one possible match"
        )
        anchor = row.get(PO) or row.get(INVOICE)
        ctx.add(
            f"line.pairing.{side}",
            CheckStatus.NEEDS_REVIEW,
            "line_items",
            f"The {LABELS[side]} line {reason}. Confirm the pairing.",
            kind=_UNMATCHED,
            expected=anchor.lines[0][1].description,
            actual=row.groups[side].lines[0][1].description,
            sources=_sources(anchor, "description") + _sources(row.get(side), "description"),
            line_key=row.key,
            action="Confirm or change the line pairing.",
        )


def _check_presence(ctx: Context, row: Row) -> None:
    order, invoice, receipt = row.get(PO), row.get(INVOICE), row.get(GRN)

    def add(rule, status, text, group, severity=Severity.MEDIUM) -> None:
        ctx.add(
            f"line.{rule}",
            status,
            "line_items",
            text,
            kind=_UNMATCHED,
            severity=severity,
            sources=_sources(group, "description"),
            line_key=row.key,
            action="Check whether the item was ordered, billed and received.",
        )

    # A document with no line items at all is reported once as missing data. Treating
    # that as "item absent" would produce false findings for every other line.
    order_has_lines = bool(ctx.order and ctx.order.data.line_items)
    invoice_has_lines = bool(ctx.invoice and ctx.invoice.data.line_items)

    if order_has_lines and order is None:
        if invoice:
            add(
                "billed_not_ordered",
                CheckStatus.MISMATCH,
                "A billed item is not on the purchase order.",
                invoice,
                Severity.HIGH,
            )
        if receipt:
            add(
                "received_not_ordered",
                CheckStatus.MISMATCH,
                "A received item is not on the purchase order.",
                receipt,
            )
    if order and invoice_has_lines and invoice is None:
        add(
            "ordered_not_billed",
            CheckStatus.NEEDS_REVIEW,
            "An ordered item is not on the invoice.",
            order,
        )
    if order and _any_receipt_lines(ctx) and receipt is None:
        add(
            "ordered_not_received",
            CheckStatus.NEEDS_REVIEW,
            "An ordered item is not on any goods receipt.",
            order,
        )
    if ctx.order is None and receipt and invoice_has_lines and invoice is None:
        add(
            "received_not_billed",
            CheckStatus.NEEDS_REVIEW,
            "A received item is not on the invoice.",
            receipt,
        )


def _note_unstated_units(ctx: Context, row: Row) -> None:
    """Quantities are compared when a unit is unstated, so the assumption is shown."""
    stated = [kind for kind, group in row.groups.items() if group.units]
    unstated = [kind for kind, group in row.groups.items() if not group.units]
    if not stated or not unstated:
        return
    ctx.add(
        "line.unit_not_stated",
        CheckStatus.MISSING,
        "unit",
        f"No unit on the {', '.join(LABELS[kind] for kind in unstated)}; "
        "quantities are assumed to use the same unit.",
        kind=_QUANTITY,
        sources=[ref for kind in unstated for ref in _sources(row.get(kind), "unit")],
        line_key=row.key,
        informational=True,
    )


def _check_quantity(
    ctx: Context,
    row: Row,
    rule: str,
    expected_side: DocumentType,
    actual_side: DocumentType,
    verbs: tuple[str, str],
    over_severity: Severity,
) -> None:
    expected_group, actual_group = row.get(expected_side), row.get(actual_side)
    if expected_group is None or actual_group is None:
        return
    expected, actual = expected_group.quantity, actual_group.quantity
    verb, reference = verbs
    tolerances = ctx.data.tolerances
    units = expected_group.units | actual_group.units
    if len(units) > 1:
        status = CheckStatus.NEEDS_REVIEW
        text = f"Quantities use different units ({', '.join(sorted(units))})."
    elif expected is None or actual is None:
        status = CheckStatus.MISSING
        text = f"The {verb} quantity cannot be compared with the {reference} quantity."
    elif within(expected, actual, tolerances.quantity_abs, tolerances.quantity_pct):
        status = CheckStatus.MATCHED
        suffix = "" if expected == actual else " within tolerance"
        text = f"The {verb} quantity matches the {reference} quantity{suffix}."
    elif actual > expected:
        status = CheckStatus.MISMATCH
        text = f"The {verb} quantity is higher than the {reference} quantity."
    else:
        status = CheckStatus.NEEDS_REVIEW
        text = f"The {verb} quantity is lower than the {reference} quantity (possibly partial)."
    ctx.add(
        f"line.quantity.{rule}",
        status,
        "quantity",
        text,
        kind=_QUANTITY,
        severity=over_severity,
        expected=plain(expected),
        actual=plain(actual),
        sources=_sources(expected_group, "quantity") + _sources(actual_group, "quantity"),
        line_key=row.key,
        action="Verify the quantities against the order and delivery records.",
    )


def _check_billed_not_received(ctx: Context, row: Row) -> None:
    invoice = row.get(INVOICE)
    if invoice is None or not ctx.receipts or row.get(GRN) is not None:
        return
    quantity = invoice.quantity
    if quantity is None or not _any_receipt_lines(ctx):
        status = CheckStatus.MISSING
    elif quantity <= ctx.data.tolerances.quantity_abs:
        status = CheckStatus.NEEDS_REVIEW
    else:
        status = CheckStatus.MISMATCH
    ctx.add(
        "line.quantity.invoice_vs_goods_receipt",
        status,
        "quantity",
        "A billed item does not appear on any goods receipt.",
        kind=_QUANTITY,
        severity=Severity.HIGH,
        expected="0",
        actual=plain(quantity),
        sources=_sources(invoice, "quantity"),
        line_key=row.key,
        action="Confirm delivery before accepting the billed quantity.",
    )


def _check_unit_price(ctx: Context, row: Row) -> None:
    order, invoice = row.get(PO), row.get(INVOICE)
    if order is None or invoice is None:
        return
    ordered, billed = set(order.prices), set(invoice.prices)
    units = order.units | invoice.units
    tolerances = ctx.data.tolerances
    expected = actual = None
    if None in ordered or None in billed:
        status = CheckStatus.MISSING
        text = "The unit price cannot be compared because it is missing."
    elif len(units) > 1:
        status = CheckStatus.NEEDS_REVIEW
        text = f"Unit prices are for different units ({', '.join(sorted(units))})."
    elif len(ordered) > 1 or len(billed) > 1:
        status = CheckStatus.NEEDS_REVIEW
        text = "The same item has more than one unit price."
    else:
        expected, actual = next(iter(ordered)), next(iter(billed))
        if within(expected, actual, tolerances.unit_price_abs, tolerances.unit_price_pct):
            status = CheckStatus.MATCHED
            suffix = "" if expected == actual else " within tolerance"
            text = f"The unit price matches{suffix}."
        else:
            status = CheckStatus.MISMATCH
            text = "The billed unit price differs from the ordered unit price."

    def listed(prices: set) -> str | None:
        known = sorted(price for price in prices if price is not None)
        return ", ".join(money(price) for price in known) or None

    ctx.add(
        "line.unit_price",
        status,
        "unit_price",
        text,
        kind=DiscrepancyType.UNIT_PRICE_MISMATCH,
        severity=Severity.HIGH,
        expected=listed(ordered),
        actual=listed(billed),
        sources=_sources(order, "unit_price") + _sources(invoice, "unit_price"),
        line_key=row.key,
        action="Compare the price with the agreed purchase order price.",
    )


def _check_line_arithmetic(ctx: Context, row: Row) -> None:
    tolerances = ctx.data.tolerances
    for side, group in row.groups.items():
        for doc, line in group.lines:
            quantity, price, total = line.quantity, line.unit_price, line.total_amount
            complete = None not in (quantity, price, total)
            # Goods receipts usually carry no prices, so only check them when present.
            if side is GRN and not complete:
                continue
            expected = None
            if quantity is not None and price is not None:
                expected = to_paisa(quantity * price)
            if not complete:
                status = CheckStatus.MISSING
                text = f"The {doc.label} line total cannot be verified: a value is missing."
            elif within(expected, total, tolerances.total_abs, tolerances.total_pct):
                status = CheckStatus.MATCHED
                text = f"The {doc.label} line total equals quantity times unit price."
            else:
                status = CheckStatus.MISMATCH
                text = f"The {doc.label} line total does not equal quantity times unit price."
            ctx.add(
                f"line.arithmetic.{side}",
                status,
                "total_amount",
                text,
                kind=(
                    DiscrepancyType.INVOICE_AMOUNT_MISMATCH
                    if side is INVOICE
                    else DiscrepancyType.MISSING_OR_INVALID_FIELD
                ),
                expected=money(expected),
                actual=money(total),
                sources=[doc.ref("total_amount", line.line_no)],
                line_key=row.key,
                action="Check the line for a discount, charge or reading error.",
            )


def _check_receipt_totals(ctx: Context) -> None:
    for doc in ctx.receipts:
        stated = doc.data.total_received_quantity
        if stated is None:
            continue
        lines = doc.data.line_items
        computed = total_of(line.quantity for line in lines)
        units = {line.unit.casefold() for line in lines if line.unit}
        tolerances = ctx.data.tolerances
        if len(units) > 1:
            status, informational = CheckStatus.NEEDS_REVIEW, True
            text = "The total received quantity mixes units and was not verified."
        elif computed is None:
            status, informational = CheckStatus.MISSING, False
            text = "The total received quantity cannot be verified: a quantity is missing."
        elif within(computed, stated, tolerances.quantity_abs, tolerances.quantity_pct):
            status, informational = CheckStatus.MATCHED, False
            text = "The total received quantity matches the lines."
        else:
            status, informational = CheckStatus.MISMATCH, False
            text = "The total received quantity does not equal the sum of the lines."
        ctx.add(
            "grn.total_received_quantity",
            status,
            "total_received_quantity",
            text,
            kind=_QUANTITY,
            expected=plain(computed),
            actual=plain(stated),
            sources=[doc.ref("total_received_quantity")],
            action="Check the goods receipt lines and total.",
            informational=informational,
        )


def check_lines(ctx: Context) -> list[LineComparison]:
    rows, unusable = build_rows(ctx)
    for override in unusable:
        ctx.add(
            "line.override_not_applied",
            CheckStatus.NEEDS_REVIEW,
            "line_items",
            f"A manual pairing for line {override.line_no} no longer applies.",
            kind=_UNMATCHED,
            action="Pair the line again.",
        )

    comparisons = []
    for row in rows:
        first = len(ctx.checks)
        _check_pairing(ctx, row)
        _check_presence(ctx, row)
        _note_unstated_units(ctx, row)
        _check_quantity(
            ctx, row, "invoice_vs_purchase_order", PO, INVOICE, ("billed", "ordered"),
            Severity.HIGH,
        )  # fmt: skip
        _check_quantity(
            ctx, row, "goods_receipt_vs_purchase_order", PO, GRN, ("received", "ordered"),
            Severity.MEDIUM,
        )  # fmt: skip
        _check_quantity(
            ctx, row, "invoice_vs_goods_receipt", GRN, INVOICE, ("billed", "received"),
            Severity.HIGH,
        )  # fmt: skip
        _check_billed_not_received(ctx, row)
        _check_unit_price(ctx, row)
        _check_line_arithmetic(ctx, row)

        statuses = {check.status for check in ctx.checks[first:] if not check.informational}
        status = next((s for s in _STATUS_ORDER if s in statuses), CheckStatus.MATCHED)
        # A row seen by only one document type has nothing to be matched against.
        if status is CheckStatus.MATCHED and len(row.groups) < 2:
            status = CheckStatus.MISSING
        comparisons.append(
            LineComparison(
                line_key=row.key,
                status=status,
                **{
                    name: (
                        row.groups[kind].side(row.methods.get(kind)) if kind in row.groups else None
                    )
                    for name, kind in (
                        ("purchase_order", PO),
                        ("invoice", INVOICE),
                        ("goods_receipt", GRN),
                    )
                },
            )
        )
    _check_receipt_totals(ctx)
    return comparisons
