"""Renders each page of the interface against the real API and database."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from api_client import ApiClient

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[3]
TIMEOUT = 60


def run_view(name: str) -> None:
    """Runs inside Streamlit, so it must import everything it needs."""
    import importlib

    from components.shared import run_page

    run_page(importlib.import_module(f"views.{name}").render)


def page(client: TestClient, name: str, batch_id: str | None = None) -> AppTest:
    test = AppTest.from_function(run_view, args=(name,), default_timeout=TIMEOUT)
    test.session_state["api_client"] = ApiClient(client, prefix="/api/v1/")
    if batch_id:
        test.session_state["batch_id"] = batch_id
    test.run()
    assert not test.exception, [item.value for item in test.exception]
    return test


def html(test: AppTest) -> str:
    return "\n".join(str(element.proto.body) for element in test.get("html"))


def button(test: AppTest, text: str):
    return next(item for item in test.button if item.label.startswith(text))


def make_batch(client: TestClient, name: str = "UI batch") -> str:
    return client.post("/api/v1/batches", json={"name": name}).json()["id"]


def reconciled(client: TestClient, case: str = "classic_01") -> str:
    batch_id = make_batch(client)
    files = [
        ("files", (f"{folder}.pdf", (ROOT / "sample_data" / folder / f"{case}.pdf").read_bytes()))
        for folder in ("invoices", "purchase_orders", "goods_receipts")
    ]
    client.post(f"/api/v1/batches/{batch_id}/documents", files=files)
    client.post(f"/api/v1/batches/{batch_id}/process")
    return batch_id


def invoice_of(client: TestClient, batch_id: str) -> str:
    documents = client.get(f"/api/v1/batches/{batch_id}/documents").json()
    return next(d["id"] for d in documents if d["doc_type"] == "invoice")


def break_total(client: TestClient, batch_id: str) -> None:
    document_id = invoice_of(client, batch_id)
    version = client.get(f"/api/v1/documents/{document_id}/record").json()["version"]
    client.put(
        f"/api/v1/documents/{document_id}/record",
        json={"version": version, "header": {"total_amount": "999999.00"}},
    )


@pytest.mark.parametrize(
    "name", ["dashboard", "documents", "processing", "review", "results", "reports"]
)
def test_every_page_works_with_an_empty_database(client: TestClient, name: str) -> None:
    test = page(client, name)
    assert not test.error


def test_whole_app_starts(client: TestClient) -> None:
    test = AppTest.from_file(str(ROOT / "frontend" / "app.py"), default_timeout=TIMEOUT)
    test.session_state["api_client"] = ApiClient(client, prefix="/api/v1/")
    test.run()
    assert not test.exception, [item.value for item in test.exception]
    assert "Total batches" in html(test)


def test_unreachable_api_is_explained() -> None:
    import httpx2

    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused")

    test = AppTest.from_function(run_view, args=("dashboard",), default_timeout=TIMEOUT)
    test.session_state["api_client"] = ApiClient(
        httpx2.Client(transport=httpx2.MockTransport(refuse), base_url="http://api.invalid/")
    )
    test.run()
    assert not test.exception
    assert "cannot be reached" in test.error[0].value


def test_dashboard_shows_database_values(client: TestClient) -> None:
    reconciled(client)
    break_total(client, reconciled(client, "classic_02"))

    text = html(page(client, "dashboard"))

    assert "<span>Total batches</span><strong>2</strong>" in text
    assert "<span>Matched documents</span><strong>3</strong>" in text
    assert "<span>Mismatches</span><strong>1</strong>" in text


def test_document_text_is_escaped(client: TestClient) -> None:
    make_batch(client, "<script>alert(1)</script>")
    text = html(page(client, "dashboard"))
    assert "<script>alert" not in text
    assert "&lt;script&gt;" in text


def test_create_a_batch_from_the_form(client: TestClient) -> None:
    test = page(client, "documents")
    test.text_input[0].input("From the interface")
    button(test, "Create batch").click().run()

    assert not test.exception
    [batch] = client.get("/api/v1/batches").json()["items"]
    assert batch["name"] == "From the interface"
    assert test.session_state["batch_id"] == batch["id"]


@pytest.mark.parametrize(("name", "tolerance"), [("", "1.00"), ("Named", "a lot")])
def test_invalid_form_creates_nothing(client: TestClient, name: str, tolerance: str) -> None:
    test = page(client, "documents")
    test.text_input[0].input(name)
    test.text_input(key="new-total_abs").input(tolerance)
    button(test, "Create batch").click().run()
    assert test.error
    assert client.get("/api/v1/batches").json()["total"] == 0


def test_processing_page_shows_stages(client: TestClient) -> None:
    batch_id = reconciled(client)
    text = html(page(client, "processing", batch_id))
    for stage in ("Uploading", "Classification", "Extraction", "Validation", "Reconciliation"):
        assert stage in text
    assert "rq-step-pending" not in text


def test_results_page_for_a_match(client: TestClient) -> None:
    test = page(client, "results", reconciled(client))
    assert "Matched" in html(test)
    assert "nothing is approved or paid" in html(test)
    assert any("No discrepancies" in item.value for item in test.success)


def test_results_page_shows_discrepancies(client: TestClient) -> None:
    batch_id = reconciled(client)
    break_total(client, batch_id)
    text = html(page(client, "results", batch_id))
    assert "Mismatch" in text
    assert "9,99,999.00" in text
    assert "Suggested action" in text


def test_choosing_another_batch_twice(client: TestClient) -> None:
    first = reconciled(client)
    second = reconciled(client, "classic_02")
    test = page(client, "results", second)
    for batch_id in (first, second, first):
        test.selectbox(key="batch-picker").set_value(batch_id).run()
        assert test.session_state["batch_id"] == batch_id
        assert test.selectbox(key="batch-picker").value == batch_id


def test_recalculate_with_new_tolerances(client: TestClient) -> None:
    batch_id = reconciled(client)
    test = page(client, "results", batch_id)
    tolerance = next(item for item in test.text_input if item.label == "Total amount (₹)")
    tolerance.input("25")
    button(test, "Save and recalculate").click().run()
    assert not test.exception
    assert client.get(f"/api/v1/batches/{batch_id}").json()["tolerances"]["total_abs"] == "25"


def open_invoice(client: TestClient, batch_id: str) -> tuple[AppTest, str]:
    document_id = invoice_of(client, batch_id)
    test = AppTest.from_function(run_view, args=("review",), default_timeout=TIMEOUT)
    test.session_state["api_client"] = ApiClient(client, prefix="/api/v1/")
    test.session_state["batch_id"] = batch_id
    test.session_state[f"review-view-{batch_id}"] = document_id
    test.run()
    assert not test.exception, [item.value for item in test.exception]
    return test, document_id


def test_pairing_lines_in_the_interface(client: TestClient) -> None:
    batch_id = reconciled(client)
    test = page(client, "results", batch_id)
    pair_with = next(item for item in test.selectbox if item.label == "Pair with")
    pair_with.set_value(0)  # "Nothing (keep it separate)"
    button(test, "Save pairing").click().run()

    assert not test.exception, [item.value for item in test.exception]
    result = client.get(f"/api/v1/batches/{batch_id}/result").json()
    assert [item["po_line_no"] for item in result["line_overrides"]] == [None]
    assert result["status"] == "mismatch"

    button(test, "Remove all manual pairings").click().run()
    assert client.get(f"/api/v1/batches/{batch_id}").json()["result_status"] == "matched"


def test_delete_needs_confirmation(client: TestClient) -> None:
    batch_id = reconciled(client)
    test = page(client, "results", batch_id)
    assert button(test, "Delete batch").disabled
    test.checkbox(key=f"confirm-{batch_id}").check().run()
    button(test, "Delete batch").click().run()
    assert client.get(f"/api/v1/batches/{batch_id}").status_code == 404


def test_remove_a_file_and_change_a_type(client: TestClient) -> None:
    batch_id = reconciled(client)
    documents = client.get(f"/api/v1/batches/{batch_id}/documents").json()
    receipt = next(d for d in documents if d["doc_type"] == "goods_receipt")
    invoice = next(d for d in documents if d["doc_type"] == "invoice")
    test = page(client, "documents", batch_id)

    test.button(key=f"remove-{receipt['id']}").click().run()
    assert not test.exception
    assert client.get(f"/api/v1/documents/{receipt['id']}").status_code == 404

    test.selectbox(key=f"type-{invoice['id']}-invoice").set_value("purchase_order").run()
    assert not test.exception, [item.value for item in test.exception]
    changed = client.get(f"/api/v1/documents/{invoice['id']}").json()
    assert (changed["doc_type"], changed["type_source"]) == ("purchase_order", "user")


def test_failed_document_can_be_retried(client: TestClient) -> None:
    batch_id = make_batch(client)
    scan = (ROOT / "sample_data" / "invoices" / "scanned_01.pdf").read_bytes()
    client.post(f"/api/v1/batches/{batch_id}/documents", files=[("files", ("scan.pdf", scan))])
    client.post(f"/api/v1/batches/{batch_id}/process")

    test = page(client, "processing", batch_id)

    assert "rq-step-failed" in html(test)
    assert "OCR" in test.error[0].value
    assert button(test, "Process again")


def test_review_compares_documents(client: TestClient) -> None:
    test = page(client, "review", reconciled(client))
    header = test.dataframe[0].value
    assert {"Field", "Invoice", "Purchase order", "Goods receipt", "Check"} <= set(header)
    assert len(test.dataframe) == 2


def test_correcting_a_value_in_the_interface(client: TestClient) -> None:
    batch_id = reconciled(client)
    test, document_id = open_invoice(client, batch_id)
    total = next(item for item in test.text_input if item.label == "Total amount")
    total.input("9,99,999.00")
    button(test, "Save corrections").click().run()

    assert not test.exception, [item.value for item in test.exception]
    record = client.get(f"/api/v1/documents/{document_id}/record").json()
    assert record["header"]["total_amount"] == "999999.00"
    assert client.get(f"/api/v1/batches/{batch_id}").json()["result_status"] == "mismatch"
    assert any("Mismatch" in item.value for item in test.success)


def test_invalid_correction_is_not_saved(client: TestClient) -> None:
    batch_id = reconciled(client)
    test, document_id = open_invoice(client, batch_id)
    date = next(item for item in test.text_input if item.label == "Invoice date")
    date.input("31/02/2026")
    button(test, "Save corrections").click().run()

    assert "DD/MM/YYYY" in test.error[0].value.replace("\\", "")
    assert client.get(f"/api/v1/documents/{document_id}/record").json()["version"] == 1


def test_saving_an_untouched_form_changes_nothing(client: TestClient) -> None:
    batch_id = reconciled(client)
    test, document_id = open_invoice(client, batch_id)
    button(test, "Save corrections").click().run()
    assert any("Nothing was changed" in item.value for item in test.info)
    assert client.get(f"/api/v1/documents/{document_id}/record").json()["version"] == 1


def test_without_a_model_investigation_is_off_and_results_still_show(client: TestClient) -> None:
    batch_id = reconciled(client)
    break_total(client, batch_id)
    test = page(client, "results", batch_id)
    assert "Investigation is off" in html(test)
    assert not [item for item in test.button if item.label.startswith("Investigate")]
    assert "Mismatch" in html(test)


def test_report_is_prepared_then_downloaded(client: TestClient) -> None:
    batch_id = reconciled(client)
    test = page(client, "reports", batch_id)
    assert "four sheets" in "".join(item.value for item in test.markdown)
    button(test, "Prepare Excel report").click().run()
    assert not test.exception
    history = client.get(f"/api/v1/batches/{batch_id}/history").json()["audit"]
    assert "report_exported" in {entry["action"] for entry in history}
