"""From uploaded documents to a reconciliation result, corrections and duplicates."""

from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Discrepancy, ExtractedRecord, ReconciliationResult
from app.services import reconciliation

pytestmark = pytest.mark.integration

SAMPLES = Path(__file__).resolve().parents[3] / "sample_data"
FOLDERS = {
    "invoice": "invoices",
    "purchase_order": "purchase_orders",
    "goods_receipt": "goods_receipts",
}
ALL = tuple(FOLDERS)


def sample(doc_type: str, case: str = "classic_01") -> bytes:
    return (SAMPLES / FOLDERS[doc_type] / f"{case}.pdf").read_bytes()


def make_batch(client: TestClient, name: str = "Reconcile") -> str:
    return client.post("/api/v1/batches", json={"name": name}).json()["id"]


def upload(client: TestClient, batch_id: str, files: dict[str, bytes]) -> dict[str, str]:
    """Uploads {name: content} and returns {name: document id}."""
    response = client.post(
        f"/api/v1/batches/{batch_id}/documents",
        files=[("files", (f"{name}.pdf", content)) for name, content in files.items()],
    )
    assert response.status_code == 201, response.text
    return {item["original_filename"][:-4]: item["id"] for item in response.json()["created"]}


def process(client: TestClient, batch_id: str) -> dict:
    response = client.post(f"/api/v1/batches/{batch_id}/process")
    assert response.status_code == 202, response.text
    return client.get(f"/api/v1/batches/{batch_id}/status").json()


def reconciled_batch(
    client: TestClient, types: tuple[str, ...] = ALL, case: str = "classic_01", suffix: bytes = b""
) -> tuple[str, dict[str, str]]:
    """`suffix` makes a file with the same content but different bytes."""
    batch_id = make_batch(client)
    ids = upload(client, batch_id, {name: sample(name, case) + suffix for name in types})
    state = process(client, batch_id)
    assert state["processing_status"] == "processed", state
    return batch_id, ids


def result(client: TestClient, batch_id: str) -> dict:
    response = client.get(f"/api/v1/batches/{batch_id}/result")
    assert response.status_code == 200, response.text
    return response.json()


def batch_status(client: TestClient, batch_id: str) -> str | None:
    return client.get(f"/api/v1/batches/{batch_id}").json()["result_status"]


def record(client: TestClient, document_id: str) -> dict:
    return client.get(f"/api/v1/documents/{document_id}/record").json()


def correct(client: TestClient, document_id: str, **changes):
    body = {"version": record(client, document_id)["version"], **changes}
    return client.put(f"/api/v1/documents/{document_id}/record", json=body)


def types_in(outcome: dict) -> set[str]:
    return {item["type"] for item in outcome["discrepancies"]}


# --- The whole flow ----------------------------------------------------------------------


@pytest.mark.parametrize("case", ["classic_01", "classic_02", "classic_03", "boxed_01", "boxed_04"])
def test_documents_that_agree_are_matched(client: TestClient, case: str) -> None:
    batch_id, _ = reconciled_batch(client, case=case)
    outcome = result(client, batch_id)
    assert outcome["status"] == "matched", outcome["discrepancies"]
    assert outcome["discrepancies"] == []
    assert outcome["run_no"] == 1
    assert outcome["line_comparison"]
    summary = client.get("/api/v1/dashboard/summary").json()
    assert summary["matched_documents"] == 3


def test_documents_from_different_purchases_do_not_match(client: TestClient) -> None:
    batch_id = make_batch(client)
    upload(
        client,
        batch_id,
        {
            "invoice": sample("invoice", "classic_01"),
            "purchase_order": sample("purchase_order", "classic_02"),
            "goods_receipt": sample("goods_receipt", "classic_03"),
        },
    )
    assert process(client, batch_id)["result_status"] == "mismatch"
    outcome = result(client, batch_id)
    assert "po_number_mismatch" in types_in(outcome)


def test_missing_goods_receipt(client: TestClient) -> None:
    batch_id, _ = reconciled_batch(client, types=("invoice", "purchase_order"))
    outcome = result(client, batch_id)
    assert outcome["status"] == "missing_document"
    assert types_in(outcome) == {"missing_document"}


def test_discrepancies_carry_page_evidence_and_are_stored_in_order(
    client: TestClient, session: Session
) -> None:
    batch_id, ids = reconciled_batch(client)
    lines = record(client, ids["invoice"])["line_items"]
    lines[0]["quantity"] = str(int(float(lines[0]["quantity"])) + 5)
    assert correct(client, ids["invoice"], line_items=lines).status_code == 200

    outcome = result(client, batch_id)

    assert outcome["status"] == "mismatch"
    severities = [item["severity"] for item in outcome["discrepancies"]]
    assert severities == sorted(severities, key=["high", "medium", "low"].index)
    item = next(d for d in outcome["discrepancies"] if d["type"] == "quantity_mismatch")
    assert item["rule_id"] and item["id"]
    by_document = {ref["document_id"]: ref for ref in item["source_refs"]}
    assert by_document[ids["invoice"]]["method"] == "manual"
    order_or_receipt = [ref for key, ref in by_document.items() if key != ids["invoice"]]
    assert order_or_receipt[0]["page"] == 1
    assert order_or_receipt[0]["method"] == "pdf_text"
    stored = session.scalars(
        select(Discrepancy).join(ReconciliationResult).where(ReconciliationResult.is_current)
    ).all()
    assert len(stored) == len(outcome["discrepancies"])


def test_result_before_processing(client: TestClient) -> None:
    batch_id = make_batch(client)
    assert client.get(f"/api/v1/batches/{batch_id}/result").status_code == 409
    upload(client, batch_id, {"invoice": sample("invoice")})
    response = client.get(f"/api/v1/batches/{batch_id}/result")
    assert response.status_code == 409
    assert "invoice.pdf" in response.json()["error"]["message"]
    assert client.post(f"/api/v1/batches/{batch_id}/reconcile").status_code == 409


def test_two_invoices_block_reconciliation_until_one_is_removed(client: TestClient) -> None:
    batch_id = make_batch(client)
    ids = upload(
        client,
        batch_id,
        {
            "invoice": sample("invoice"),
            "second": sample("invoice", "classic_02"),
            "purchase_order": sample("purchase_order"),
            "goods_receipt": sample("goods_receipt"),
        },
    )

    state = process(client, batch_id)

    assert state["processing_status"] == "processed"
    assert state["result_status"] is None
    assert "only one invoice" in state["reconciliation_blocked"]
    assert client.get(f"/api/v1/batches/{batch_id}/result").status_code == 409

    client.delete(f"/api/v1/documents/{ids['second']}")
    assert result(client, batch_id)["status"] == "matched"


def test_a_failed_document_prevents_a_result(client: TestClient) -> None:
    batch_id = make_batch(client)
    scan = sample("goods_receipt", "scanned_01")
    ids = upload(
        client,
        batch_id,
        {
            "invoice": sample("invoice"),
            "purchase_order": sample("purchase_order"),
            "goods_receipt": sample("goods_receipt"),
            "scan": scan,
        },
    )
    state = process(client, batch_id)
    assert (state["processing_status"], state["result_status"]) == ("failed", None)
    assert "scan.pdf" in state["reconciliation_blocked"]

    client.delete(f"/api/v1/documents/{ids['scan']}")
    assert batch_status(client, batch_id) == "matched"
    assert client.get(f"/api/v1/batches/{batch_id}").json()["processing_status"] == "processed"


def test_removing_an_unprocessed_upload_restores_the_result(client: TestClient) -> None:
    batch_id, _ = reconciled_batch(client)
    extra = upload(client, batch_id, {"extra": sample("goods_receipt", "classic_02")})
    assert client.get(f"/api/v1/batches/{batch_id}").json()["processing_status"] == "draft"

    client.delete(f"/api/v1/documents/{extra['extra']}")

    batch = client.get(f"/api/v1/batches/{batch_id}").json()
    assert (batch["processing_status"], batch["result_status"]) == ("processed", "matched")


# --- A result never outlives the documents behind it --------------------------------------


def test_uploading_another_file_withdraws_the_result(client: TestClient) -> None:
    batch_id, _ = reconciled_batch(client)
    upload(client, batch_id, {"extra": sample("goods_receipt", "classic_02")})
    assert batch_status(client, batch_id) is None
    assert client.get(f"/api/v1/batches/{batch_id}/result").status_code == 409
    assert client.get("/api/v1/dashboard/summary").json()["matched_documents"] == 0

    process(client, batch_id)
    assert result(client, batch_id)["status"] == "mismatch"


def test_removing_a_document_recalculates(client: TestClient) -> None:
    batch_id, ids = reconciled_batch(client)
    client.delete(f"/api/v1/documents/{ids['goods_receipt']}")
    outcome = result(client, batch_id)
    assert (outcome["status"], outcome["run_no"]) == ("missing_document", 2)
    for name in ("invoice", "purchase_order"):
        client.delete(f"/api/v1/documents/{ids[name]}")
    assert batch_status(client, batch_id) is None


def test_changing_a_type_withdraws_the_result(client: TestClient) -> None:
    batch_id, ids = reconciled_batch(client)
    client.patch(f"/api/v1/documents/{ids['goods_receipt']}", json={"doc_type": "purchase_order"})
    assert batch_status(client, batch_id) is None


# --- Corrections --------------------------------------------------------------------------


def test_correction_recalculates_and_keeps_the_original(
    client: TestClient, session: Session
) -> None:
    batch_id, ids = reconciled_batch(client)
    invoice = ids["invoice"]
    original = record(client, invoice)
    total = original["header"]["total_amount"]

    response = correct(client, invoice, header={"total_amount": "999999.00"})

    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["version"] == original["version"] + 1
    assert updated["header"]["total_amount"] == "999999.00"
    assert updated["header"]["invoice_number"] == original["header"]["invoice_number"]
    evidence = {item["field"]: item for item in updated["evidence"]}
    assert evidence["total_amount"]["method"] == "manual"
    assert evidence["total_amount"]["page"] == 1
    assert evidence["total_amount"]["raw_text"]
    assert evidence["invoice_number"]["method"] == "pdf_text"
    outcome = result(client, batch_id)
    assert (outcome["status"], outcome["run_no"]) == ("mismatch", 2)

    stored = session.scalar(
        select(ExtractedRecord).where(ExtractedRecord.document_id == UUID(invoice))
    )
    assert stored.original_payload["total_amount"] == total
    assert str(stored.total_amount) == "999999.0000"

    correct(client, invoice, header={"total_amount": total})
    assert result(client, batch_id)["status"] == "matched"

    history = client.get(f"/api/v1/batches/{batch_id}/history").json()
    assert [run["status"] for run in history["runs"]] == ["matched", "mismatch", "matched"]
    assert [run["is_current"] for run in history["runs"]] == [True, False, False]
    changes = [entry for entry in history["audit"] if entry["action"] == "corrected"]
    assert len(changes) == 2
    assert {entry["after"]["total_amount"] for entry in changes} == {"999999.00", total}


def test_clearing_a_value_never_leaves_a_match(client: TestClient) -> None:
    batch_id, ids = reconciled_batch(client)
    updated = correct(client, ids["invoice"], header={"po_number": "  "}).json()
    assert updated["header"]["po_number"] is None
    assert ("po_number", "missing") in {
        (issue["field"], issue["code"]) for issue in updated["validation_issues"]
    }
    assert result(client, batch_id)["status"] == "needs_review"


def test_line_can_be_edited_removed_and_added(client: TestClient, session: Session) -> None:
    batch_id, ids = reconciled_batch(client)
    receipt = ids["goods_receipt"]
    lines = record(client, receipt)["line_items"]
    first, rest = lines[0], lines[1:]

    removed = correct(client, receipt, line_items=rest).json()
    assert [line["line_no"] for line in removed["line_items"]] == [x["line_no"] for x in rest]
    assert not any(
        item["field"].startswith(f"line_items[{first['line_no']}]") for item in removed["evidence"]
    )
    assert result(client, batch_id)["status"] == "mismatch"

    restored = correct(client, receipt, line_items=[*rest, first]).json()
    assert [line["line_no"] for line in restored["line_items"]] == [x["line_no"] for x in lines]
    evidence = {item["field"]: item for item in restored["evidence"]}
    added = evidence[f"line_items[{first['line_no']}].quantity"]
    assert (added["method"], added["page"]) == ("manual", None)
    # The GRN still states its original total, which the restored lines satisfy.
    assert result(client, batch_id)["status"] == "matched"


def test_saving_without_changes_does_nothing(client: TestClient) -> None:
    batch_id, ids = reconciled_batch(client)
    current = record(client, ids["invoice"])
    amount = current["header"]["total_amount"]

    response = correct(
        client,
        ids["invoice"],
        header={"total_amount": amount.removesuffix(".00")},
        line_items=current["line_items"],
    )

    assert response.json()["version"] == current["version"]
    assert result(client, batch_id)["run_no"] == 1


def test_stale_version_is_refused(client: TestClient) -> None:
    _, ids = reconciled_batch(client)
    url = f"/api/v1/documents/{ids['invoice']}/record"
    body = {"version": 1, "header": {"po_number": "PO-1"}}
    assert client.put(url, json=body).status_code == 200
    assert client.put(url, json=body).status_code == 409


@pytest.mark.parametrize(
    "changes",
    [
        {"header": {"total_amount": "abc"}},
        {"header": {"total_amount": "1.234567"}},
        {"header": {"invoice_date": "31/02/2026"}},
        {"header": {"unknown_field": "x"}},
        {"header": {"line_items": []}},
        {"line_items": [{"line_no": 1}, {"line_no": 1}]},
        {"line_items": [{"line_no": 0}]},
    ],
)
def test_invalid_corrections_change_nothing(client: TestClient, changes: dict) -> None:
    batch_id, ids = reconciled_batch(client)
    before = record(client, ids["invoice"])
    assert correct(client, ids["invoice"], **changes).status_code == 422
    assert record(client, ids["invoice"]) == before
    assert result(client, batch_id)["run_no"] == 1


# --- Tolerances and manual line pairing ----------------------------------------------------


def test_new_tolerances_are_saved_and_applied(client: TestClient) -> None:
    batch_id, ids = reconciled_batch(client)
    total = float(record(client, ids["invoice"])["header"]["total_amount"])
    correct(client, ids["invoice"], header={"total_amount": f"{total + 40:.2f}"})
    assert result(client, batch_id)["status"] == "mismatch"

    response = client.post(
        f"/api/v1/batches/{batch_id}/reconcile", json={"tolerances": {"total_abs": "50"}}
    )

    assert response.json()["status"] == "matched"
    assert response.json()["tolerances"]["total_abs"] == "50"
    assert client.get(f"/api/v1/batches/{batch_id}").json()["tolerances"]["total_abs"] == "50"


def pair(client: TestClient, batch_id: str, overrides: list, version: int | None = None):
    version = version or result(client, batch_id)["batch_version"]
    return client.put(
        f"/api/v1/batches/{batch_id}/line-matches",
        json={"version": version, "overrides": overrides},
    )


def test_manual_pairing_fixes_a_renamed_item(client: TestClient) -> None:
    batch_id, ids = reconciled_batch(client)
    lines = record(client, ids["invoice"])["line_items"]
    number = lines[0]["line_no"]
    lines[0].update(item_code=None, description="Completely different wording")
    correct(client, ids["invoice"], line_items=lines)
    assert result(client, batch_id)["status"] == "mismatch"
    override = {"document_id": ids["invoice"], "line_no": number, "po_line_no": number}

    response = pair(client, batch_id, [override])

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "matched"
    assert response.json()["line_overrides"] == [override]
    assert pair(client, batch_id, []).json()["status"] == "mismatch"


def test_removing_a_line_forgets_its_pairing(client: TestClient) -> None:
    batch_id, ids = reconciled_batch(client)
    lines = record(client, ids["invoice"])["line_items"]
    override = {"document_id": ids["invoice"], "line_no": 1, "po_line_no": None}
    pair(client, batch_id, [override])
    correct(client, ids["invoice"], line_items=lines[1:])
    assert result(client, batch_id)["line_overrides"] == []


def test_invalid_pairings_are_refused(client: TestClient) -> None:
    batch_id, ids = reconciled_batch(client)
    invoice = ids["invoice"]
    for override in (
        {"document_id": invoice, "line_no": 99, "po_line_no": 1},
        {"document_id": invoice, "line_no": 1, "po_line_no": 99},
        {"document_id": ids["purchase_order"], "line_no": 1, "po_line_no": 1},
        {"document_id": str(UUID(int=1)), "line_no": 1, "po_line_no": 1},
    ):
        assert pair(client, batch_id, [override]).status_code == 422, override
    twice = {"document_id": invoice, "line_no": 1, "po_line_no": 1}
    assert pair(client, batch_id, [twice, twice]).status_code == 422
    assert pair(client, batch_id, [twice], version=999).status_code == 409


# --- Duplicate invoices --------------------------------------------------------------------


def duplicate_items(client: TestClient, batch_id: str) -> list[dict]:
    return [
        item
        for item in result(client, batch_id)["discrepancies"]
        if item["type"] == "duplicate_invoice"
    ]


def test_only_the_later_submission_is_flagged(client: TestClient) -> None:
    first, _ = reconciled_batch(client)
    second, _ = reconciled_batch(client, suffix=b"\n% another scan")

    assert batch_status(client, second) == "mismatch"
    [item] = duplicate_items(client, second)
    reference = client.get(f"/api/v1/batches/{first}").json()["reference"]
    assert reference in item["description"]

    client.post(f"/api/v1/batches/{first}/reconcile")
    assert batch_status(client, first) == "matched"


def test_identical_file_in_another_batch(client: TestClient) -> None:
    reconciled_batch(client)
    second, _ = reconciled_batch(client)
    assert "identical invoice file" in duplicate_items(client, second)[0]["description"]


def test_deleting_the_original_clears_the_flag(client: TestClient) -> None:
    first, _ = reconciled_batch(client)
    second, _ = reconciled_batch(client, suffix=b"\n% copy")
    assert batch_status(client, second) == "mismatch"

    client.delete(f"/api/v1/batches/{first}")

    assert batch_status(client, second) == "matched"


def test_removing_the_original_invoice_clears_the_flag(client: TestClient) -> None:
    _, first_ids = reconciled_batch(client)
    second, _ = reconciled_batch(client, suffix=b"\n% copy")
    client.delete(f"/api/v1/documents/{first_ids['invoice']}")
    assert batch_status(client, second) == "matched"


def test_correcting_the_earlier_invoice_updates_the_later_batch(client: TestClient) -> None:
    _, first_ids = reconciled_batch(client)
    second, second_ids = reconciled_batch(client, case="classic_02")
    assert batch_status(client, second) == "matched"
    later = record(client, second_ids["invoice"])["header"]
    original = record(client, first_ids["invoice"])["header"]

    # The earlier invoice turns out to carry the same vendor and number as the later one.
    correct(
        client,
        first_ids["invoice"],
        header={name: later[name] for name in ("invoice_number", "vendor_gstin", "vendor_name")},
    )
    assert duplicate_items(client, second)

    correct(
        client,
        first_ids["invoice"],
        header={name: original[name] for name in ("invoice_number", "vendor_gstin", "vendor_name")},
    )
    assert batch_status(client, second) == "matched"


def test_unrelated_batches_are_not_recalculated(client: TestClient) -> None:
    reconciled_batch(client)
    other, other_ids = reconciled_batch(client, case="classic_02")
    assert result(client, other)["run_no"] == 1
    correct(client, other_ids["invoice"], header={"po_number": "PO-0"})
    assert result(client, other)["run_no"] == 2


# --- Failure --------------------------------------------------------------------------------


def test_engine_failure_releases_the_batch_and_keeps_the_data(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(*args, **kwargs):
        raise RuntimeError("engine bug")

    monkeypatch.setattr(reconciliation, "reconcile", explode)
    batch_id = make_batch(client)
    ids = upload(client, batch_id, {name: sample(name) for name in ALL})

    state = process(client, batch_id)

    assert (state["processing_status"], state["result_status"]) == ("failed", None)
    assert record(client, ids["invoice"])["line_items"]
    monkeypatch.undo()
    assert client.post(f"/api/v1/batches/{batch_id}/reconcile").json()["status"] == "matched"
    assert client.get(f"/api/v1/batches/{batch_id}").json()["processing_status"] == "processed"
