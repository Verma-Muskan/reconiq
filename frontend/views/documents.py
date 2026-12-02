"""Create a batch, upload its documents and start processing."""

import streamlit as st

from api_client import ApiError
from components import ui
from components.shared import (
    api,
    attempt,
    current_batch,
    flash,
    open_page,
    safe,
    select_batch,
    show_flash,
)
from formatting import DOCUMENT_TYPES, parse_number

DEFAULT_TOLERANCES = {
    "total_abs": ("Total amount (₹)", "1.00"),
    "unit_price_abs": ("Unit price (₹)", "0.01"),
    "quantity_abs": ("Quantity", "0"),
}


def render() -> None:
    ui.page_header(
        "New reconciliation", "Upload an invoice, a purchase order and goods receipt notes."
    )
    show_flash()
    batch = None
    if current_batch():
        try:
            batch = api().get_batch(current_batch())
        except ApiError as error:
            if error.status != 404:
                raise
            select_batch(None)
    if batch is None:
        _create_form()
    else:
        _documents(batch)


def _create_form() -> None:
    with st.form("create-batch"):
        name = st.text_input("Batch name", placeholder="November purchases: Sharma Traders")
        with st.expander("Tolerances"):
            ui.note("Differences up to these limits count as matching.")
            columns = st.columns(len(DEFAULT_TOLERANCES))
            typed = {
                key: column.text_input(title, value=default, key=f"new-{key}")
                for column, (key, (title, default)) in zip(
                    columns, DEFAULT_TOLERANCES.items(), strict=True
                )
            }
        submitted = st.form_submit_button("Create batch", type="primary")
    if not submitted:
        return
    if not name.strip():
        st.error("Give the batch a name.")
        return
    try:
        tolerances = {key: parse_number(value) or "0" for key, value in typed.items()}
    except ValueError as error:
        st.error(safe(error))
        return
    created: dict = {}
    if attempt(lambda: created.update(api().create_batch(name, tolerances))):
        select_batch(created["id"])
        flash(f"Batch {created['reference']} created. Add its documents.")
        st.rerun()


def _documents(batch: dict) -> None:
    title, other = st.columns([4, 1.2], vertical_alignment="center")
    with title:
        ui.row_text(batch["name"], batch["reference"])
    if other.button("Start another batch", width="stretch"):
        select_batch(None)
        st.rerun()

    if batch["processing_status"] == "processing":
        st.info("This batch is being processed.")
        if st.button("Show progress", type="primary"):
            open_page("processing", batch["id"])
        return

    _uploader(batch)
    documents = api().documents(batch["id"])
    st.subheader(f"Documents ({len(documents)})")
    if not documents:
        ui.note("No files yet.")
        return
    for document in documents:
        _document_row(document)

    pending = [d for d in documents if d["processing_status"] != "processed"]
    process, review = st.columns([1, 1])
    if process.button(
        f"Process {len(pending)} document{'' if len(pending) == 1 else 's'}",
        type="primary",
        disabled=not pending,
        width="stretch",
    ) and attempt(lambda: api().process(batch["id"])):
        open_page("processing", batch["id"])
    if review.button("View results", disabled=not batch["result_status"], width="stretch"):
        open_page("results", batch["id"])


def _uploader(batch: dict) -> None:
    # A new key after each upload empties the file picker.
    counter = st.session_state.get("upload-counter", 0)
    files = st.file_uploader(
        "Add PDF, PNG or JPEG files",
        type=["pdf", "png", "jpg", "jpeg"],
        accept_multiple_files=True,
        key=f"uploader-{batch['id']}-{counter}",
    )
    rejected = st.session_state.pop("rejected-files", None)
    for item in rejected or []:
        st.warning(f"{safe(item['filename'])}: {safe(item['reason'])}")
    if not st.button("Add to batch", disabled=not files, type="primary"):
        return
    outcome: dict = {}
    payload = [(file.name, file.getvalue()) for file in files]
    if attempt(lambda: outcome.update(api().upload(batch["id"], payload))):
        st.session_state["upload-counter"] = counter + 1
        st.session_state["rejected-files"] = outcome["rejected"]
        added = len(outcome["created"])
        if added:
            flash(f"Added {added} file{'' if added == 1 else 's'}.")
        st.rerun()


def _document_row(document: dict) -> None:
    with st.container(border=True):
        name, kind, status, remove = st.columns([3, 1.8, 1.1, 0.9], vertical_alignment="center")
        with name:
            pages = document["page_count"]
            size = f"{document['size_bytes'] / 1024:,.0f} KB"
            ui.row_text(
                document["original_filename"],
                f"{size} · {pages} page{'' if pages == 1 else 's'}",
            )
        types = list(DOCUMENT_TYPES)
        chosen = kind.selectbox(
            "Document type",
            types,
            index=types.index(document["doc_type"]),
            format_func=lambda value: (
                "Detect automatically" if value == "unknown" else DOCUMENT_TYPES[value]
            ),
            key=f"type-{document['id']}-{document['doc_type']}",
            label_visibility="collapsed",
        )
        with status:
            ui.badge(document["processing_status"])
        if remove.button("Remove", key=f"remove-{document['id']}", width="stretch") and attempt(
            lambda: api().delete_document(document["id"])
        ):
            flash("File removed.")
            st.rerun()
        if document["error_message"]:
            st.error(safe(document["error_message"]))
        if chosen != document["doc_type"] and attempt(
            lambda: api().set_document_type(document["id"], chosen)
        ):
            flash("Document type changed. Process the batch to read it again.")
            st.rerun()
