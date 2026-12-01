from enum import StrEnum

from app.schemas.common import StrictModel


class IssueSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    # A required value is missing or invalid.
    ERROR = "error"


class ValidationIssue(StrictModel):
    field: str
    code: str
    message: str
    severity: IssueSeverity
