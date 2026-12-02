"""HTML building blocks.

Document text is untrusted: every value placed into HTML goes through `escape`.
"""

from html import escape

import streamlit as st

from formatting import SEVERITY, STATUS, discrepancy_value, label


def badge_html(text: str, tone: str) -> str:
    return f'<span class="rq-badge rq-{escape(tone)}">{escape(text)}</span>'


def status_badge(status: str | None) -> str:
    return badge_html(*STATUS.get(status, (str(status), "neutral")))


def page_header(title: str, subtitle: str) -> None:
    st.html(f'<div class="rq-header"><h1>{escape(title)}</h1><p>{escape(subtitle)}</p></div>')


def stat_cards(cards: list[tuple[str, int, str, str]]) -> None:
    """(title, value, note, tone)"""
    body = "".join(
        f'<div class="rq-card rq-stat rq-edge-{escape(tone)}">'
        f"<span>{escape(title)}</span><strong>{value:,}</strong><small>{escape(note)}</small></div>"
        for title, value, note, tone in cards
    )
    st.html(f'<div class="rq-grid">{body}</div>')


def status_banner(status: str, subtitle: str) -> None:
    text, tone = STATUS[status]
    st.html(
        f'<div class="rq-banner rq-{tone}"><strong>{escape(text)}</strong>'
        f"<span>{escape(subtitle)}</span></div>"
    )


def discrepancy_card(item: dict) -> None:
    severity, tone = SEVERITY[item["severity"]]
    line = f'<span class="rq-line">{escape(item["line_key"])}</span>' if item["line_key"] else ""
    values = ""
    if item["expected_value"] is not None or item["actual_value"] is not None:
        expected = discrepancy_value(item["type"], item["expected_value"])
        actual = discrepancy_value(item["type"], item["actual_value"])
        values = (
            '<div class="rq-values">'
            f"<div><span>Expected</span><b>{escape(expected)}</b></div>"
            f"<div><span>Actual</span><b>{escape(actual)}</b></div></div>"
        )
    st.html(
        f'<div class="rq-card rq-edge-{tone}">'
        f'<div class="rq-card-head">{badge_html(severity, tone)}'
        f"<strong>{escape(label(item['type']))}</strong>{line}</div>"
        f"<p>{escape(item['description'])}</p>{values}"
        f'<p class="rq-action">Suggested action: {escape(item["suggested_action"])}</p></div>'
    )


def stepper(title: str, status: str, states: list[tuple[str, str]]) -> None:
    marks = {"done": "✓", "active": "…", "pending": "○", "failed": "✕"}
    steps = "".join(
        f'<li class="rq-step rq-step-{state}"><i>{marks[state]}</i>'
        f"<span>{escape(label(name))}</span><small>{state}</small></li>"
        for name, state in states
    )
    st.html(
        f'<div class="rq-card"><div class="rq-card-head"><strong>{escape(title)}</strong>'
        f"{status_badge(status)}</div><ol class='rq-steps'>{steps}</ol></div>"
    )


def activity_list(entries: list[tuple[str, str]]) -> None:
    items = "".join(
        f"<li><span>{escape(text)}</span><small>{escape(when)}</small></li>"
        for text, when in entries
    )
    st.html(f'<ul class="rq-activity">{items}</ul>')


def row_text(primary: str, secondary: str = "") -> None:
    extra = f"<small>{escape(secondary)}</small>" if secondary else ""
    st.html(f'<div class="rq-cell"><span>{escape(primary)}</span>{extra}</div>')


def note(text: str) -> None:
    st.html(f'<p class="rq-note">{escape(text)}</p>')


def badge(status: str | None) -> None:
    st.html(status_badge(status))
