"""Decides which kind of document this is from its title and labels."""

import re

from app.domain.enums import DocumentType
from app.extraction.layout import DocumentText

_TITLES = {
    DocumentType.INVOICE: r"(?:tax |gst |commercial |retail )?invoice",
    DocumentType.PURCHASE_ORDER: r"purchase order",
    DocumentType.GOODS_RECEIPT: (
        r"(?:goods (?:receipt|received)(?: note)?|grn|material receipt(?: note)?)"
    ),
}
_SIGNALS = {
    DocumentType.INVOICE: [r"invoice (?:no|number|#)", r"invoice date", r"bill(?:ed)? to",
                           r"amount payable", r"tax invoice"],
    DocumentType.PURCHASE_ORDER: [r"po date", r"order date", r"(?:po|order) (?:total|value)",
                                  r"delivery (?:date|by)", r"please supply"],
    DocumentType.GOODS_RECEIPT: [r"grn (?:no|number|date|#)", r"(?:received|accepted) qty",
                                 r"qty (?:received|accepted)", r"received by",
                                 r"goods receipt"],
}  # fmt: skip

TITLE_SCORE = 10
SIGNAL_SCORE = 3
MINIMUM_SCORE = 6
MINIMUM_MARGIN = 3


def _clean(text: str) -> str:
    text = re.sub(r"\([^)]*\)", " ", text.casefold())  # "(Original for Recipient)"
    return " ".join(re.sub(r"[^a-z0-9#]+", " ", text).split())


def classification_scores(document: DocumentText) -> dict[DocumentType, int]:
    first = document.pages[0]
    heading = [
        _clean(segment.text)
        for row in first.rows
        if row.top <= first.height * 0.4
        for segment in row.segments
    ]
    body = _clean(document.text)
    scores = {}
    for doc_type, title in _TITLES.items():
        score = TITLE_SCORE if any(re.fullmatch(title, text) for text in heading) else 0
        score += sum(
            SIGNAL_SCORE for signal in _SIGNALS[doc_type] if re.search(rf"\b{signal}", body)
        )
        scores[doc_type] = score
    return scores


def classify(document: DocumentText) -> DocumentType:
    """UNKNOWN when the evidence is weak or divided; the user or LLM then decides."""
    ranked = sorted(classification_scores(document).items(), key=lambda item: -item[1])
    (best, score), (_, runner_up) = ranked[0], ranked[1]
    if score < MINIMUM_SCORE or score - runner_up < MINIMUM_MARGIN:
        return DocumentType.UNKNOWN
    return best
