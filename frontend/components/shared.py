"""Session state, the API client, error display and the batch picker."""

import re
from collections.abc import Callable

import streamlit as st

from api_client import ApiClient, ApiError
from formatting import STATUS

PICKER = "batch-picker"


def api() -> ApiClient:
    if "api_client" not in st.session_state:
        st.session_state["api_client"] = ApiClient()
    return st.session_state["api_client"]


def safe(text: object) -> str:
    """Escape Markdown, for dynamic text in labels and messages."""
    return re.sub(r"([\\`*_{}\[\]<>()#+\-.!|~$:])", r"\\\1", str(text))


def run_page(render: Callable[[], None]) -> None:
    try:
        render()
    except ApiError as error:
        st.error(safe(error.message))


def attempt(action: Callable[[], object]) -> bool:
    """Run a change, showing the reason if the server refuses it."""
    try:
        action()
    except ApiError as error:
        st.error(safe(error.message))
        return False
    return True


def flash(message: str) -> None:
    """A message that survives the rerun that follows a change."""
    st.session_state["flash"] = message


def show_flash() -> None:
    message = st.session_state.pop("flash", None)
    if message:
        st.success(safe(message))


def current_batch() -> str | None:
    # A batch named in the address wins, so links and reloads work.
    return st.query_params.get("batch") or st.session_state.get("batch_id")


def select_batch(batch_id: str | None) -> None:
    if batch_id:
        st.session_state["batch_id"] = batch_id
        st.query_params["batch"] = batch_id
    else:
        st.session_state.pop("batch_id", None)
        st.query_params.pop("batch", None)


def open_page(name: str, batch_id: str | None = None) -> None:
    """Switch to a registered page, keeping the chosen batch."""
    if batch_id:
        select_batch(batch_id)
    page = st.session_state.get("pages", {}).get(name)
    if page is None:
        st.rerun()
    st.switch_page(page, query_params={"batch": batch_id} if batch_id else None)


def pick_batch() -> dict | None:
    """A selector shown at the top of pages that work on one batch."""
    batches = api().list_batches(limit=100)["items"]
    if not batches:
        st.info("There are no batches yet. Create one under New reconciliation.")
        return None
    by_id = {batch["id"]: batch for batch in batches}
    chosen = current_batch()
    if chosen and chosen not in by_id:
        # An older batch than the latest hundred, or one that was deleted.
        try:
            by_id[chosen] = api().get_batch(chosen)
        except ApiError:
            chosen = None
    ids = list(by_id)
    selected = chosen if chosen in by_id else ids[0]
    # The widget keeps one identity; its value follows the chosen batch.
    st.session_state[PICKER] = selected
    select_batch(selected)
    st.selectbox(
        "Batch",
        ids,
        key=PICKER,
        on_change=lambda: select_batch(st.session_state[PICKER]),
        format_func=lambda key: (
            f"{by_id[key]['reference']}  ·  {by_id[key]['name']}  ·  "
            f"{STATUS[by_id[key]['result_status']][0]}"
        ),
    )
    return by_id[selected]
