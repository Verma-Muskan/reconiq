"""Download the result of a batch as an Excel workbook."""

import streamlit as st

from api_client import ApiError
from components import ui
from components.shared import api, open_page, pick_batch, safe, show_flash
from formatting import STATUS, show_time

SHEETS = [
    ("Summary", "Overall result, check counts, tolerances and the documents used."),
    ("Document comparison", "Every header field side by side, with the check outcome."),
    ("Discrepancies", "What differs, expected and actual values, sources and suggested action."),
    ("Line items", "Ordered, billed and received quantities and prices per item."),
]


def render() -> None:
    ui.page_header("Reports", "Download a reconciliation result as an Excel workbook.")
    show_flash()
    batch = pick_batch()
    if batch is None:
        return
    result, reason = api().result(batch["id"])
    if result is None:
        st.warning(safe(reason))
        if st.button("Go to documents", type="primary"):
            open_page("documents", batch["id"])
        return

    ui.status_banner(
        result["status"],
        f"Run {result['run_no']} · {show_time(result['created_at'])} · "
        f"{len(result['discrepancies'])} discrepancies",
    )
    st.markdown("**The workbook has four sheets**")
    for name, description in SHEETS:
        ui.row_text(name, description)
    ui.note(
        "The report shows the current stored result and supports your decision. "
        "Nothing is approved or paid."
    )

    # Preparing the file is a step of its own: it is recorded in the activity log.
    key = f"report-{batch['id']}-{result['run_no']}"
    if st.button("Prepare Excel report", type="primary", key=f"prepare-{key}"):
        try:
            st.session_state[key] = api().report(batch["id"])
        except ApiError as error:
            st.error(safe(error.message))
    if key in st.session_state:
        st.download_button(
            f"Download {batch['reference']}.xlsx",
            st.session_state[key],
            file_name=f"{batch['reference']}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            icon=":material/download:",
            key=f"download-{key}",
        )
        st.caption(f"Status at the time of preparing: {STATUS[result['status']][0]}")
