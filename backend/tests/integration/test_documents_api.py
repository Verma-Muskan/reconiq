"""Upload, processing and extracted data through the API, using synthetic documents."""

from pathlib import Path
from uuid import UUID, uuid4

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.domain.enums import BatchStatus, DocumentStatus
from app.models import Document, ExtractedRecord, ReconciliationBatch
from app.services import processing
from app.services.pipeline import DocumentPipeline
from app.services.storage import FileStorage

pytestmark = pytest.mark.integration

SAMPLES = Path(__file__).resolve().parents[3] / "sample_data"
CLASSIC = [
    SAMPLES / "invoices" / "classic_01.pdf",
    SAMPLES / "purchase_orders" / "classic_01.pdf",
    SAMPLES / "goods_receipts" / "classic_01.pdf",
]


def make_batch(client: TestClient) -> str:
    return client.post("/api/v1/batches", json={"name": "Documents"}).json()["id"]


def upload(client: TestClient, batch_id: str, files: list[tuple[str, bytes]]):
    return client.post(
        f"/api/v1/batches/{batch_id}/documents",
        files=[("files", (name, content)) for name, content in files],
    )


def upload_classic(client: TestClient, batch_id: str) -> list[dict]:
    files = [(f"{path.parent.name}.pdf", path.read_bytes()) for path in CLASSIC]
    response = upload(client, batch_id, files)
    assert response.status_code == 201, response.text
    return response.json()["created"]


def pdf_with_text(text: str, **save_options) -> bytes:
    document = pymupdf.open()
    document.new_page().insert_text((50, 80), text)
    return document.tobytes(**save_options)


def process(client: TestClient, batch_id: str) -> dict:
    response = client.post(f"/api/v1/batches/{batch_id}/process")
    assert response.status_code == 202, response.text
    # The test client runs background work before returning, so this is the final state.
    return client.get(f"/api/v1/batches/{batch_id}/status").json()


def stored_files(storage: FileStorage) -> list[Path]:
    return [path for path in storage.root.rglob("*") if path.is_file()]


def test_upload_stores_files_and_metadata(client: TestClient, storage: FileStorage) -> None:
    batch_id = make_batch(client)
    created = upload_classic(client, batch_id)
    assert [item["processing_status"] for item in created] == ["uploaded"] * 3
    assert [item["page_count"] for item in created] == [1, 1, 1]
    assert len(stored_files(storage)) == 3
    assert client.get(f"/api/v1/batches/{batch_id}").json()["document_count"] == 3
    assert len(client.get(f"/api/v1/batches/{batch_id}/documents").json()) == 3


def test_user_filename_never_becomes_a_path(client: TestClient, storage: FileStorage) -> None:
    batch_id = make_batch(client)
    response = upload(client, batch_id, [("../../evil.pdf", CLASSIC[0].read_bytes())])
    assert response.json()["created"][0]["original_filename"] == "evil.pdf"
    [saved] = stored_files(storage)
    assert saved.parent == storage.root / batch_id
    assert saved.name != "evil.pdf"


@pytest.mark.parametrize(
    ("name", "content", "reason"),
    [
        ("empty.pdf", b"", "empty"),
        ("notes.pdf", b"just text", "Only PDF"),
        ("broken.pdf", b"%PDF-1.7 nonsense", "damaged"),
        ("big.pdf", b"%PDF-" + b"0" * (1024 * 1024), "larger than"),
        ("broken.png", b"\x89PNG\r\n\x1a\nxx", "damaged"),
    ],
)
def test_bad_files_are_rejected_with_a_reason(
    client: TestClient, storage: FileStorage, name: str, content: bytes, reason: str
) -> None:
    response = upload(client, make_batch(client), [(name, content)])
    assert response.status_code == 422
    assert reason in response.json()["rejected"][0]["reason"]
    assert stored_files(storage) == []


def test_encrypted_and_oversized_page_count_are_rejected(client: TestClient) -> None:
    encrypted = pdf_with_text(
        "secret", encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y"
    )
    long = pymupdf.open()
    for _ in range(6):
        long.new_page()
    response = upload(client, make_batch(client), [("a.pdf", encrypted), ("b.pdf", long.tobytes())])
    reasons = [item["reason"] for item in response.json()["rejected"]]
    assert "password" in reasons[0]
    assert "more than 5 pages" in reasons[1]


def test_duplicates_are_rejected_and_other_files_kept(client: TestClient) -> None:
    batch_id = make_batch(client)
    content = CLASSIC[0].read_bytes()
    first = upload(client, batch_id, [("a.pdf", content), ("b.pdf", content)]).json()
    assert (len(first["created"]), len(first["rejected"])) == (1, 1)
    again = upload(client, batch_id, [("c.pdf", content)])
    assert again.status_code == 422


def test_too_many_files_are_refused_not_truncated(client: TestClient, storage: FileStorage) -> None:
    files = [(f"{number}.pdf", pdf_with_text(f"file {number}")) for number in range(21)]
    response = upload(client, make_batch(client), files)
    assert response.status_code == 400
    assert "at most 20" in response.json()["error"]["message"]
    assert stored_files(storage) == []


def test_upload_to_unknown_batch(client: TestClient) -> None:
    assert upload(client, str(uuid4()), [("a.pdf", b"x")]).status_code == 404


def test_processing_classifies_extracts_and_validates(client: TestClient, session: Session) -> None:
    batch_id = make_batch(client)
    created = upload_classic(client, batch_id)

    state = process(client, batch_id)

    assert state["processing_status"] == "processed"
    types = {item["original_filename"]: item["doc_type"] for item in state["documents"]}
    assert types == {
        "invoices.pdf": "invoice",
        "purchase_orders.pdf": "purchase_order",
        "goods_receipts.pdf": "goods_receipt",
    }
    invoice = next(item for item in created if item["original_filename"] == "invoices.pdf")
    record = client.get(f"/api/v1/documents/{invoice['id']}/record").json()
    assert record["header"]["invoice_number"].startswith("INV/")
    assert record["line_items"]
    evidence = {item["field"]: item for item in record["evidence"]}
    total = evidence["total_amount"]
    assert (total["page"], total["method"], total["confidence"]) == (1, "pdf_text", None)
    assert "line_items[1].quantity" in evidence

    stored = session.scalar(
        select(ExtractedRecord).where(ExtractedRecord.document_id == UUID(invoice["id"]))
    )
    assert stored.doc_number_norm.startswith("INV")
    assert stored.total_amount is not None
    assert stored.original_payload["line_items"]


def test_processing_twice_is_refused(client: TestClient) -> None:
    batch_id = make_batch(client)
    assert client.post(f"/api/v1/batches/{batch_id}/process").status_code == 409
    upload_classic(client, batch_id)
    process(client, batch_id)
    assert client.post(f"/api/v1/batches/{batch_id}/process").status_code == 409


def test_unknown_type_fails_until_the_user_chooses(client: TestClient) -> None:
    batch_id = make_batch(client)
    content = pdf_with_text("A letter that is none of the three documents.")
    [document] = upload(client, batch_id, [("letter.pdf", content)]).json()["created"]

    state = process(client, batch_id)

    assert state["processing_status"] == "failed"
    assert "type could not be determined" in state["documents"][0]["error_message"]
    assert state["documents"][0]["stage"] == "classification"

    changed = client.patch(
        f"/api/v1/documents/{document['id']}", json={"doc_type": "invoice"}
    ).json()
    assert (changed["type_source"], changed["processing_status"]) == ("user", "uploaded")

    state = process(client, batch_id)
    assert state["processing_status"] == "processed"
    record = client.get(f"/api/v1/documents/{document['id']}/record").json()
    assert record["header"]["total_amount"] is None
    codes = {(issue["field"], issue["code"]) for issue in record["validation_issues"]}
    assert {("total_amount", "missing"), ("line_items", "missing")} <= codes


def test_changing_type_discards_old_data(client: TestClient) -> None:
    batch_id = make_batch(client)
    created = upload_classic(client, batch_id)
    process(client, batch_id)
    document_id = created[0]["id"]

    client.patch(f"/api/v1/documents/{document_id}", json={"doc_type": "purchase_order"})

    assert client.get(f"/api/v1/documents/{document_id}/record").status_code == 404
    assert client.get(f"/api/v1/batches/{batch_id}").json()["processing_status"] == "draft"


def test_one_failure_does_not_stop_other_documents(client: TestClient) -> None:
    batch_id = make_batch(client)
    scan = (SAMPLES / "invoices" / "scanned_01.pdf").read_bytes()
    upload(client, batch_id, [("scan.pdf", scan), ("ok.pdf", CLASSIC[0].read_bytes())])

    state = process(client, batch_id)

    by_name = {item["original_filename"]: item for item in state["documents"]}
    assert state["processing_status"] == "failed"
    assert by_name["ok.pdf"]["processing_status"] == "processed"
    assert "OCR" in by_name["scan.pdf"]["error_message"]


def test_unexpected_errors_are_reported_without_details(
    client: TestClient, pipeline: DocumentPipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(*args, **kwargs):
        raise RuntimeError("internal detail")

    monkeypatch.setattr(pipeline, "analyse", explode)
    batch_id = make_batch(client)
    upload_classic(client, batch_id)

    state = process(client, batch_id)

    assert state["processing_status"] == "failed"
    messages = {item["error_message"] for item in state["documents"]}
    assert messages == {processing.UNEXPECTED}


def test_changes_are_refused_while_processing(client: TestClient, session: Session) -> None:
    batch_id = make_batch(client)
    created = upload_classic(client, batch_id)
    session.get_one(ReconciliationBatch, UUID(batch_id)).processing_status = BatchStatus.PROCESSING
    session.commit()
    document = f"/api/v1/documents/{created[0]['id']}"
    assert upload(client, batch_id, [("x.pdf", b"%PDF-")]).status_code == 409
    assert client.delete(document).status_code == 409
    assert client.patch(document, json={"doc_type": "invoice"}).status_code == 409
    assert client.post(f"/api/v1/batches/{batch_id}/process").status_code == 409


def test_interrupted_processing_is_recovered(client: TestClient, session: Session) -> None:
    batch_id = make_batch(client)
    upload_classic(client, batch_id)
    processing.start(session, Settings(_env_file=None), UUID(batch_id))

    assert processing.recover_interrupted(session) == 1

    session.expire_all()
    statuses = set(session.scalars(select(Document.processing_status)))
    assert statuses == {DocumentStatus.FAILED}
    assert process(client, batch_id)["processing_status"] == "processed"


def test_download_and_page_image(client: TestClient) -> None:
    batch_id = make_batch(client)
    [document] = upload(client, batch_id, [("a.pdf", CLASSIC[0].read_bytes())]).json()["created"]
    base = f"/api/v1/documents/{document['id']}"
    assert client.get(f"{base}/file").content == CLASSIC[0].read_bytes()
    image = client.get(f"{base}/pages/1")
    assert image.headers["content-type"] == "image/png"
    assert image.content.startswith(b"\x89PNG")
    assert client.get(f"{base}/pages/2").status_code == 404
    assert client.get(f"{base}/pages/0").status_code == 422


def test_page_image_can_highlight_a_value(client: TestClient, storage: FileStorage) -> None:
    batch_id = make_batch(client)
    picture = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 400, 300))
    picture.clear_with(255)
    files = [("a.pdf", CLASSIC[0].read_bytes()), ("b.png", picture.tobytes("png"))]
    created = upload(client, batch_id, files).json()["created"]
    for document in created:
        url = f"/api/v1/documents/{document['id']}/pages/1"
        plain = client.get(url)
        marked = client.get(url, params={"highlight": "40,60,200,90"})
        assert marked.status_code == 200
        assert marked.content != plain.content
        assert client.get(url).content == plain.content  # the file itself is unchanged
    for bad in ("1,2,3", "a,b,c,d", "nan,1,2,3", "1e9,1,2,3"):
        assert client.get(url, params={"highlight": bad}).status_code == 422, bad


def test_removing_a_document_removes_its_file(client: TestClient, storage: FileStorage) -> None:
    batch_id = make_batch(client)
    created = upload_classic(client, batch_id)
    assert client.delete(f"/api/v1/documents/{created[0]['id']}").status_code == 204
    assert len(stored_files(storage)) == 2


def test_deleting_a_batch_removes_files_and_records(
    client: TestClient, storage: FileStorage, session: Session
) -> None:
    batch_id = make_batch(client)
    upload_classic(client, batch_id)
    process(client, batch_id)

    assert client.delete(f"/api/v1/batches/{batch_id}").status_code == 204

    assert stored_files(storage) == []
    assert session.scalars(select(ExtractedRecord)).all() == []
