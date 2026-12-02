from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.domain.enums import AgentRunStatus, ProposalStatus, ProposalType


class AgentStatusRead(BaseModel):
    enabled: bool
    provider: str | None = None
    model: str | None = None
    max_steps: int
    reason: str | None = None


class StepRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    step_no: int
    tool_name: str
    arguments: dict[str, Any]
    output: dict[str, Any] | None
    error_message: str | None
    duration_ms: int | None


class ProposalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    proposal_type: ProposalType
    payload: dict[str, Any]
    evidence: list[Any]
    verified_in_source: bool
    status: ProposalStatus
    decided_at: datetime | None


class AgentRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    batch_id: UUID
    discrepancy_id: UUID
    status: AgentRunStatus
    provider: str
    model: str
    finding: str | None
    suggested_action: str | None
    error_message: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    steps: list[StepRead]
    proposals: list[ProposalRead]


class AgentRunList(BaseModel):
    runs: list[AgentRunRead]
