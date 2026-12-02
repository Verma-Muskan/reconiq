"""The investigation agent on a discrepancy: start it, watch its steps, decide on proposals."""

import streamlit as st

from components import ui
from components.shared import api, attempt, flash, safe
from formatting import EMPTY, indian, label, show_time
from views_data import ACTIVE_RUN, describe_step

REFRESH_SECONDS = 2
STATUS_TEXT = {"queued": "Waiting to start", "running": "Investigating", "failed": "Failed"}


def off_notice(status: dict) -> None:
    ui.note(f"Investigation is off. {status['reason']}")


def panel(item: dict, run: dict | None, titles: dict[str, str]) -> None:
    """Below a discrepancy card. Refreshes itself while a run is going."""
    active = bool(run) and run["status"] in ACTIVE_RUN
    st.fragment(_show, run_every=REFRESH_SECONDS if active else None)(item["id"], run, titles)


def _show(discrepancy_id: str, run: dict | None, titles: dict[str, str]) -> None:
    if run and run["status"] in ACTIVE_RUN:
        run = api().agent_run(run["id"])
        if run["status"] not in ACTIVE_RUN:
            st.rerun()  # Whole page, so that the polling stops.
    if run is None:
        clicked = st.button(
            "Investigate", key=f"investigate-{discrepancy_id}", icon=":material/search:"
        )
        if clicked and attempt(lambda: api().investigate(discrepancy_id)):
            st.rerun()
        return
    with st.expander(_heading(run), expanded=run["status"] != "completed" or _pending(run)):
        _body(discrepancy_id, run, titles)


def _pending(run: dict) -> bool:
    return any(p["status"] == "pending" for p in run["proposals"])


def _heading(run: dict) -> str:
    if run["status"] == "completed":
        return f"Investigation · {len(run['steps'])} steps"
    return f"Investigation · {STATUS_TEXT[run['status']]}"


def _body(discrepancy_id: str, run: dict, titles: dict[str, str]) -> None:
    ui.note(
        "The agent only suggests. Nothing changes until you accept a proposal. "
        f"Model: {run['provider']} {run['model']}."
    )
    if run["status"] in ACTIVE_RUN:
        st.markdown(f"**{STATUS_TEXT[run['status']]}…**")
    if run["status"] == "failed":
        st.error(safe(run["error_message"] or "The investigation failed."))
    if run["finding"]:
        st.markdown(f"**Finding**\n\n{safe(run['finding'])}")
    if run["suggested_action"]:
        st.markdown(f"**Suggested action**\n\n{safe(run['suggested_action'])}")
    for proposal in run["proposals"]:
        _proposal(proposal, titles)
    if run["steps"]:
        st.markdown("**Steps**")
        for step in run["steps"]:
            what, result = describe_step(step, titles)
            ui.row_text(f"{step['step_no']}. {what}", result)
    if run["status"] != "queued" and run["status"] not in ACTIVE_RUN:
        label_text = "Investigate again" if run["status"] == "completed" else "Try again"
        again = st.button(label_text, key=f"again-{run['id']}")
        if again and attempt(lambda: api().investigate(discrepancy_id)):
            st.rerun()


def _proposal(proposal: dict, titles: dict[str, str]) -> None:
    payload = proposal["payload"]
    with st.container(border=True):
        if proposal["proposal_type"] == "field_correction":
            document = titles.get(payload["document_id"], "Document")
            current = payload["current_value"]
            shown = indian(payload["value"]) if _is_amount(payload["value"]) else payload["value"]
            before = EMPTY if current is None else current
            st.markdown(
                f"**Proposed correction** · {safe(document)} · {safe(label(payload['field']))}\n\n"
                f"{safe(before)} → **{safe(shown)}**"
            )
            if payload["reason"]:
                st.caption(safe(payload["reason"]))
            for found in proposal["evidence"]:
                page = f"Page {found['page']}: " if found["page"] else ""
                st.caption(safe(f"Found in the document. {page}{found['text']}"))
        else:
            st.markdown(f"**Draft message to the vendor** · {safe(payload['subject'])}")
            st.code(payload["message"], language=None, wrap_lines=True)
        _decision(proposal)


def _is_amount(value: str) -> bool:
    try:
        float(value)
    except ValueError:
        return False
    return "." in value


def _decision(proposal: dict) -> None:
    if proposal["status"] != "pending":
        verb = "Accepted" if proposal["status"] == "accepted" else "Rejected"
        ui.note(f"{verb} · {show_time(proposal['decided_at'])}")
        return
    accept_text = "Apply correction" if proposal["proposal_type"] == "field_correction" else "Done"
    left, right, _ = st.columns([1, 1, 3])
    accepted = left.button(accept_text, key=f"accept-{proposal['id']}", type="primary")
    if accepted and attempt(lambda: api().decide_proposal(proposal["id"], True)):
        flash("Proposal accepted." if accept_text == "Done" else "Correction applied.")
        st.rerun()
    rejected = right.button("Reject", key=f"reject-{proposal['id']}")
    if rejected and attempt(lambda: api().decide_proposal(proposal["id"], False)):
        st.rerun()
