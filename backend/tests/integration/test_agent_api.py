"""The investigation agent, driven by a scripted model against the real API and database."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.services.pipeline import DocumentPipeline
from tests.integration.test_reconciliation_api import (
    batch_status,
    correct,
    reconciled_batch,
    record,
    result,
)

pytestmark = pytest.mark.integration

ACTION_FIELDS = [
    "document",
    "query",
    "page",
    "expression",
    "field",
    "value",
    "subject",
    "message",
    "finding",
    "suggested_action",
]


def step(tool: str, **fields: Any) -> dict[str, Any]:
    return {"thought": "t", "tool": tool, **dict.fromkeys(ACTION_FIELDS), **fields}


class ScriptedModel:
    provider, model = "fake", "fake-1"

    def __init__(self) -> None:
        self.answers: list[dict[str, Any]] = []
        self.prompts: list[str] = []

    def complete_json(self, *, system: str, user: str, schema_name: str, schema: dict) -> dict:
        self.prompts.append(user)
        return self.answers.pop(0)


@pytest.fixture
def model() -> ScriptedModel:
    return ScriptedModel()


@pytest.fixture
def pipeline(settings: Settings, model: ScriptedModel) -> DocumentPipeline:
    return DocumentPipeline(settings, ocr=None, llm=model)  # type: ignore[arg-type]


def misread_total(client: TestClient) -> tuple[str, str, str, str]:
    """A batch whose invoice total was misread: (batch, invoice id, true total, discrepancy)."""
    batch_id, ids = reconciled_batch(client)
    invoice = ids["invoice"]
    true_total = record(client, invoice)["header"]["total_amount"]
    assert correct(client, invoice, header={"total_amount": "1.00"}).status_code == 200
    outcome = result(client, batch_id)
    found = next(d for d in outcome["discrepancies"] if d["field"] == "total_amount")
    return batch_id, invoice, true_total, found["id"]


def investigate(client: TestClient, discrepancy_id: str) -> dict:
    response = client.post(f"/api/v1/discrepancies/{discrepancy_id}/investigate")
    assert response.status_code == 202, response.text
    return client.get(f"/api/v1/agent-runs/{response.json()['id']}").json()


def test_agent_finds_the_misread_total_and_a_person_accepts_the_proposal(
    client: TestClient, model: ScriptedModel
) -> None:
    batch_id, invoice, true_total, discrepancy = misread_total(client)
    assert batch_status(client, batch_id) == "mismatch"
    model.answers = [
        step("get_record", document=invoice),
        step("search_document_text", document="invoice", query="total"),
        step("propose_correction", document=invoice, field="total_amount", value="99999.99"),
        step(
            "propose_correction",
            document=invoice,
            field="total_amount",
            value=true_total,
            message="The total was misread.",
        ),
        step("draft_vendor_message", subject="Invoice query", message="Please confirm."),
        step("finish", finding="The total was misread.", suggested_action="Accept the fix."),
    ]

    run = investigate(client, discrepancy)

    assert run["status"] == "completed", run["error_message"]
    assert run["finding"] == "The total was misread."
    assert [s["tool_name"] for s in run["steps"]] == [
        "get_record",
        "search_document_text",
        "propose_correction",
        "propose_correction",
        "draft_vendor_message",
        "finish",
    ]
    # A value that is not in the document is refused, and the refusal is recorded.
    assert "does not appear in the document text" in run["steps"][2]["error_message"]
    correction, message = sorted(run["proposals"], key=lambda p: p["proposal_type"])
    assert correction["verified_in_source"] and correction["evidence"][0]["page"] == 1
    assert correction["status"] == "pending"
    # Nothing changed until a person decides.
    assert batch_status(client, batch_id) == "mismatch"

    accepted = client.post(f"/api/v1/agent-proposals/{correction['id']}/accept")
    assert accepted.status_code == 200, accepted.text
    assert batch_status(client, batch_id) == "matched"
    assert record(client, invoice)["evidence"]
    history = client.get(f"/api/v1/batches/{batch_id}/history").json()["audit"]
    assert {"agent_proposal_accepted", "corrected"} <= {e["action"] for e in history}

    # A decision is final, and a message can be rejected.
    assert client.post(f"/api/v1/agent-proposals/{correction['id']}/reject").status_code == 409
    rejected = client.post(f"/api/v1/agent-proposals/{message['id']}/reject")
    assert rejected.status_code == 200
    statuses = {p["proposal_type"]: p["status"] for p in rejected.json()["proposals"]}
    assert statuses == {"field_correction": "accepted", "vendor_message": "rejected"}


def test_a_proposal_goes_stale_when_the_document_changes(
    client: TestClient, model: ScriptedModel
) -> None:
    _, invoice, true_total, discrepancy = misread_total(client)
    model.answers = [
        step("propose_correction", document=invoice, field="total_amount", value=true_total),
        step("finish", finding="Misread."),
    ]
    run = investigate(client, discrepancy)
    proposal = run["proposals"][0]
    assert correct(client, invoice, header={"total_amount": "2.00"}).status_code == 200
    response = client.post(f"/api/v1/agent-proposals/{proposal['id']}/accept")
    assert response.status_code == 409
    assert "changed" in response.json()["error"]["message"]


def test_a_run_that_never_concludes_fails_and_changes_nothing(
    client: TestClient, model: ScriptedModel, settings: Settings
) -> None:
    batch_id, invoice, _, discrepancy = misread_total(client)
    model.answers = [step("get_record", document=invoice)] * settings.agent_max_steps
    run = investigate(client, discrepancy)
    assert run["status"] == "failed"
    assert "No conclusion" in run["error_message"]
    assert len(run["steps"]) == settings.agent_max_steps
    assert batch_status(client, batch_id) == "mismatch"
    assert client.get(f"/api/v1/batches/{batch_id}/agent-runs").json()["runs"][0]["id"] == run["id"]


def test_an_unknown_document_is_reported_to_the_model(
    client: TestClient, model: ScriptedModel
) -> None:
    *_, discrepancy = misread_total(client)
    model.answers = [step("get_record", document="not-an-id"), step("finish", finding="Unclear.")]
    run = investigate(client, discrepancy)
    assert run["status"] == "completed"
    assert "No such document" in run["steps"][0]["error_message"]


def test_one_investigation_runs_at_a_time_per_discrepancy(
    client: TestClient, session_factory, model: ScriptedModel
) -> None:
    from app.domain.enums import AgentRunStatus
    from app.models import AgentRun

    batch_id, *_, discrepancy = misread_total(client)
    with session_factory() as session:
        session.add(
            AgentRun(
                batch_id=batch_id,
                discrepancy_id=discrepancy,
                status=AgentRunStatus.RUNNING,
                provider="fake",
                model="fake-1",
            )
        )
        session.commit()
    assert client.post(f"/api/v1/discrepancies/{discrepancy}/investigate").status_code == 409


def test_an_older_result_cannot_be_investigated(client: TestClient) -> None:
    batch_id, invoice, _, discrepancy = misread_total(client)
    assert correct(client, invoice, header={"total_amount": "5.00"}).status_code == 200
    assert client.post(f"/api/v1/discrepancies/{discrepancy}/investigate").status_code == 409


def test_unknown_ids_are_not_found(client: TestClient) -> None:
    missing = "00000000-0000-0000-0000-000000000000"
    assert client.post(f"/api/v1/discrepancies/{missing}/investigate").status_code in (404, 409)
    assert client.get(f"/api/v1/agent-runs/{missing}").status_code == 404
    assert client.post(f"/api/v1/agent-proposals/{missing}/accept").status_code == 404


def test_status_reports_the_model(client: TestClient) -> None:
    body = client.get("/api/v1/agent/status").json()
    assert body["enabled"] and body["model"] == "fake-1"


def test_without_a_model_the_agent_is_off_and_the_rest_works(
    session_factory, storage, settings: Settings
) -> None:
    from app.api.deps import get_pipeline, get_storage
    from app.core.config import get_settings
    from app.core.database import session_factory_dependency
    from app.main import create_app

    app = create_app()
    app.dependency_overrides.update(
        {
            session_factory_dependency: lambda: session_factory,
            get_settings: lambda: settings,
            get_storage: lambda: storage,
            get_pipeline: lambda: DocumentPipeline(settings, ocr=None, llm=None),
        }
    )
    with TestClient(app) as client:
        status = client.get("/api/v1/agent/status").json()
        assert status["enabled"] is False and "LLM_PROVIDER" in status["reason"]
        _, _, _, discrepancy = misread_total(client)
        response = client.post(f"/api/v1/discrepancies/{discrepancy}/investigate")
        assert response.status_code == 409
        assert "switched off" in response.json()["error"]["message"]
