from functools import partial

import streamlit as st

from components import ui
from components.shared import api, attempt, open_page, pick_batch, run_page, safe
from formatting import DOCUMENT_TYPES
from views_data import stage_states

REFRESH_SECONDS = 2


def render() -> None:
    ui.page_header("Processing", "Each document passes through five stages.")
    batch = pick_batch()
    if batch is None:
        return
    running = api().status(batch["id"])["processing_status"] == "processing"
    # Refresh only while there is something to watch.
    st.fragment(_refresh, run_every=REFRESH_SECONDS if running else None)(batch["id"], running)


def _refresh(batch_id: str, was_running: bool) -> None:
    # A refresh runs only this function, so it needs its own error handling.
    run_page(partial(_progress, batch_id, was_running))


def _progress(batch_id: str, was_running: bool) -> None:
    state = api().status(batch_id)
    running = state["processing_status"] == "processing"
    if was_running and not running:
        st.rerun()
    documents = state["documents"]
    if not documents:
        st.info("This batch has no documents yet.")
        if st.button("Add documents", type="primary"):
            open_page("documents", batch_id)
        return

    if running:
        finished = sum(d["processing_status"] in ("processed", "failed") for d in documents)
        st.progress(finished / len(documents), text=f"{finished} of {len(documents)} read")
        ui.note("Scanned pages can take a minute or more each.")
    for document in documents:
        kind = DOCUMENT_TYPES[document["doc_type"]]
        ui.stepper(
            f"{document['original_filename']} · {kind}",
            document["processing_status"],
            stage_states(document, state["result_status"]),
        )
        if document["error_message"]:
            st.error(safe(document["error_message"]))
    if running:
        return

    if state["reconciliation_blocked"]:
        st.warning(safe(state["reconciliation_blocked"]))
    elif state["result_status"]:
        ui.status_banner(state["result_status"], "Reconciliation finished.")
    pending = any(d["processing_status"] != "processed" for d in documents)
    first, second, third = st.columns(3)
    if pending:
        if first.button("Process again", type="primary", width="stretch") and attempt(
            lambda: api().process(batch_id)
        ):
            st.rerun()
    elif first.button(
        "View results", type="primary", disabled=not state["result_status"], width="stretch"
    ):
        open_page("results", batch_id)
    if second.button("Review data", width="stretch"):
        open_page("review", batch_id)
    if third.button("Manage documents", width="stretch"):
        open_page("documents", batch_id)
