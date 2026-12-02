import pandas as pd
import streamlit as st

from components import investigation, ui
from components.evidence import source_dialog
from components.shared import (
    api,
    attempt,
    flash,
    open_page,
    pick_batch,
    safe,
    select_batch,
    show_flash,
)
from formatting import (
    DOCUMENT_TYPES,
    EMPTY,
    METHODS,
    STATUS,
    label,
    parse_number,
    plain_number,
    show_time,
)
from views_data import (
    check_counts,
    document_titles,
    latest_runs,
    line_choices,
    line_table,
    merged_overrides,
)

SEPARATE = 0

TOLERANCES = {
    "total_abs": "Total amount (₹)",
    "total_pct": "Total amount (%)",
    "unit_price_abs": "Unit price (₹)",
    "unit_price_pct": "Unit price (%)",
    "quantity_abs": "Quantity",
    "quantity_pct": "Quantity (%)",
}


def render() -> None:
    ui.page_header("Results", "What matched, what did not, and where each value came from.")
    show_flash()
    batch = pick_batch()
    if batch is None:
        return
    result, reason = api().result(batch["id"])
    if result is None:
        st.warning(safe(reason))
        if st.button("Go to documents", type="primary"):
            open_page("documents", batch["id"])
        _delete(batch)
        return

    ui.status_banner(
        result["status"],
        f"Run {result['run_no']} · {show_time(result['created_at'])} · "
        "For your decision; nothing is approved or paid.",
    )
    counts = check_counts(result)
    for column, (key, title) in zip(
        st.columns(4),
        [
            ("matched", "Checks matched"),
            ("mismatch", "Mismatched"),
            ("needs_review", "To review"),
            ("missing", "Missing information"),
        ],
        strict=True,
    ):
        column.metric(title, counts[key], border=True)

    titles = document_titles(api().documents(batch["id"]))
    found = len(result["discrepancies"])
    discrepancies, fields, lines, history, settings = st.tabs(
        [f"Discrepancies ({found})", "All checks", "Line items", "History", "Settings"]
    )
    with discrepancies:
        _discrepancies(batch["id"], result, titles)
    with fields:
        _checks(result, titles)
    with lines:
        _lines(batch["id"], result, titles)
    with history:
        _history(batch["id"])
    with settings:
        _tolerances(batch["id"], result)
        _delete(batch)


def _source_title(ref: dict, titles: dict[str, str]) -> str:
    title = titles.get(ref["document_id"])
    if title is None:
        title = f"{DOCUMENT_TYPES[ref['document_type']]} in another batch"
    page = f", page {ref['page']}" if ref["page"] else ""
    return title + page


def _discrepancies(batch_id: str, result: dict, titles: dict[str, str]) -> None:
    if not result["discrepancies"]:
        st.success("No discrepancies were found.")
        return
    severity = st.segmented_control(
        "Severity",
        ["all", "high", "medium", "low"],
        default="all",
        format_func=str.title,
        key="severity-filter",
    )
    agent = api().agent_status()
    runs = latest_runs(api().agent_runs(batch_id)) if agent["enabled"] else {}
    if not agent["enabled"]:
        investigation.off_notice(agent)
    for item in result["discrepancies"]:
        if severity not in (None, "all", item["severity"]):
            continue
        ui.discrepancy_card(item)
        if agent["enabled"]:
            investigation.panel(item, runs.get(item["id"]), titles)
        sources = item["source_refs"]
        if sources:
            with st.expander(f"Sources ({len(sources)})"):
                for index, ref in enumerate(sources):
                    method = f" · {METHODS[ref['method']]}" if ref["method"] else ""
                    text = f"{_source_title(ref, titles)} · {label(ref['field'])}{method}"
                    if st.button(safe(text), key=f"source-{item['id']}-{index}"):
                        source_dialog(ref["document_id"], ref["field"], _source_title(ref, titles))


def _checks(result: dict, titles: dict[str, str]) -> None:
    options = ["all", "matched", "mismatch", "needs_review", "missing"]
    chosen = st.segmented_control(
        "Outcome",
        options,
        default="all",
        format_func=lambda key: "All" if key == "all" else STATUS[key][0],
        key="check-filter",
    )
    rows = [
        {
            "Outcome": STATUS[check["status"]][0] + (" (note)" if check["informational"] else ""),
            "Field": label(check["field"]),
            "Item": check["line_key"] or "",
            "Expected": check["expected"] or EMPTY,
            "Actual": check["actual"] or EMPTY,
            "Explanation": check["explanation"],
            "Sources": ", ".join(
                dict.fromkeys(_source_title(ref, titles) for ref in check["sources"])
            ),
        }
        for check in result["checks"]
        if chosen in (None, "all", check["status"])
    ]
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    else:
        ui.note("No checks with this outcome.")


def _lines(batch_id: str, result: dict, titles: dict[str, str]) -> None:
    rows = line_table(result)
    if not rows:
        ui.note("There are no line items to compare.")
        return
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

    lines, order_lines = line_choices(result, titles)
    if not lines:
        return
    with st.expander("Change line pairing"):
        ui.note("Use this when the same item is described differently on two documents.")
        with st.form("pair-lines"):
            chosen = st.selectbox(
                "Invoice or receipt line",
                range(len(lines)),
                format_func=lambda i: lines[i]["title"],
            )
            # Streamlit treats None as "nothing chosen", so use a number no line can have.
            target = st.selectbox(
                "Pair with",
                [*order_lines, SEPARATE],
                format_func=lambda key: (
                    "Nothing (keep it separate)" if key == SEPARATE else order_lines[key]
                ),
            )
            apply = st.form_submit_button("Save pairing", type="primary")
        overrides = result["line_overrides"]
        if apply:
            change = {
                "document_id": lines[chosen]["document_id"],
                "line_no": lines[chosen]["line_no"],
                "po_line_no": None if target == SEPARATE else target,
            }
            _save_pairs(batch_id, result, merged_overrides(overrides, change))
        if overrides:
            ui.note(f"Manual pairings in use: {len(overrides)}")
            if st.button("Remove all manual pairings"):
                _save_pairs(batch_id, result, [])


def _save_pairs(batch_id: str, result: dict, overrides: list[dict]) -> None:
    if attempt(lambda: api().set_line_matches(batch_id, result["batch_version"], overrides)):
        flash("Line pairing saved and the result recalculated.")
        st.rerun()


def _history(batch_id: str) -> None:
    history = api().history(batch_id)
    st.markdown("**Runs**")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Run": run["run_no"],
                    "Status": STATUS[run["status"]][0],
                    "Discrepancies": run["discrepancy_count"],
                    "When": show_time(run["created_at"]),
                    "Current": "Yes" if run["is_current"] else "",
                }
                for run in history["runs"]
            ]
        ),
        hide_index=True,
        width="stretch",
    )
    st.markdown("**Changes**")
    for entry in history["audit"]:
        detail = ""
        if entry["action"] == "corrected":
            detail = ", ".join(label(name) for name in entry["after"])
        ui.row_text(
            f"{label(entry['action'])} {entry['entity_type']}" + (f": {detail}" if detail else ""),
            show_time(entry["created_at"]),
        )


def _tolerances(batch_id: str, result: dict) -> None:
    with st.form("tolerances"):
        st.markdown("**Tolerances**")
        ui.note("The larger of the fixed and percentage limit applies.")
        columns = st.columns(2)
        typed = {
            key: columns[index % 2].text_input(
                title,
                value=plain_number(result["tolerances"][key]),
                key=f"tolerance-{batch_id}-{result['run_no']}-{key}",
            )
            for index, (key, title) in enumerate(TOLERANCES.items())
        }
        recalculate = st.form_submit_button("Save and recalculate", type="primary")
    if not recalculate:
        return
    try:
        values = {key: parse_number(value) or "0" for key, value in typed.items()}
    except ValueError as error:
        st.error(safe(error))
        return
    if attempt(lambda: api().reconcile(batch_id, values)):
        flash("Result recalculated.")
        st.rerun()


def _delete(batch: dict) -> None:
    with st.expander("Delete this batch"):
        ui.note("Removes its documents and results. The activity log is kept.")
        confirmed = st.checkbox("I want to delete this batch", key=f"confirm-{batch['id']}")
        if st.button("Delete batch", disabled=not confirmed) and attempt(
            lambda: api().delete_batch(batch["id"])
        ):
            select_batch(None)
            flash(f"Batch {batch['reference']} deleted.")
            open_page("dashboard")
