"""Finds line item tables by their column headings and reads them row by row."""

import re
from dataclasses import dataclass, field
from decimal import Decimal

from app.domain.enums import DocumentType
from app.extraction.layout import Row, Segment
from app.extraction.values import parse_amount, parse_quantity

_HEADINGS: dict[str, tuple[str, ...]] = {
    "serial": ("s no", "sl no", "sr no", "sno", "sl", "line", "line no"),
    "item_code": ("item code", "code", "sku", "part no", "part number", "material code",
                  "product code", "item no"),
    "description": ("description", "item description", "item", "items", "particulars", "product",
                    "material", "description of goods", "goods description", "item name",
                    "material description"),
    "hsn_sac": ("hsn", "sac", "hsn sac", "hsn code", "hsn sac code"),
    "quantity": ("qty", "quantity", "billed qty", "invoice qty", "order qty", "ordered qty",
                 "po qty", "ordered quantity", "received qty", "qty received", "received quantity",
                 "quantity received", "accepted qty", "qty accepted", "accepted quantity",
                 "rejected qty", "short qty"),
    "unit": ("unit", "uom", "units"),
    "unit_price": ("rate", "unit price", "price", "unit rate", "price per unit"),
    "total_amount": ("amount", "total", "line total", "value", "total amount", "net amount",
                     "line amount"),
    "other": ("gst", "tax", "discount", "disc", "cgst", "sgst", "igst", "remarks", "gst rate",
              "qty rejected", "rejected quantity", "qty short"),
}  # fmt: skip
_BY_HEADING = {name: column for column, names in _HEADINGS.items() for name in names}
_LONGEST_HEADING = max(len(name.split()) for name in _BY_HEADING)

# Text that closes a table, when the row carries no quantity.
_END = re.compile(
    r"^(sub[ -]?total|grand total|total|cgst|sgst|igst|utgst|round|amount in|amount payable|"
    r"net |taxable|tax\b|gst\b|terms|notes?\b|bank|declaration|authori[sz]ed|received by|"
    r"checked by|remarks|thank|prepared by|for )",
    re.I,
)
_PAGE_FOOTER = re.compile(r"^(page \d+|continued)", re.I)


@dataclass(frozen=True)
class Column:
    name: str
    heading: str
    x0: float
    x1: float


@dataclass
class Cell:
    text: str
    segments: list[Segment]


@dataclass
class ExtractedLine:
    page: int
    cells: dict[str, Cell]
    values: dict[str, str | Decimal | None] = field(default_factory=dict)
    # Fields whose cell had text that could not be read.
    unreadable: dict[str, str] = field(default_factory=dict)
    # The row has something under a quantity or money column, used or not.
    has_figures: bool = False


@dataclass
class TableResult:
    lines: list[ExtractedLine] = field(default_factory=list)
    # Indexes of rows that belong to a table, so header fields are not read from them.
    table_rows: set[int] = field(default_factory=set)
    notes: list[str] = field(default_factory=list)


def _clean_heading(text: str) -> str:
    text = re.sub(r"\([^)]*\)", " ", text.casefold())  # "Rate (INR)"
    return " ".join(re.sub(r"[^a-z]+", " ", text).split())


def _split_heading(segment: Segment) -> list[Column]:
    """Recognise a heading, including several headings read as one segment."""
    cleaned = _clean_heading(segment.text)
    if not cleaned:
        return []
    if cleaned in _BY_HEADING:
        return [Column(_BY_HEADING[cleaned], cleaned, segment.x0, segment.x1)]
    words = cleaned.split()
    found: list[tuple[str, int, int]] = []
    start = 0
    while start < len(words):
        for end in range(min(len(words), start + _LONGEST_HEADING), start, -1):
            phrase = " ".join(words[start:end])
            if phrase in _BY_HEADING:
                found.append((phrase, start, end))
                start = end
                break
        else:
            return []
    # Share the segment's width between the headings in proportion to their position.
    total = len(cleaned)
    columns = []
    for phrase, first, last in found:
        before = len(" ".join(words[:first])) + (1 if first else 0)
        after = len(" ".join(words[:last]))
        width = segment.x1 - segment.x0
        columns.append(
            Column(
                _BY_HEADING[phrase],
                phrase,
                segment.x0 + width * before / total,
                segment.x0 + width * after / total,
            )
        )
    return columns


def header_columns(row: Row) -> list[Column] | None:
    columns: list[Column] = []
    for segment in row.segments:
        # An unfamiliar heading still occupies its column; otherwise its values would
        # fall into a neighbouring one.
        columns += _split_heading(segment) or [
            Column("other", _clean_heading(segment.text), segment.x0, segment.x1)
        ]
    names = {column.name for column in columns}
    is_heading = (
        len(names - {"other", "serial"}) >= 3
        and "quantity" in names
        and bool(names & {"description", "item_code"})
    )
    return sorted(columns, key=lambda column: column.x0) if is_heading else None


def _quantity_column(columns: list[Column], doc_type: DocumentType) -> Column | None:
    """Choose which quantity column holds this document's quantity."""
    candidates = [column for column in columns if column.name == "quantity"]
    candidates = [
        column
        for column in candidates
        if "rejected" not in column.heading and "short" not in column.heading
    ]

    def first(*words: str) -> Column | None:
        return next((c for word in words for c in candidates if word in c.heading.split()), None)

    plain = next((c for c in candidates if c.heading in ("qty", "quantity")), None)
    if doc_type is DocumentType.GOODS_RECEIPT:
        # An ordered quantity must never be read as a received quantity.
        return first("accepted", "received") or plain
    if doc_type is DocumentType.PURCHASE_ORDER:
        return first("ordered", "order", "po") or plain
    return first("billed", "invoice") or plain


def _assign_cells(row: Row, columns: list[Column]) -> dict[int, Cell]:
    boundaries = [
        (left.x1 + right.x0) / 2 for left, right in zip(columns, columns[1:], strict=False)
    ]
    cells: dict[int, Cell] = {}
    for segment in row.segments:
        index = sum(1 for boundary in boundaries if segment.center_x > boundary)
        if index in cells:
            cells[index].text += f" {segment.text}"
            cells[index].segments.append(segment)
        else:
            cells[index] = Cell(segment.text, [segment])
    return cells


def _read_line(row: Row, columns: list[Column], quantity: Column | None) -> ExtractedLine | None:
    assigned = _assign_cells(row, columns)
    cells: dict[str, Cell] = {}
    has_figures = any(
        columns[index].name in ("quantity", "unit_price", "total_amount")
        and any(char.isdigit() for char in cell.text)
        for index, cell in assigned.items()
    )
    for index, cell in assigned.items():
        column = columns[index]
        if column.name == "quantity" and column is not quantity:
            continue
        if column.name not in ("serial", "other"):
            cells[column.name] = cell
    line = ExtractedLine(row.page, cells, has_figures=has_figures)
    for name, cell in cells.items():
        text = cell.text.strip()
        if text in ("", "-", "--", "NA", "N/A"):
            line.values[name] = None
        elif name == "quantity":
            value, unit = parse_quantity(text)
            line.values["quantity"] = value
            if unit and "unit" not in cells:
                line.values["unit"] = unit
            if value is None:
                line.unreadable[name] = text
        elif name in ("unit_price", "total_amount"):
            line.values[name] = parse_amount(text)
            if line.values[name] is None:
                line.unreadable[name] = text
        else:
            line.values[name] = text
    return line


def extract_lines(rows: list[Row], doc_type: DocumentType) -> TableResult:
    result = TableResult()
    columns: list[Column] | None = None
    quantity: Column | None = None
    previous: Row | None = None

    for index, row in enumerate(rows):
        heading = header_columns(row)
        if heading:
            columns, previous = heading, row
            quantity = _quantity_column(columns, doc_type)
            result.table_rows.add(index)
            if quantity is None:
                result.notes.append("The table has no column for the received quantity.")
            continue
        if columns is None or previous is None:
            continue
        if _PAGE_FOOTER.match(row.segments[0].text):
            result.table_rows.add(index)
            continue
        same_page = row.page == previous.page
        if same_page and row.top - previous.bottom > 3 * max(row.height, previous.height):
            columns = None
            continue

        line = _read_line(row, columns, quantity)
        # A line is kept even when none of its figures can be used.
        has_numbers = line.has_figures or bool(line.unreadable)
        has_item = bool(line.values.get("description") or line.values.get("item_code"))
        has_quantity = line.values.get("quantity") is not None
        if not has_quantity and any(_END.match(segment.text) for segment in row.segments):
            columns = None
            continue
        if has_item and has_numbers:
            result.lines.append(line)
        elif has_item and result.lines and same_page and set(line.cells) <= {"description"}:
            # A description that wraps onto a second row.
            last = result.lines[-1]
            last.values["description"] = (
                f"{last.values.get('description') or ''} {line.values['description']}".strip()
            )
        elif not same_page:
            continue  # Page headings before the table resumes.
        else:
            if has_numbers:
                result.notes.append(f"A table row on page {row.page} was not read: {row.text}")
            columns = None
            continue
        result.table_rows.add(index)
        previous = row
    return result
