"""Shapes API data for display. Pure functions."""

from editing import DATE, HEADER_FIELDS, NUMBER
from formatting import DOCUMENT_TYPES, EMPTY, STATUS, indian, label, plain_number, show_date

STAGES = ["uploading", "classification", "extraction", "validation", "reconciliation"]
_WORST_FIRST = ["mismatch", "missing", "needs_review", "matched"]
_ORDER = ["invoice", "purchase_order", "goods_receipt"]
# The order in which a person reads a comparison.
_FIELD_ORDER = [
    "invoice_number", "invoice_date", "po_number", "po_date", "grn_number", "grn_date",
    "vendor_name", "vendor_gstin", "vendor_id", "buyer_gstin", "currency", "subtotal", "tax",
    "cgst", "sgst", "igst", "round_off", "total_amount", "total_received_quantity",
]  # fmt: skip


def stage_states(document: dict, result_status: str | None) -> list[tuple[str, str]]:
    """(stage, state) with state one of done, active, pending, failed."""
    status, stage = document["processing_status"], document["stage"]
    states = {name: "pending" for name in STAGES}
    states["uploading"] = "done"
    if status == "processed":
        for name in STAGES[1:4]:
            states[name] = "done"
        if result_status:
            states["reconciliation"] = "done"
    elif status in ("processing", "failed"):
        current = stage or ("classification" if status == "failed" else None)
        if current:
            for name in STAGES[1 : STAGES.index(current)]:
                states[name] = "done"
            states[current] = "failed" if status == "failed" else "active"
    return list(states.items())


def document_titles(documents: list[dict]) -> dict[str, str]:
    """A short, unique title per document, in invoice, PO, GRN order."""
    ordered = sorted(
        documents,
        key=lambda d: _ORDER.index(d["doc_type"]) if d["doc_type"] in _ORDER else len(_ORDER),
    )
    totals: dict[str, int] = {}
    for document in ordered:
        totals[document["doc_type"]] = totals.get(document["doc_type"], 0) + 1
    seen: dict[str, int] = {}
    titles = {}
    for document in ordered:
        kind = document["doc_type"]
        seen[kind] = seen.get(kind, 0) + 1
        suffix = f" {seen[kind]}" if totals[kind] > 1 else ""
        titles[document["id"]] = f"{DOCUMENT_TYPES[kind]}{suffix}"
    return titles


def worst(statuses: list[str]) -> str | None:
    return next((status for status in _WORST_FIRST if status in statuses), None)


def _field_status(result: dict | None, name: str) -> str:
    if result is None:
        return EMPTY
    found = [
        check["status"]
        for check in result["checks"]
        if check["field"] == name
        and not check["informational"]
        and not check["line_key"]
        # "No duplicate found" is not a match between documents.
        and not (check["rule_id"].startswith("duplicate.") and check["status"] == "matched")
    ]
    status = worst(found)
    return STATUS[status][0] if status else EMPTY


def header_comparison(
    records: dict[str, dict], titles: dict[str, str], result: dict | None
) -> list[dict]:
    """One row per header field with a column per document."""
    kinds: dict[str, str] = {}
    for record in records.values():
        for name, kind in HEADER_FIELDS[record["doc_type"]]:
            kinds.setdefault(name, kind)
    rows = []
    for name, kind in sorted(kinds.items(), key=lambda item: _FIELD_ORDER.index(item[0])):
        row = {"Field": label(name)}
        has_value = False
        for document_id, title in titles.items():
            if document_id not in records:
                continue
            record = records[document_id]
            applies = any(field == name for field, _ in HEADER_FIELDS[record["doc_type"]])
            value = record["header"].get(name)
            if not applies:
                row[title] = ""
            elif value is None:
                row[title] = EMPTY
            else:
                has_value = True
                if kind == NUMBER:
                    quantity = name == "total_received_quantity"
                    row[title] = plain_number(value) if quantity else indian(value)
                else:
                    row[title] = show_date(value) if kind == DATE else str(value)
        row["Check"] = _field_status(result, name)
        if has_value or row["Check"] != EMPTY:
            rows.append(row)
    return rows


def line_table(result: dict) -> list[dict]:
    def quantity(side: dict | None) -> str:
        return EMPTY if not side or side["quantity"] is None else plain_number(side["quantity"])

    def price(side: dict | None) -> str:
        return EMPTY if not side else indian(side["unit_price"])

    rows = []
    for item in result["line_comparison"]:
        order, invoice, receipt = (
            item["purchase_order"],
            item["invoice"],
            item["goods_receipt"],
        )
        methods = {
            side["match_method"] for side in (invoice, receipt) if side and side["match_method"]
        }
        rows.append(
            {
                "Item": item["line_key"],
                "Ordered": quantity(order),
                "Billed": quantity(invoice),
                "Received": quantity(receipt),
                "PO price": price(order),
                "Invoice price": price(invoice),
                "Paired by": ", ".join(sorted(label(method).lower() for method in methods))
                or EMPTY,
                "Status": STATUS[item["status"]][0],
            }
        )
    return rows


def check_counts(result: dict) -> dict[str, int]:
    counts = {"matched": 0, "mismatch": 0, "needs_review": 0, "missing": 0}
    for check in result["checks"]:
        if not check["informational"]:
            counts[check["status"]] += 1
    return counts


def line_choices(result: dict, titles: dict[str, str]) -> tuple[list[dict], dict[int, str]]:
    """Invoice and GRN lines that can be paired by hand, and the PO lines to pair with."""
    lines = []
    order_lines: dict[int, str] = {}
    for item in result["line_comparison"]:
        order = item["purchase_order"]
        if order:
            for ref in order["lines"]:
                name = order["description"] or order["item_code"] or item["line_key"]
                order_lines[ref["line_no"]] = f"PO line {ref['line_no']}: {name}"
        for side in (item["invoice"], item["goods_receipt"]):
            if not side:
                continue
            for ref in side["lines"]:
                name = side["description"] or side["item_code"] or item["line_key"]
                title = titles.get(ref["document_id"], "Document")
                lines.append(
                    {
                        "document_id": ref["document_id"],
                        "line_no": ref["line_no"],
                        "title": f"{title}, line {ref['line_no']}: {name}",
                    }
                )
    lines.sort(key=lambda line: line["title"])
    return lines, dict(sorted(order_lines.items()))


def merged_overrides(current: list[dict], change: dict) -> list[dict]:
    """Replace any earlier decision about the same line."""
    key = (change["document_id"], change["line_no"])
    kept = [item for item in current if (item["document_id"], item["line_no"]) != key]
    return [*kept, change]


ACTIVE_RUN = ("queued", "running")
_TOOLS = {
    "get_record": "Read the extracted data",
    "search_document_text": "Searched the document text",
    "get_page_text": "Read a page",
    "calculate": "Calculated",
    "find_related_batches": "Looked for related batches",
    "propose_correction": "Proposed a correction",
    "draft_vendor_message": "Drafted a message to the vendor",
    "finish": "Concluded",
    "invalid": "Gave an unusable answer",
}


def latest_runs(runs: list[dict]) -> dict[str, dict]:
    """The newest run of each discrepancy. The API lists newest first."""
    latest: dict[str, dict] = {}
    for run in runs:
        latest.setdefault(run["discrepancy_id"], run)
    return latest


def describe_step(step: dict, titles: dict[str, str]) -> tuple[str, str]:
    """(what was done, what came of it) for one step, as plain text."""
    arguments = step["arguments"]
    title = _TOOLS.get(step["tool_name"], label(step["tool_name"]))
    document = arguments.get("document")
    if document:
        title += f" of {titles.get(document, document)}" if document in titles else ""
    detail = next(
        (
            str(arguments[key])
            for key in ("query", "expression", "field", "page", "subject")
            if arguments.get(key) not in (None, "")
        ),
        "",
    )
    if detail:
        title += f": {detail}"
    if step["error_message"]:
        return title, f"Not done: {step['error_message']}"
    output = step["output"] or {}
    if "matches" in output:
        return title, f"{output['total_matches']} matching row(s)"
    if "result" in output:
        return title, f"= {output['result']}"
    if "found_on_page" in output:
        return title, f"Found in the document, page {output['found_on_page']}"
    if "batches" in output:
        return title, f"{len(output['batches'])} related document(s)"
    return title, ""
