"""Deterministic comparison of an invoice, a purchase order and goods receipt notes.

    outcome = reconcile(ReconciliationInput(...))

The engine performs no I/O and uses no language model.
"""

from app.domain.reconciliation.engine import ENGINE_VERSION, reconcile

__all__ = ["ENGINE_VERSION", "reconcile"]
