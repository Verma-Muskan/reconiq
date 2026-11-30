"""Importing this package registers every table on `Base.metadata`."""

from app.models.agent import AgentProposal, AgentRun, AgentStep
from app.models.audit import AuditLog
from app.models.base import Base
from app.models.batch import ReconciliationBatch
from app.models.document import Document, ExtractedLineItem, ExtractedRecord
from app.models.result import Discrepancy, ReconciliationResult

__all__ = [
    "AgentProposal",
    "AgentRun",
    "AgentStep",
    "AuditLog",
    "Base",
    "Discrepancy",
    "Document",
    "ExtractedLineItem",
    "ExtractedRecord",
    "ReconciliationBatch",
    "ReconciliationResult",
]
