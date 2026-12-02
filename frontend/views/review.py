"""Compare the three documents and correct what was read."""

import pandas as pd
import streamlit as st

from api_client import ApiError
from components import ui
from components.evidence import show_source
from components.shared import api, flash, open_page, pick_batch, safe, show_flash
from editing import HEADER_FIELDS, LINE_FIELDS, form_value, header_changes, line_changes, line_rows
from formatting import METHODS, STATUS, label
from views_data import document_titles, header_comparison, line_table

COMPARE = "compare"
ROW_HEIGHT = 35
# Pixels, chosen so that all headings are readable on a desktop screen.
COLUMN_WIDTHS = {
    "item_code": 110,
    "description": 220,
    "hsn_sac": 95,
    "quantity": 100,
    "unit": 70,
    "unit_price": 110,
    "total_amount": 130,
}


def render() -> None:
    ui.page_header(
        "Review and compare", "Check the extracted data against the source and correct it."
    )
    show_flash()
    batch = pick_batch()
    if batch is None:
        return
    documents = [d for d in api().documents(batch["id"]) if d["processing_status"] == "processed"]
    if not documents:
        st.info("No document has been processed yet.")
        if st.button("Go to documents", type="primary"):
            open_page("documents", batch["id"])
        return
    titles = document_titles(documents)
    options = [COMPARE, *titles]
    view = st.segmented_control(
        "View",
        options,
        default=COMPARE,
        required=True,
        format_func=lambda key: "Compare all" if key == COMPARE else titles[key],
        key=f"review-view-{batch['id']}",
        label_visibility="collapsed",
    )
    if view not in titles:  # "Compare all", or a document that has since been removed.
        _compare(batch["id"], documents, titles)
    else:
        _edit(next(d for d in documents if d["id"] == view), titles[view])


def _compare(batch_id: str, documents: list[dict], titles: dict[str, str]) -> None:
    records = {d["id"]: api().record(d["id"]) for d in documents}
    result, reason = api().result(batch_id)
    if result is None:
        st.warning(safe(reason))
    st.subheader("Header fields")
    header = pd.DataFrame(header_comparison(records, titles, result))
    # Tall enough for every row: a total must never be hidden below a scrollbar.
    st.dataframe(
        header, hide_index=True, width="stretch", height=ROW_HEIGHT * (len(header) + 1) + 3
    )
    if result is None:
        return
    st.subheader("Line items")
    st.dataframe(pd.DataFrame(line_table(result)), hide_index=True, width="stretch")
    if st.button("View discrepancies", type="primary"):
        open_page("results", batch_id)


def _edit(document: dict, title: str) -> None:
    record = api().record(document["id"])
    doc_type = record["doc_type"]
    issues = record["validation_issues"]
    if issues:
        with st.expander(f"Points to check ({len(issues)})", expanded=len(issues) <= 4):
            for issue in issues:
                ui.row_text(label(issue["field"]), issue["message"])

    # The version in the keys resets the inputs after every save.
    prefix = f"{document['id']}-{record['version']}"
    manual = [label(e["field"]) for e in record["evidence"] if e["method"] == "manual"]
    if manual:
        ui.note(f"{METHODS['manual']}: {', '.join(dict.fromkeys(manual))}")
    fields_column, source_column = st.columns([1.15, 1], gap="large")
    with fields_column:
        values = _header_inputs(record, doc_type, title, prefix)
    with source_column:
        _source_viewer(document, record)
    # Line items use the full width so that every column is visible.
    edited = _line_editor(record, doc_type, prefix)
    if st.button("Save corrections", type="primary", key=f"{prefix}-save"):
        _save(document, record, doc_type, values, edited)


def _header_inputs(record: dict, doc_type: str, title: str, prefix: str) -> dict[str, str]:
    st.markdown(f"**{safe(title)} details**")
    columns = st.columns(2)
    values = {}
    for index, (name, kind) in enumerate(HEADER_FIELDS[doc_type]):
        values[name] = columns[index % 2].text_input(
            label(name),
            value=form_value(kind, record["header"].get(name)),
            placeholder="DD/MM/YYYY" if kind == "date" else "Not found",
            key=f"{prefix}-{name}",
        )
    return values


def _line_editor(record: dict, doc_type: str, prefix: str) -> pd.DataFrame:
    st.markdown("**Line items**")
    ui.note("Edit a cell, add a row at the bottom, or select rows to delete them.")
    names = [name for name, _ in LINE_FIELDS[doc_type]]
    frame = pd.DataFrame(line_rows(doc_type, record["line_items"]), columns=["line_no", *names])
    return st.data_editor(
        frame.astype({name: "string" for name in names}),
        hide_index=True,
        num_rows="dynamic",
        width="stretch",
        column_order=["line_no", *names],
        column_config={
            "line_no": st.column_config.NumberColumn("Line", disabled=True, width=55),
            **{
                name: st.column_config.TextColumn(label(name), width=COLUMN_WIDTHS[name])
                for name in names
            },
        },
        key=f"{prefix}-lines",
    )


def _save(document: dict, record: dict, doc_type: str, values: dict, edited: pd.DataFrame) -> None:
    changes, errors = header_changes(doc_type, record["header"], values)
    rows = edited.astype(object).where(edited.notna(), None).to_dict("records")
    lines, line_errors = line_changes(doc_type, record["line_items"], rows)
    errors += line_errors
    if errors:
        for message in errors:
            st.error(safe(message))
        return
    if not changes and lines is None:
        st.info("Nothing was changed.")
        return
    body: dict = {"version": record["version"], "header": changes}
    if lines is not None:
        body["line_items"] = lines
    try:
        api().correct(document["id"], body)
    except ApiError as error:
        st.error(safe(error.message))
        return
    result, _ = api().result(document["batch_id"])
    outcome = f" Result: {STATUS[result['status']][0]}." if result else ""
    flash(f"Corrections saved.{outcome}")
    st.rerun()


def _source_viewer(document: dict, record: dict) -> None:
    st.markdown("**Source document**")
    by_field = {item["field"]: item for item in record["evidence"]}
    field = st.selectbox(
        "Highlight a value",
        [None, *by_field],
        format_func=lambda key: "Nothing" if key is None else label(key),
        key=f"highlight-{document['id']}",
    )
    show_source(document["id"], field, by_field.get(field), document["page_count"] or 1)
