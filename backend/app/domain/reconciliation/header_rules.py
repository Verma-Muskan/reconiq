"""Rules about documents as a whole: presence, required fields, parties and references."""

from app.domain.enums import CheckStatus, DiscrepancyType, Severity
from app.domain.reconciliation import normalize
from app.domain.reconciliation.context import Context, Doc

# Vendor names at least this similar are sent to review instead of being a mismatch.
SIMILAR_VENDOR = 0.8

_INVALID = DiscrepancyType.MISSING_OR_INVALID_FIELD


def check_documents_present(ctx: Context) -> None:
    present = {
        "invoice": ctx.invoice is not None,
        "purchase_order": ctx.order is not None,
        "goods_receipt": bool(ctx.receipts),
    }
    for name, is_present in present.items():
        label = name.replace("_", " ")
        if not is_present:
            ctx.add(
                f"documents.{name}",
                CheckStatus.MISSING,
                name,
                f"No {label} was provided.",
                kind=DiscrepancyType.MISSING_DOCUMENT,
                severity=Severity.HIGH,
                action=f"Upload the {label} and reconcile again.",
            )


def check_required_fields(ctx: Context) -> None:
    required: list[tuple[Doc, str]] = []
    if ctx.invoice:
        required += [(ctx.invoice, "invoice_number"), (ctx.invoice, "invoice_date")]
    required += [(receipt, "grn_number") for receipt in ctx.receipts]

    for doc, name in required:
        if getattr(doc.data, name) is None:
            ctx.add(
                f"required.{name}",
                CheckStatus.MISSING,
                name,
                f"The {doc.label} has no {name.replace('_', ' ')}.",
                kind=_INVALID,
                sources=[doc.ref(name)],
                action="Enter the value from the source document.",
            )

    for doc in ctx.documents:
        if not doc.data.line_items:
            ctx.add(
                "required.line_items",
                CheckStatus.MISSING,
                "line_items",
                f"No line items were found on the {doc.label}.",
                kind=_INVALID,
                sources=[doc.ref("line_items")],
                action="Add the line items from the source document.",
            )


def check_negative_values(ctx: Context) -> None:
    """Credit notes and returns are not modelled, so negative values need a person."""
    header_fields = ("subtotal", "tax", "cgst", "sgst", "igst", "total_amount",
                     "total_received_quantity")  # fmt: skip
    line_fields = ("quantity", "unit_price", "total_amount")
    for doc in ctx.documents:
        values = [(name, None, getattr(doc.data, name, None)) for name in header_fields]
        values += [
            (name, line.line_no, getattr(line, name))
            for line in doc.data.line_items
            for name in line_fields
        ]
        for name, line_no, value in values:
            if value is not None and value < 0:
                source = doc.ref(name, line_no)
                ctx.add(
                    "validity.negative_value",
                    CheckStatus.NEEDS_REVIEW,
                    source.field,
                    f"The {doc.label} has a negative value in {source.field}.",
                    kind=_INVALID,
                    actual=str(value),
                    sources=[source],
                    action="Confirm whether this is a return or credit, or correct the value.",
                )


def check_gstin_format(ctx: Context) -> None:
    for doc in ctx.documents:
        for name in ("vendor_gstin", "buyer_gstin"):
            value = getattr(doc.data, name, None)
            if value is not None and not normalize.gstin_is_well_formed(value):
                ctx.add(
                    "validity.gstin_format",
                    CheckStatus.NEEDS_REVIEW,
                    name,
                    f"The {name.replace('_', ' ')} on the {doc.label} is not a valid format.",
                    kind=_INVALID,
                    actual=value,
                    sources=[doc.ref(name)],
                    action="Compare the GSTIN with the source document.",
                )


def _names_clearly_differ(expected: Doc, actual: Doc) -> bool:
    left = normalize.vendor_name(expected.data.vendor_name)
    right = normalize.vendor_name(actual.data.vendor_name)
    if left is None or right is None:
        return False
    core_left, core_right = normalize.vendor_core_name(left), normalize.vendor_core_name(right)
    return normalize.similarity(core_left, core_right) < SIMILAR_VENDOR


def _compare_vendor(ctx: Context, expected: Doc, actual: Doc) -> None:
    """GSTIN is the strongest identifier, then vendor ID, then the name."""
    rule = f"vendor.{actual.type}_vs_{expected.type}"
    pair = f"{actual.label} and {expected.label}"

    def add(status: CheckStatus, name: str, text: str, left: str | None, right: str | None):
        ctx.add(
            rule,
            status,
            name,
            text,
            kind=DiscrepancyType.VENDOR_MISMATCH,
            severity=Severity.HIGH,
            expected=left,
            actual=right,
            sources=[expected.ref(name), actual.ref(name)],
            action="Confirm the supplier before taking any further step.",
        )

    for name, title in (("vendor_gstin", "GSTIN"), ("vendor_id", "vendor ID")):
        left = getattr(expected.data, name, None)
        right = getattr(actual.data, name, None)
        if normalize.identifier(left) is None or normalize.identifier(right) is None:
            continue
        if normalize.identifier(left) != normalize.identifier(right):
            add(CheckStatus.MISMATCH, name, f"The {title} differs between {pair}.", left, right)
        elif _names_clearly_differ(expected, actual):
            add(
                CheckStatus.NEEDS_REVIEW,
                "vendor_name",
                f"The {title} matches between {pair}, but the vendor names differ.",
                expected.data.vendor_name,
                actual.data.vendor_name,
            )
        else:
            add(CheckStatus.MATCHED, name, f"The {title} matches between {pair}.", left, right)
        return

    left_raw, right_raw = expected.data.vendor_name, actual.data.vendor_name
    left, right = normalize.vendor_name(left_raw), normalize.vendor_name(right_raw)
    if left is None or right is None:
        add(
            CheckStatus.MISSING,
            "vendor_name",
            f"The vendor cannot be compared between {pair} because it is missing.",
            left_raw,
            right_raw,
        )
    elif left == right:
        add(
            CheckStatus.MATCHED,
            "vendor_name",
            f"The vendor name matches between {pair}.",
            left_raw,
            right_raw,
        )
    elif not _names_clearly_differ(expected, actual):
        add(
            CheckStatus.NEEDS_REVIEW,
            "vendor_name",
            f"The vendor names on the {pair} are similar but not identical.",
            left_raw,
            right_raw,
        )
    else:
        add(
            CheckStatus.MISMATCH,
            "vendor_name",
            f"The vendor name differs between {pair}.",
            left_raw,
            right_raw,
        )


def check_vendors(ctx: Context) -> None:
    anchor = ctx.order or ctx.invoice
    if anchor is None:
        return
    if ctx.order and ctx.invoice:
        _compare_vendor(ctx, ctx.order, ctx.invoice)
    for receipt in ctx.receipts:
        if receipt.data.vendor_name is None and receipt.data.vendor_gstin is None:
            ctx.add(
                f"vendor.goods_receipt_vs_{anchor.type}",
                CheckStatus.MISSING,
                "vendor_name",
                "The goods receipt does not name a vendor. This field is optional.",
                kind=DiscrepancyType.VENDOR_MISMATCH,
                sources=[receipt.ref("vendor_name")],
                informational=True,
            )
        else:
            _compare_vendor(ctx, anchor, receipt)


def check_buyer_gstin(ctx: Context) -> None:
    if not (ctx.order and ctx.invoice):
        return
    left = ctx.order.data.buyer_gstin
    right = ctx.invoice.data.buyer_gstin
    if left is None or right is None:
        return
    matches = normalize.identifier(left) == normalize.identifier(right)
    ctx.add(
        "buyer.gstin",
        CheckStatus.MATCHED if matches else CheckStatus.MISMATCH,
        "buyer_gstin",
        "The buyer GSTIN matches." if matches else "The buyer GSTIN differs from the PO.",
        kind=_INVALID,
        severity=Severity.MEDIUM,
        expected=left,
        actual=right,
        sources=[ctx.order.ref("buyer_gstin"), ctx.invoice.ref("buyer_gstin")],
        action="Confirm that the invoice is addressed to the correct legal entity.",
    )


def check_po_numbers(ctx: Context) -> None:
    anchor = ctx.order or ctx.invoice
    if anchor is None:
        return
    others = ([ctx.invoice] if ctx.order and ctx.invoice else []) + ctx.receipts
    if ctx.order and ctx.order.data.po_number is None:
        others = others or [ctx.order]

    for other in others:
        left = anchor.data.po_number
        right = other.data.po_number
        if normalize.identifier(left) is None or normalize.identifier(right) is None:
            status = CheckStatus.MISSING
            text = f"The PO number cannot be compared for the {other.label}; it is missing."
        elif normalize.identifier(left) == normalize.identifier(right):
            status = CheckStatus.MATCHED
            text = f"The PO number on the {other.label} matches."
        else:
            status = CheckStatus.MISMATCH
            text = f"The {other.label} refers to a different PO number."
        ctx.add(
            f"po_number.{other.type}",
            status,
            "po_number",
            text,
            kind=DiscrepancyType.PO_NUMBER_MISMATCH,
            severity=Severity.MEDIUM,
            expected=left,
            actual=right,
            sources=[anchor.ref("po_number"), other.ref("po_number")],
            action="Confirm that these documents belong to the same purchase.",
        )


def check_currency(ctx: Context) -> None:
    """A document that states no currency is assumed to use the default, and says so."""
    if not (ctx.order and ctx.invoice):
        return
    default = ctx.data.default_currency.upper()
    stated_order, stated_invoice = ctx.order.data.currency, ctx.invoice.data.currency
    left = (stated_order or default).upper()
    right = (stated_invoice or default).upper()
    assumed = stated_order is None or stated_invoice is None
    informational = False
    if left != right:
        # A conflict with an assumption is not a confirmed mismatch.
        status = CheckStatus.NEEDS_REVIEW if assumed else CheckStatus.MISMATCH
        text = "The invoice and purchase order currencies differ."
    elif assumed:
        status = CheckStatus.MISSING
        informational = True
        text = f"A currency is not stated on every document; {default} is assumed."
    else:
        status = CheckStatus.MATCHED
        text = "The currency matches."

    def shown(stated: str | None) -> str:
        return stated.upper() if stated else f"{default} (assumed)"

    ctx.add(
        "currency.invoice_vs_purchase_order",
        status,
        "currency",
        text,
        kind=DiscrepancyType.CURRENCY_MISMATCH,
        severity=Severity.HIGH,
        expected=shown(stated_order),
        actual=shown(stated_invoice),
        sources=[ctx.order.ref("currency"), ctx.invoice.ref("currency")],
        action="Confirm the currency on both documents.",
        informational=informational,
    )


def check_receipt_numbers_unique(ctx: Context) -> None:
    """The same GRN uploaded twice would count the received quantity twice."""
    seen: dict[str, Doc] = {}
    for receipt in ctx.receipts:
        number = normalize.identifier(receipt.data.grn_number)
        if number is None:
            continue
        if number in seen:
            ctx.add(
                "grn.duplicate_number",
                CheckStatus.NEEDS_REVIEW,
                "grn_number",
                "Two goods receipts have the same GRN number; quantities may be counted twice.",
                kind=_INVALID,
                actual=receipt.data.grn_number,
                sources=[seen[number].ref("grn_number"), receipt.ref("grn_number")],
                action="Remove the repeated goods receipt if it is a copy.",
            )
        else:
            seen[number] = receipt
