"""ReconIQ web interface.

streamlit run frontend/app.py
"""

from functools import partial
from pathlib import Path

import streamlit as st

from components.shared import current_batch, run_page, select_batch
from views import dashboard, documents, processing, reports, results, review

STYLES = Path(__file__).with_name("styles.css")

st.set_page_config(page_title="ReconIQ", page_icon="🧾", layout="wide")
st.html(f"<style>{STYLES.read_text(encoding='utf-8')}</style>")


def _page(module, title: str, icon: str, path: str, default: bool = False):
    return st.Page(
        partial(run_page, module.render), title=title, icon=icon, url_path=path, default=default
    )


pages = {
    "dashboard": _page(dashboard, "Dashboard", ":material/dashboard:", "dashboard", True),
    "documents": _page(documents, "New reconciliation", ":material/upload_file:", "documents"),
    "processing": _page(processing, "Processing", ":material/progress_activity:", "processing"),
    "review": _page(review, "Review and compare", ":material/compare_arrows:", "review"),
    "results": _page(results, "Results", ":material/fact_check:", "results"),
    "reports": _page(reports, "Reports", ":material/download:", "reports"),
}
st.session_state["pages"] = pages

# Remember the batch across page changes and reloads.
if current_batch():
    select_batch(current_batch())

st.logo(str(STYLES.with_name("logo.svg")), size="large")
selected = st.navigation(list(pages.values()))
selected.run()
