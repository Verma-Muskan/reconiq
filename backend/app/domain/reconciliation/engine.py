"""Runs every rule and derives the overall status."""

from app.domain.reconciliation import amount_rules, header_rules
from app.domain.reconciliation.context import Context
from app.domain.reconciliation.duplicates import check_duplicates
from app.domain.reconciliation.line_rules import check_lines
from app.schemas.reconciliation import ReconciliationInput, ReconciliationOutcome

# Increase when a rule changes, so stored results show which logic produced them.
ENGINE_VERSION = "1.1.0"

_RULES = (
    header_rules.check_documents_present,
    header_rules.check_required_fields,
    header_rules.check_negative_values,
    header_rules.check_gstin_format,
    header_rules.check_vendors,
    header_rules.check_buyer_gstin,
    header_rules.check_po_numbers,
    header_rules.check_currency,
    header_rules.check_receipt_numbers_unique,
    amount_rules.check_document_arithmetic,
    amount_rules.check_invoice_against_order,
    check_duplicates,
)

_SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


def reconcile(data: ReconciliationInput) -> ReconciliationOutcome:
    context = Context(data)
    for rule in _RULES:
        rule(context)
    line_comparison = check_lines(context)
    return ReconciliationOutcome(
        status=context.overall_status(),
        checks=context.checks,
        # Most serious first; otherwise the order in which rules ran.
        discrepancies=sorted(
            context.discrepancies, key=lambda item: _SEVERITY_ORDER[item.severity]
        ),
        line_comparison=line_comparison,
        engine_version=ENGINE_VERSION,
    )
