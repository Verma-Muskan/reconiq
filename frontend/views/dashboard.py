import streamlit as st

from components import ui
from components.shared import api, open_page, show_flash
from formatting import STATUS, label, show_time

PAGE_SIZE = 8
FILTERS = [None, "matched", "needs_review", "mismatch", "missing_document"]


def render() -> None:
    ui.page_header("Dashboard", "Reconciliation activity across invoices, orders and receipts.")
    show_flash()
    summary = api().dashboard()
    ui.stat_cards(
        [
            ("Total batches", summary["total_batches"], "All reconciliation batches", "info"),
            ("Matched documents", summary["matched_documents"], "In matched batches", "good"),
            ("Pending reviews", summary["pending_reviews"], "Batches needing review", "warn"),
            ("Mismatches", summary["mismatches"], "Batches with conflicts", "bad"),
        ]
    )
    if summary["missing_document_batches"]:
        ui.note(f"Batches waiting for a document: {summary['missing_document_batches']}")

    batches_column, activity_column = st.columns([2.3, 1], gap="large")
    with batches_column:
        _batches()
    with activity_column:
        st.subheader("Recent activity")
        entries = [
            (
                f"{label(item['action'])} {item['entity_type']}",
                " · ".join(filter(None, [item["batch_reference"], show_time(item["created_at"])])),
            )
            for item in summary["recent_activity"][:8]
        ]
        if entries:
            ui.activity_list(entries)
        else:
            ui.note("Nothing has happened yet.")


def _batches() -> None:
    st.subheader("Batches")
    chosen = st.selectbox(
        "Show",
        FILTERS,
        format_func=lambda value: "All batches" if value is None else STATUS[value][0],
        key="dashboard-filter",
    )
    if st.session_state.get("dashboard-last-filter") != chosen:
        st.session_state["dashboard-last-filter"] = chosen
        st.session_state["dashboard-page"] = 0
    page = st.session_state.get("dashboard-page", 0)
    data = api().list_batches(limit=PAGE_SIZE, offset=page * PAGE_SIZE, result_status=chosen)
    if not data["items"]:
        st.info("No batches to show. Create one under New reconciliation.")

    for batch in data["items"]:
        with st.container(border=True):
            name, status, button = st.columns([3, 1.4, 0.8], vertical_alignment="center")
            with name:
                documents = batch["document_count"]
                ui.row_text(
                    batch["name"],
                    f"{batch['reference']} · {documents} document"
                    f"{'' if documents == 1 else 's'} · {show_time(batch['created_at'])}",
                )
            with status:
                ready = batch["result_status"] or batch["processing_status"]
                ui.badge(ready)
            with button:
                if st.button("Open", key=f"open-{batch['id']}", width="stretch"):
                    target = "results" if batch["result_status"] else "documents"
                    open_page(target, batch["id"])

    pages = max(1, -(-data["total"] // PAGE_SIZE))
    if pages > 1:
        previous, position, following = st.columns([1, 2, 1], vertical_alignment="center")
        if previous.button("Previous", disabled=page == 0, width="stretch"):
            st.session_state["dashboard-page"] = page - 1
            st.rerun()
        with position:
            ui.note(f"Page {page + 1} of {pages}")
        if following.button("Next", disabled=page + 1 >= pages, width="stretch"):
            st.session_state["dashboard-page"] = page + 1
            st.rerun()
