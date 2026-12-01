"""Pairs line items across documents.

Lines for the same item within one document type are summed into a group, so split
deliveries and repeated lines compare correctly. Groups are then paired one-to-one:
manual pairing, item code, exact description, and finally similar description.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from app.domain.enums import DocumentType
from app.domain.reconciliation import normalize
from app.domain.reconciliation.amounts import total_of
from app.domain.reconciliation.context import Context, Doc
from app.schemas.documents import LineItem
from app.schemas.reconciliation import LineMatchOverride, LineRef, LineSide, MatchMethod

SIMILAR_DESCRIPTION = 0.75

Line = tuple[Doc, LineItem]


@dataclass
class Group:
    lines: list[Line]

    @property
    def codes(self) -> set[str]:
        found = (normalize.identifier(line.item_code) for _, line in self.lines)
        return {code for code in found if code}

    @property
    def descriptions(self) -> set[str]:
        found = (normalize.description(line.description) for _, line in self.lines)
        return {text for text in found if text}

    @property
    def units(self) -> set[str]:
        found = (normalize.unit(line.unit) for _, line in self.lines)
        return {unit for unit in found if unit}

    @property
    def quantity(self) -> Decimal | None:
        return total_of(line.quantity for _, line in self.lines)

    @property
    def total_amount(self) -> Decimal | None:
        return total_of(line.total_amount for _, line in self.lines)

    @property
    def prices(self) -> list[Decimal | None]:
        return [line.unit_price for _, line in self.lines]

    def side(self, method: MatchMethod | None) -> LineSide:
        first = self.lines[0][1]
        prices = set(self.prices)
        units = self.units
        return LineSide(
            lines=[
                LineRef(document_id=doc.source.document_id, line_no=line.line_no)
                for doc, line in self.lines
            ],
            item_code=first.item_code,
            description=first.description,
            quantity=self.quantity,
            total_amount=self.total_amount,
            unit=next(iter(units)) if len(units) == 1 else None,
            unit_price=next(iter(prices)) if len(prices) == 1 else None,
            match_method=method,
        )


@dataclass
class Row:
    """One item as seen by up to three document types."""

    groups: dict[DocumentType, Group] = field(default_factory=dict)
    methods: dict[DocumentType, MatchMethod] = field(default_factory=dict)
    key: str = ""
    # Set for a line a person unpaired: nothing else may join it.
    locked: bool = False

    def get(self, doc_type: DocumentType) -> Group | None:
        return self.groups.get(doc_type)

    @property
    def codes(self) -> set[str]:
        return set().union(*(group.codes for group in self.groups.values()))

    @property
    def descriptions(self) -> set[str]:
        return set().union(*(group.descriptions for group in self.groups.values()))


def group_lines(lines: list[Line]) -> list[Group]:
    groups: dict[tuple[str, ...], Group] = {}
    for doc, line in lines:
        code = normalize.identifier(line.item_code)
        text = normalize.description(line.description)
        if code:
            key: tuple[str, ...] = ("code", code)
        elif text:
            key = ("description", text)
        else:  # Nothing identifies the item, so it stays on its own.
            key = ("line", str(doc.source.document_id), str(line.line_no))
        groups.setdefault(key, Group([])).lines.append((doc, line))
    return list(groups.values())


def _codes_conflict(group: Group, row: Row) -> bool:
    return bool(group.codes and row.codes and not group.codes & row.codes)


def _description_score(group_texts: set[str], row_texts: set[str]) -> float:
    scores = [
        normalize.similarity(left, right, floor=SIMILAR_DESCRIPTION)
        for left in group_texts
        for right in row_texts
        if normalize.numbers_in(left) == normalize.numbers_in(right)
    ]
    return max(scores, default=0.0)


def _pair(rows: list[Row], groups: list[Group], side: DocumentType) -> list[Group]:
    """Attach groups to rows. Returns the groups that could not be paired."""
    remaining = list(groups)

    def attach(row: Row, group: Group, method: MatchMethod) -> None:
        row.groups[side] = group
        row.methods[side] = method
        remaining.remove(group)

    def free() -> list[Row]:
        return [row for row in rows if side not in row.groups and not row.locked]

    for group in list(remaining):
        candidates = [row for row in free() if group.codes & row.codes]
        if candidates:
            method = MatchMethod.ITEM_CODE if len(candidates) == 1 else MatchMethod.AMBIGUOUS
            attach(candidates[0], group, method)

    def same_description(group: Group, row: Row) -> bool:
        return bool(group.descriptions & row.descriptions) and not _codes_conflict(group, row)

    for group in list(remaining):
        candidates = [row for row in free() if same_description(group, row)]
        if not candidates:
            continue
        contested = any(
            other is not group and same_description(other, candidates[0]) for other in remaining
        )
        unique = len(candidates) == 1 and not contested
        attach(candidates[0], group, MatchMethod.DESCRIPTION if unique else MatchMethod.AMBIGUOUS)

    open_rows = [(row, row.descriptions) for row in free()]
    scored = []
    for group_index, group in enumerate(remaining):
        texts = group.descriptions
        for row_index, (row, row_texts) in enumerate(open_rows):
            score = _description_score(texts, row_texts)
            if score >= SIMILAR_DESCRIPTION:
                scored.append((score, group_index, row_index, group, row))
    scored.sort(key=lambda item: (-item[0], item[1], item[2]))
    for score, _, _, group, row in scored:
        if group not in remaining or side in row.groups:
            continue
        tied = any(
            other[0] == score and (other[3] is group) != (other[4] is row) for other in scored
        )
        attach(row, group, MatchMethod.AMBIGUOUS if tied else MatchMethod.FUZZY)

    return remaining


def _split_overrides(
    ctx: Context, lines: list[Line], order_lines: set[int]
) -> tuple[list[Line], list[tuple[Line, LineMatchOverride]], list[LineMatchOverride]]:
    overrides = {(o.document_id, o.line_no): o for o in ctx.data.line_overrides}
    automatic: list[Line] = []
    manual: list[tuple[Line, LineMatchOverride]] = []
    unusable: list[LineMatchOverride] = []
    for doc, line in lines:
        override = overrides.get((doc.source.document_id, line.line_no))
        if override is None:
            automatic.append((doc, line))
        elif override.po_line_no is None or override.po_line_no in order_lines:
            manual.append(((doc, line), override))
        else:
            unusable.append(override)
            automatic.append((doc, line))
    return automatic, manual, unusable


def _assign_keys(rows: list[Row]) -> None:
    used: dict[str, int] = {}
    order = (DocumentType.PURCHASE_ORDER, DocumentType.INVOICE, DocumentType.GOODS_RECEIPT)
    for row in rows:
        group = next(row.groups[kind] for kind in order if kind in row.groups)
        line = group.lines[0][1]
        base = (line.item_code or line.description or f"line {line.line_no}")[:240]
        used[base] = used.get(base, 0) + 1
        row.key = base if used[base] == 1 else f"{base} #{used[base]}"


def build_rows(ctx: Context) -> tuple[list[Row], list[LineMatchOverride]]:
    """Returns the paired rows and any manual pairings that no longer apply."""
    order_lines: list[Line] = (
        [(ctx.order, line) for line in ctx.order.data.line_items] if ctx.order else []
    )
    sides = {
        DocumentType.INVOICE: (
            [(ctx.invoice, line) for line in ctx.invoice.data.line_items] if ctx.invoice else []
        ),
        DocumentType.GOODS_RECEIPT: [
            (doc, line) for doc in ctx.receipts for line in doc.data.line_items
        ],
    }
    rows = [Row({DocumentType.PURCHASE_ORDER: group}) for group in group_lines(order_lines)]
    order_numbers = {line.line_no for _, line in order_lines}

    known = {
        (doc.source.document_id, line.line_no) for lines in sides.values() for doc, line in lines
    }
    unusable = [o for o in ctx.data.line_overrides if (o.document_id, o.line_no) not in known]

    for side, lines in sides.items():
        automatic, manual, invalid = _split_overrides(ctx, lines, order_numbers)
        unusable += invalid
        # Rows a person has pinned are filled first so automatic pairing skips them.
        for (doc, line), override in manual:
            if override.po_line_no is None:
                continue
            row = next(
                row
                for row in rows
                if any(
                    item.line_no == override.po_line_no
                    for _, item in row.groups.get(DocumentType.PURCHASE_ORDER, Group([])).lines
                )
            )
            row.groups.setdefault(side, Group([])).lines.append((doc, line))
            row.methods[side] = MatchMethod.MANUAL

        groups = group_lines(automatic)
        # Further lines of an item that was pinned manually join the same row.
        for group in list(groups):
            for row in rows:
                if row.methods.get(side) is MatchMethod.MANUAL and (
                    group.codes & row.groups[side].codes
                ):
                    row.groups[side].lines += group.lines
                    groups.remove(group)
                    break

        rows += [Row({side: group}) for group in _pair(rows, groups, side)]
        # Lines a person unpaired stay alone.
        rows += [
            Row({side: Group([item])}, locked=True)
            for item, override in manual
            if override.po_line_no is None
        ]

    _assign_keys(rows)
    return rows, unusable
