import pytest

from views_data import (
    check_counts,
    describe_step,
    document_titles,
    header_comparison,
    latest_runs,
    merged_overrides,
    stage_states,
)


def states(status: str, stage: str | None = None, result: str | None = None) -> list[str]:
    document = {"processing_status": status, "stage": stage}
    return [state for _, state in stage_states(document, result)]


def test_stage_states() -> None:
    assert states("uploaded") == ["done", "pending", "pending", "pending", "pending"]
    assert states("processing") == ["done", "pending", "pending", "pending", "pending"]
    assert states("processing", "extraction") == ["done", "done", "active", "pending", "pending"]
    assert states("failed", "classification") == [
        "done", "failed", "pending", "pending", "pending",
    ]  # fmt: skip
    assert states("processed") == ["done", "done", "done", "done", "pending"]
    assert states("processed", result="matched") == ["done"] * 5


def test_document_titles_are_ordered_and_unique() -> None:
    documents = [
        {"id": "g1", "doc_type": "goods_receipt"},
        {"id": "i", "doc_type": "invoice"},
        {"id": "g2", "doc_type": "goods_receipt"},
    ]
    assert list(document_titles(documents).values()) == [
        "Invoice",
        "Goods receipt 1",
        "Goods receipt 2",
    ]


def check(
    field: str,
    status: str,
    informational: bool = False,
    line: str | None = None,
    rule: str = "rule",
) -> dict:
    return {
        "field": field,
        "status": status,
        "informational": informational,
        "line_key": line,
        "rule_id": rule,
    }


@pytest.mark.parametrize(("status", "shown"), [("matched", "—"), ("mismatch", "Mismatch")])
def test_duplicate_check_is_shown_only_when_it_finds_something(status: str, shown: str) -> None:
    records = {"i": {"doc_type": "invoice", "header": {"invoice_number": "INV-1"}}}
    result = {"checks": [check("invoice_number", status, rule="duplicate.invoice")]}
    rows = header_comparison(records, {"i": "Invoice"}, result)
    assert rows[0]["Check"] == shown


def test_header_comparison_shows_missing_values_and_worst_check() -> None:
    records = {
        "i": {"doc_type": "invoice", "header": {"total_amount": "120950.00", "po_number": None}},
        "g": {"doc_type": "goods_receipt", "header": {"po_number": "PO-1"}},
    }
    titles = {"i": "Invoice", "g": "Goods receipt"}
    result = {"checks": [check("po_number", "matched"), check("po_number", "missing")]}

    ordered = header_comparison(records, titles, result)
    assert [row["Field"] for row in ordered] == ["PO number", "Total amount"]
    rows = {row["Field"]: row for row in ordered}

    assert rows["PO number"]["Invoice"] == "—"
    assert rows["PO number"]["Goods receipt"] == "PO-1"
    assert rows["PO number"]["Check"] == "Missing"
    assert rows["Total amount"]["Invoice"] == "1,20,950.00"
    assert rows["Total amount"]["Goods receipt"] == ""


def test_notes_are_not_counted() -> None:
    result = {"checks": [check("a", "matched"), check("b", "missing", informational=True)]}
    assert check_counts(result) == {
        "matched": 1,
        "mismatch": 0,
        "needs_review": 0,
        "missing": 0,
    }


def test_a_new_pairing_replaces_the_old_decision_for_that_line() -> None:
    old = [
        {"document_id": "a", "line_no": 1, "po_line_no": 1},
        {"document_id": "a", "line_no": 2, "po_line_no": 2},
    ]
    new = {"document_id": "a", "line_no": 1, "po_line_no": None}
    assert merged_overrides(old, new) == [old[1], new]


def test_latest_run_of_each_discrepancy_is_kept() -> None:
    runs = [
        {"id": "new", "discrepancy_id": "d1"},
        {"id": "other", "discrepancy_id": "d2"},
        {"id": "old", "discrepancy_id": "d1"},
    ]
    assert {key: run["id"] for key, run in latest_runs(runs).items()} == {
        "d1": "new",
        "d2": "other",
    }


def step(tool: str, arguments: dict, output: dict | None = None, error: str | None = None) -> dict:
    return {"tool_name": tool, "arguments": arguments, "output": output, "error_message": error}


def test_steps_are_described_in_plain_words() -> None:
    titles = {"abc": "Invoice"}
    search = step("search_document_text", {"document": "abc", "query": "total"})
    search["output"] = {"matches": [], "total_matches": 2}
    assert describe_step(search, titles) == (
        "Searched the document text of Invoice: total",
        "2 matching row(s)",
    )
    assert describe_step(
        step("calculate", {"expression": "1+2"}, {"result": "3.0000"}), titles
    ) == (
        "Calculated: 1+2",
        "= 3.0000",
    )
    refused = step("propose_correction", {"document": "zzz"}, error="Not in the text.")
    assert describe_step(refused, titles) == (
        "Proposed a correction",
        "Not done: Not in the text.",
    )
    assert describe_step(step("something_new", {}), titles)[0] == "Something new"
