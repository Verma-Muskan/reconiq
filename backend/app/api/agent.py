from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, status

from app.api.deps import PipelineDep, SessionDep, SessionFactoryDep, SettingsDep, StorageDep
from app.schemas.agent_api import AgentRunList, AgentRunRead, AgentStatusRead
from app.services import investigation as service

router = APIRouter(tags=["agent"])


@router.get("/agent/status", response_model=AgentStatusRead)
def agent_status(pipeline: PipelineDep, settings: SettingsDep) -> AgentStatusRead:
    return service.agent_status(settings, pipeline.llm)


@router.post(
    "/discrepancies/{discrepancy_id}/investigate",
    response_model=AgentRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def investigate(
    discrepancy_id: UUID,
    background: BackgroundTasks,
    session: SessionDep,
    session_factory: SessionFactoryDep,
    storage: StorageDep,
    pipeline: PipelineDep,
    settings: SettingsDep,
) -> AgentRunRead:
    """Starts a bounded investigation in the background. Nothing is changed by it."""
    started = service.start(session, pipeline.llm, discrepancy_id)
    background.add_task(service.run, session_factory, storage, pipeline, settings, started.id)
    return started


@router.get("/batches/{batch_id}/agent-runs", response_model=AgentRunList)
def batch_runs(batch_id: UUID, session: SessionDep) -> AgentRunList:
    return service.for_batch(session, batch_id)


@router.get("/agent-runs/{run_id}", response_model=AgentRunRead)
def get_run(run_id: UUID, session: SessionDep) -> AgentRunRead:
    return service.get(session, run_id)


@router.post("/agent-proposals/{proposal_id}/accept", response_model=AgentRunRead)
def accept(proposal_id: UUID, session: SessionDep, settings: SettingsDep) -> AgentRunRead:
    """Applies the proposal. A correction is saved like a manual one and recalculates."""
    return service.decide(session, settings, proposal_id, True)


@router.post("/agent-proposals/{proposal_id}/reject", response_model=AgentRunRead)
def reject(proposal_id: UUID, session: SessionDep, settings: SettingsDep) -> AgentRunRead:
    return service.decide(session, settings, proposal_id, False)
