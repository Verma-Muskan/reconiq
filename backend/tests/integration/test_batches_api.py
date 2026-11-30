from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import BatchStatus, ResultStatus
from app.models import AuditLog, Document, ReconciliationBatch

pytestmark = pytest.mark.integration


def create(client: TestClient, name: str = "April purchases") -> dict:
    response = client.post("/api/v1/batches", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def add_document(session: Session, batch_id: UUID, sha: str) -> None:
    session.add(
        Document(
            batch_id=batch_id,
            original_filename="invoice.pdf",
            storage_path=f"{batch_id}/{sha}.pdf",
            mime_type="application/pdf",
            size_bytes=100,
            sha256=sha * 64,
        )
    )


def test_health_reports_the_database(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["database"] == "ok"


def test_create_and_read_batch(client: TestClient) -> None:
    created = create(client)
    assert created["reference"].startswith("RQ-")
    assert created["processing_status"] == "draft"
    assert created["result_status"] is None
    assert created["tolerances"]["total_abs"] == "1.00"
    assert client.get(f"/api/v1/batches/{created['id']}").json() == created


def test_custom_tolerances_are_stored_exactly(client: TestClient) -> None:
    response = client.post(
        "/api/v1/batches", json={"name": "Custom", "tolerances": {"quantity_pct": "2.5"}}
    )
    assert response.status_code == 201
    assert response.json()["tolerances"]["quantity_pct"] == "2.5"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"name": "  "},
        {"name": "x", "unknown": 1},
        {"name": "x", "tolerances": {"total_abs": -1}},
    ],
)
def test_invalid_batch_is_rejected(client: TestClient, payload: dict) -> None:
    assert client.post("/api/v1/batches", json=payload).status_code == 422


def test_unknown_batch_returns_404(client: TestClient) -> None:
    response = client.get(f"/api/v1/batches/{uuid4()}")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_list_is_paginated_and_filterable(client: TestClient, session: Session) -> None:
    ids = [create(client, f"Batch {number}")["id"] for number in range(3)]
    session.get_one(ReconciliationBatch, UUID(ids[0])).result_status = ResultStatus.MISMATCH
    session.commit()

    page = client.get("/api/v1/batches", params={"limit": 2}).json()
    assert (page["total"], len(page["items"])) == (3, 2)

    filtered = client.get("/api/v1/batches", params={"result_status": "mismatch"}).json()
    assert [item["id"] for item in filtered["items"]] == [ids[0]]
    assert client.get("/api/v1/batches", params={"limit": 0}).status_code == 422


def test_delete_removes_batch_and_documents_but_keeps_audit(
    client: TestClient, session: Session
) -> None:
    batch_id = UUID(create(client)["id"])
    add_document(session, batch_id, "a")
    session.commit()
    assert client.get(f"/api/v1/batches/{batch_id}").json()["document_count"] == 1

    assert client.delete(f"/api/v1/batches/{batch_id}").status_code == 204

    assert client.get(f"/api/v1/batches/{batch_id}").status_code == 404
    session.expire_all()
    assert session.scalars(select(Document)).all() == []
    actions = session.scalars(select(AuditLog.action).where(AuditLog.batch_id == batch_id)).all()
    assert sorted(actions) == ["created", "deleted"]


def test_batch_being_processed_cannot_be_deleted(client: TestClient, session: Session) -> None:
    batch_id = UUID(create(client)["id"])
    session.get_one(ReconciliationBatch, batch_id).processing_status = BatchStatus.PROCESSING
    session.commit()
    assert client.delete(f"/api/v1/batches/{batch_id}").status_code == 409


def test_dashboard_is_empty_without_data(client: TestClient) -> None:
    summary = client.get("/api/v1/dashboard/summary").json()
    assert summary["total_batches"] == 0
    assert summary["matched_documents"] == 0
    assert summary["recent_activity"] == []


def test_dashboard_counts_come_from_the_database(client: TestClient, session: Session) -> None:
    statuses = [
        ResultStatus.MATCHED,
        ResultStatus.NEEDS_REVIEW,
        ResultStatus.MISMATCH,
        ResultStatus.MISMATCH,
        ResultStatus.MISSING_DOCUMENT,
        None,
    ]
    ids = [UUID(create(client, f"Batch {index}")["id"]) for index in range(len(statuses))]
    for batch_id, status in zip(ids, statuses, strict=True):
        session.get_one(ReconciliationBatch, batch_id).result_status = status
    add_document(session, ids[0], "a")
    add_document(session, ids[0], "b")
    add_document(session, ids[2], "c")
    session.commit()

    summary = client.get("/api/v1/dashboard/summary").json()

    assert summary["total_batches"] == 6
    assert summary["matched_documents"] == 2
    assert summary["pending_reviews"] == 1
    assert summary["mismatches"] == 2
    assert summary["missing_document_batches"] == 1
    assert len(summary["recent_activity"]) == 6
    assert summary["recent_activity"][0]["batch_reference"].startswith("RQ-")
