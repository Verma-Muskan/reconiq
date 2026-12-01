"""Detects an invoice that has already been submitted in another batch."""

from app.domain.enums import CheckStatus, DiscrepancyType, DocumentType, Severity
from app.domain.reconciliation import normalize
from app.domain.reconciliation.amounts import money
from app.domain.reconciliation.context import Context
from app.schemas.reconciliation import PreviousInvoice, SourceRef

_DUPLICATE = DiscrepancyType.DUPLICATE_INVOICE


def _same_vendor(gstin: str | None, name: str | None, other: PreviousInvoice) -> bool | None:
    """True or False when it can be decided, otherwise None."""
    left, right = normalize.identifier(gstin), normalize.identifier(other.vendor_gstin)
    if left and right:
        return left == right
    first = normalize.vendor_name(name)
    second = normalize.vendor_name(other.vendor_name)
    if first and second:
        return normalize.vendor_core_name(first) == normalize.vendor_core_name(second)
    return None


def check_duplicates(ctx: Context) -> None:
    doc = ctx.invoice
    if doc is None:
        return
    data = doc.data
    number = normalize.identifier(data.invoice_number)
    sha = doc.source.file_sha256
    found = False

    for other in ctx.data.previous_invoices:
        if other.document_id == doc.source.document_id:
            continue
        same_vendor = _same_vendor(data.vendor_gstin, data.vendor_name, other)
        same_number = number is not None and number == normalize.identifier(other.invoice_number)
        if sha and sha == other.file_sha256:
            status, name = CheckStatus.MISMATCH, "file"
            text = "The identical invoice file was already submitted"
        elif same_number and same_vendor:
            status, name = CheckStatus.MISMATCH, "invoice_number"
            text = "This vendor and invoice number were already submitted"
        elif same_number and same_vendor is None:
            status, name = CheckStatus.NEEDS_REVIEW, "invoice_number"
            text = "The invoice number was already used and the vendor cannot be compared"
        elif (
            same_vendor
            and data.invoice_date is not None
            and data.invoice_date == other.invoice_date
            and data.total_amount is not None
            and data.total_amount == other.total_amount
        ):
            status, name = CheckStatus.NEEDS_REVIEW, "total_amount"
            text = "An invoice with the same vendor, date and amount was already submitted"
        else:
            continue
        found = True
        ctx.add(
            "duplicate.invoice",
            status,
            name,
            f"{text} in batch {other.batch_reference}.",
            kind=_DUPLICATE,
            severity=Severity.HIGH,
            expected="No earlier submission",
            actual=(
                f"{other.batch_reference}: invoice {other.invoice_number or 'unknown'}, "
                f"amount {money(other.total_amount) or 'unknown'}"
            ),
            sources=[
                doc.ref("invoice_number"),
                SourceRef(
                    document_id=other.document_id,
                    document_type=DocumentType.INVOICE,
                    field="invoice_number",
                ),
            ],
            action="Do not process this invoice until the earlier submission has been checked.",
        )

    if found:
        return
    has_vendor = data.vendor_gstin is not None or data.vendor_name is not None
    complete = number is not None and has_vendor
    ctx.add(
        "duplicate.invoice",
        CheckStatus.MATCHED if complete else CheckStatus.MISSING,
        "invoice_number",
        (
            "No earlier submission of this invoice was found."
            if complete
            else "The duplicate check is incomplete: invoice number or vendor is missing."
        ),
        kind=_DUPLICATE,
        sources=[doc.ref("invoice_number")],
        action="Enter the invoice number and vendor, then reconcile again.",
    )
