from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from app.api.deps import SessionDep, SettingsDep, StorageDep
from app.domain.enums import ResultStatus
from app.schemas.batch import BatchCreate, BatchList, BatchRead
from app.services import batches as service

router = APIRouter(prefix="/batches", tags=["batches"])


@router.post("", response_model=BatchRead, status_code=status.HTTP_201_CREATED)
def create_batch(payload: BatchCreate, session: SessionDep) -> BatchRead:
    return service.create_batch(session, payload)


@router.get("", response_model=BatchList)
def list_batches(
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    result_status: ResultStatus | None = None,
) -> BatchList:
    return service.list_batches(session, limit=limit, offset=offset, result_status=result_status)


@router.get("/{batch_id}", response_model=BatchRead)
def get_batch(batch_id: UUID, session: SessionDep) -> BatchRead:
    return service.get_batch(session, batch_id)


@router.delete("/{batch_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_batch(
    batch_id: UUID, session: SessionDep, storage: StorageDep, settings: SettingsDep
) -> None:
    service.delete_batch(session, storage, settings, batch_id)
