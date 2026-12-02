"""Shows where in the source document a value was found."""

import streamlit as st

from api_client import ApiError
from components import ui
from components.shared import api, safe
from formatting import METHODS, label


@st.cache_data(max_entries=64, ttl=600, show_spinner=False)
def _page_image(_client, document_id: str, page: int, area: tuple | None) -> bytes:
    """Stored files never change, so a rendered page can be reused."""
    return _client.page_image(document_id, page, list(area) if area else None)


def show_source(
    document_id: str,
    field: str | None,
    evidence: dict | None,
    pages: int,
    width: int | str = "stretch",
) -> None:
    """The page image, with the value highlighted when its position is known."""
    page = evidence["page"] if evidence and evidence["page"] else None
    if page is None and pages > 1:
        page = st.number_input(
            "Page", min_value=1, max_value=pages, value=1, key=f"page-{document_id}-{field}"
        )
    page = page or 1

    if field:
        if evidence is None:
            ui.note(f"No source position is recorded for {label(field).lower()}.")
        else:
            details = [f"Page {page}", METHODS[evidence["method"]]]
            if evidence["confidence"] is not None:
                details.append(f"OCR confidence {evidence['confidence']:.0%}")
            ui.note(" · ".join(details))
            if evidence["raw_text"]:
                ui.note(f"Text in the document: {evidence['raw_text']}")
    area = tuple(evidence["bbox"]) if evidence and evidence["bbox"] else None
    try:
        image = _page_image(api(), document_id, int(page), area)
    except ApiError as error:
        st.warning(safe(error.message))
        return
    st.image(image, width=width)


@st.dialog("Source document", width="medium")
def source_dialog(document_id: str, field: str, title: str) -> None:
    try:
        record = api().record(document_id)
        pages = api().document(document_id)["page_count"] or 1
    except ApiError as error:
        st.warning(safe(error.message))
        return
    evidence = next((item for item in record["evidence"] if item["field"] == field), None)
    ui.row_text(title, label(field))
    # Narrow enough for a whole page, and so the highlight, to fit on screen.
    show_source(document_id, field, evidence, pages, width=560)
