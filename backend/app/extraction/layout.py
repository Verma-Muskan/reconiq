"""Page geometry shared by the PDF text layer and OCR.

A segment is a run of text with no large horizontal gap, which in a table is one cell.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from functools import cached_property

from app.domain.enums import ExtractionMethod

BBox = tuple[float, float, float, float]


@dataclass(frozen=True)
class Segment:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    # Only set when the text source reports it (OCR does; a PDF text layer does not).
    confidence: float | None = None

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def center_x(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def center_y(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def bbox(self) -> BBox:
        return (round(self.x0, 2), round(self.y0, 2), round(self.x1, 2), round(self.y1, 2))

    def overlaps_horizontally(self, other: "Segment") -> bool:
        return min(self.x1, other.x1) > max(self.x0, other.x0)


@dataclass(frozen=True)
class Row:
    page: int
    segments: tuple[Segment, ...]

    @property
    def text(self) -> str:
        return "  ".join(segment.text for segment in self.segments)

    @property
    def top(self) -> float:
        return min(segment.y0 for segment in self.segments)

    @property
    def bottom(self) -> float:
        return max(segment.y1 for segment in self.segments)

    @property
    def height(self) -> float:
        return max(segment.height for segment in self.segments)


def group_rows(segments: Iterable[Segment], page: int = 1) -> list[Row]:
    """Segments whose vertical centres are close form one visual row."""
    rows: list[list[Segment]] = []
    for segment in sorted(segments, key=lambda item: (item.center_y, item.x0)):
        if rows:
            current = rows[-1]
            center = sum(item.center_y for item in current) / len(current)
            height = min(segment.height, max(item.height for item in current))
            if abs(segment.center_y - center) <= height * 0.6:
                current.append(segment)
                continue
        rows.append([segment])
    return [Row(page, tuple(sorted(row, key=lambda item: item.x0))) for row in rows]


def merge_words(words: Sequence[Segment]) -> list[Segment]:
    """Join neighbouring words into segments, splitting where the gap is wide."""
    merged: list[Segment] = []
    for row in group_rows(words):
        current: Segment | None = None
        for word in row.segments:
            if current is not None and word.x0 - current.x1 <= max(word.height * 0.6, 3.0):
                current = Segment(
                    f"{current.text} {word.text}",
                    current.x0,
                    min(current.y0, word.y0),
                    max(current.x1, word.x1),
                    max(current.y1, word.y1),
                )
            else:
                if current is not None:
                    merged.append(current)
                current = word
        if current is not None:
            merged.append(current)
    return merged


@dataclass
class Page:
    number: int
    width: float
    height: float
    method: ExtractionMethod
    segments: list[Segment] = field(default_factory=list)

    @cached_property
    def rows(self) -> list[Row]:
        return group_rows(self.segments, self.number)


@dataclass
class DocumentText:
    pages: list[Page]

    @property
    def rows(self) -> list[Row]:
        return [row for page in self.pages for row in page.rows]

    def page(self, number: int) -> Page:
        return next(page for page in self.pages if page.number == number)

    @property
    def text(self) -> str:
        return "\n".join(row.text for row in self.rows)
