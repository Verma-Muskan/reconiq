"""The Excel report, read back with openpyxl."""

from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from tests.integration.test_reconciliation_api import (
    correct,
    make_batch,
    reconciled_batch,
    record,
)

pytestmark = pytest.mark.integration

SHEETS = ["Summary", "Document comparison", "Discrepancies", "Line items"]


def report(client: TestClient, batch_id: str):
    response = client.get(f"/api/v1/batches/{batch_id}/report")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert ".xlsx" in response.headers["content-disposition"]
    return load_workbook(BytesIO(response.content))


def rows(sheet) -> list[list]:
    return [list(row) for row in sheet.iter_rows(values_only=True)]


def test_report_of_a_matched_batch(client: TestClient) -> None:
    batch_id, _ = reconciled_batch(client)
    book = report(client, batch_id)
    assert book.sheetnames == SHEETS
    summary = dict(row[:2] for row in rows(book["Summary"]) if len(row) > 1 and row[0])
    assert summary["Overall result"] == "Matched"
    assert summary["Discrepancies"] == 0
    assert "Nothing is approved or paid" in "".join(str(r[0]) for r in rows(book["Summary"]))
    assert rows(book["Discrepancies"])[1][0] == "No discrepancies were found."
    comparison = rows(book["Document comparison"])
    assert comparison[0] == ["Field", "Invoice", "Purchase order", "Goods receipt", "Check"]
    total = next(row for row in comparison if row[0] == "Total amount")
    assert isinstance(total[1], float) and total[1] == total[2]
    assert total[4] == "Matched"
    lines = rows(book["Line items"])
    assert lines[0][0] == "Item" and len(lines) > 1
    assert all(row[8] == "Matched" for row in lines[1:])


def test_report_lists_discrepancies_with_sources(client: TestClient) -> None:
    batch_id, ids = reconciled_batch(client)
    assert correct(client, ids["invoice"], header={"total_amount": "1.00"}).status_code == 200
    book = report(client, batch_id)
    found = rows(book["Discrepancies"])
    assert found[0][:3] == ["Severity", "Type", "Field"]
    row = next(r for r in found[1:] if r[2] == "Total amount")
    assert row[1] == "Amount mismatch" or "mismatch" in row[1].lower()
    assert row[6] == "1.00" and "page" in row[7]
    assert dict(r[:2] for r in rows(book["Summary"]) if r[0])["Overall result"] == "Mismatch"
    audit = client.get(f"/api/v1/batches/{batch_id}/history").json()["audit"]
    assert "report_exported" in {entry["action"] for entry in audit}


def test_text_from_documents_is_never_a_formula(client: TestClient) -> None:
    batch_id, ids = reconciled_batch(client)
    attack = '=HYPERLINK("http://example.invalid","click")'
    version = record(client, ids["invoice"])["version"]
    response = client.put(
        f"/api/v1/documents/{ids['invoice']}/record",
        json={"version": version, "header": {"vendor_name": attack}},
    )
    assert response.status_code == 200
    book = load_workbook(BytesIO(client.get(f"/api/v1/batches/{batch_id}/report").content))
    cells = [c for sheet in book for row in sheet.iter_rows() for c in row if c.value == attack]
    assert cells, "the text should appear in the report"
    assert all(cell.data_type == "s" for cell in cells)


def test_no_report_without_a_result(client: TestClient) -> None:
    empty = make_batch(client)
    assert client.get(f"/api/v1/batches/{empty}/report").status_code in (404, 409)
    missing = "00000000-0000-0000-0000-000000000000"
    assert client.get(f"/api/v1/batches/{missing}/report").status_code == 404
