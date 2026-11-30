from fastapi import APIRouter

from app.api.deps import SessionDep
from app.schemas.dashboard import DashboardSummary
from app.services import dashboard as service

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/summary", response_model=DashboardSummary)
def summary(session: SessionDep) -> DashboardSummary:
    return service.get_summary(session)
