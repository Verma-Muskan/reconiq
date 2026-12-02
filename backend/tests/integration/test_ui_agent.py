"""The investigation panel of the results page, against the real API and database."""

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.services.pipeline import DocumentPipeline
from tests.integration.test_agent_api import ScriptedModel, step
from tests.integration.test_ui import button, html, invoice_of, page, reconciled

pytestmark = pytest.mark.integration


@pytest.fixture
def model() -> ScriptedModel:
    return ScriptedModel()


@pytest.fixture
def pipeline(settings: Settings, model: ScriptedModel) -> DocumentPipeline:
    return DocumentPipeline(settings, ocr=None, llm=model)  # type: ignore[arg-type]


def misread(client: TestClient) -> tuple[str, str, str]:
    batch_id = reconciled(client)
    invoice = invoice_of(client, batch_id)
    record = client.get(f"/api/v1/documents/{invoice}/record").json()
    client.put(
        f"/api/v1/documents/{invoice}/record",
        json={"version": record["version"], "header": {"total_amount": "1.00"}},
    )
    return batch_id, invoice, record["header"]["total_amount"]


def test_investigate_then_apply_the_proposed_correction(
    client: TestClient, model: ScriptedModel
) -> None:
    batch_id, invoice, true_total = misread(client)
    model.answers = [
        step("propose_correction", document=invoice, field="total_amount", value=true_total),
        step("draft_vendor_message", subject="Query <b>", message="Please <i>confirm</i>."),
        step("finish", finding="The total was misread.", suggested_action="Apply the fix."),
    ]
    test = page(client, "results", batch_id)
    button(test, "Investigate").click().run()
    assert not test.exception

    test.run()  # A fresh visit shows the stored run.
    shown = "\n".join(item.value.replace("\\", "") for item in test.markdown)
    text = html(test) + shown
    assert "The total was misread." in text
    assert "Proposed correction" in text
    assert "<i>confirm</i>" not in text  # model text is never rendered as HTML
    assert client.get(f"/api/v1/batches/{batch_id}").json()["result_status"] == "mismatch"

    button(test, "Apply correction").click().run()
    assert not test.exception
    assert client.get(f"/api/v1/batches/{batch_id}").json()["result_status"] == "matched"


def test_a_failed_investigation_is_explained(client: TestClient, model: ScriptedModel) -> None:
    batch_id, invoice, _ = misread(client)
    model.answers = [step("get_record", document=invoice)] * 6
    test = page(client, "results", batch_id)
    button(test, "Investigate").click().run()
    test.run()
    assert any("No conclusion" in error.value for error in test.error)
    assert any(item.label == "Try again" for item in test.button)
