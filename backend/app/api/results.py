from uuid import UUID

from fastapi import APIRouter, Response

from app.api.deps import SessionDep, SettingsDep
from app.schemas.result_api import HistoryRead, LineMatchUpdate, ReconcileRequest, ResultRead
from app.services import reconciliation as service
from app.services import reports

router = APIRouter(prefix="/batches/{batch_id}", tags=["results"])


@router.post("/reconcile", response_model=ResultRead)
def reconcile(
    batch_id: UUID,
    session: SessionDep,
    settings: SettingsDep,
    payload: ReconcileRequest | None = None,
) -> ResultRead:
    """Recalculates the result, optionally with new tolerances."""
    return service.run(session, batch_id, settings, payload.tolerances if payload else None)


@router.put("/line-matches", response_model=ResultRead)
def set_line_matches(
    batch_id: UUID, payload: LineMatchUpdate, session: SessionDep, settings: SettingsDep
) -> ResultRead:
    return service.set_line_matches(session, batch_id, payload, settings)


@router.get("/result", response_model=ResultRead)
def get_result(batch_id: UUID, session: SessionDep) -> ResultRead:
    return service.get_result(session, batch_id)


@router.get("/history", response_model=HistoryRead)
def get_history(batch_id: UUID, session: SessionDep) -> HistoryRead:
    return service.history(session, batch_id)


@router.get(
    "/report",
    response_class=Response,
    responses={200: {"content": {reports.MEDIA_TYPE: {}}}},
)
def download_report(batch_id: UUID, session: SessionDep) -> Response:
    """The current result as an Excel workbook with four sheets."""
    content, filename = reports.build(session, batch_id)
    return Response(
        content,
        media_type=reports.MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
