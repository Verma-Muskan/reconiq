"""Generates synthetic invoices, purchase orders and goods receipts with known values.

    .venv\\Scripts\\python.exe evaluation\\generate_data.py

Layouts:
  classic, boxed  used while developing the extraction rules
  heldout         NOT used for tuning; reported separately
  scanned         classic pages rendered as slightly rotated images, so they need OCR

All companies, GSTINs and prices are invented. Output is the same on every run.
"""

import json
import random
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIR = ROOT / "sample_data"
TRUTH_DIR = ROOT / "evaluation" / "ground_truth"
FOLDERS = {
    "invoice": "invoices",
    "purchase_order": "purchase_orders",
    "goods_receipt": "goods_receipts",
}
CASES_PER_LAYOUT = 8
SCANNED_CASES = 3

VENDORS = [
    ("Sharma Traders Pvt Ltd", "27ABCDE1234F1Z5", "V-1001"),
    ("Gupta Hardware Stores", "07FGHIJ5678K1Z3", "V-1002"),
    ("Lakshmi Industrial Supplies LLP", "33KLMNO9012P1Z8", "V-1003"),
    ("Verdant Packaging Solutions", "24QRSTU3456V1Z2", "V-1004"),
    ("Iyer Electricals Private Limited", "29WXYZA7890B1Z6", "V-1005"),
]
BUYERS = [
    ("Northwind Manufacturing Pvt Ltd", "29PQRSX5678L1Z2"),
    ("Aravali Engineering Works", "08CDEFG2345H1Z9"),
]
CATALOG = [
    ("BRK-01", "Steel Bracket", "7308", "pcs", "1000.00"),
    ("BLT-08", "Hex Bolt M8", "7318", "pcs", "5.50"),
    ("NUT-08", "Hex Nut M8", "7318", "pcs", "2.25"),
    ("CBL-15", "Copper Cable 1.5 mm", "8544", "m", "42.00"),
    ("PNT-20", "Industrial Paint Grey", "3208", "l", "385.00"),
    ("BOX-12", "Corrugated Carton Large", "4819", "pcs", "36.75"),
    ("GLV-02", "Safety Gloves Nitrile", "4015", "pair", "95.00"),
    ("BRG-62", "Ball Bearing 6204", "8482", "pcs", "215.00"),
    ("WLD-31", "Welding Rod 3.15 mm", "8311", "kg", "178.50"),
    ("VLV-25", "Brass Ball Valve 25 mm", "8481", "pcs", "640.00"),
]


def paisa(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def indian(value: Decimal) -> str:
    """1234567.5 -> 12,34,567.50"""
    sign = "-" if value < 0 else ""
    whole, fraction = f"{abs(value):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return sign + ",".join([*groups, tail]) + "." + fraction


@dataclass
class Line:
    code: str
    description: str
    hsn: str
    unit: str
    quantity: int
    price: Decimal

    @property
    def total(self) -> Decimal:
        return paisa(self.price * self.quantity)


@dataclass
class Case:
    number: int
    vendor: tuple[str, str, str]
    buyer: tuple[str, str]
    lines: list[Line]
    po_number: str
    invoice_number: str
    grn_number: str
    po_date: date
    interstate: bool
    rounded: bool

    @property
    def subtotal(self) -> Decimal:
        return sum((line.total for line in self.lines), Decimal(0))

    @property
    def half_tax(self) -> Decimal:
        return paisa(self.subtotal * Decimal("0.09"))

    @property
    def tax(self) -> Decimal:
        if self.interstate:
            return paisa(self.subtotal * Decimal("0.18"))
        return self.half_tax * 2

    @property
    def round_off(self) -> Decimal | None:
        if not self.rounded:
            return None
        exact = self.subtotal + self.tax
        return exact.quantize(Decimal("1"), rounding=ROUND_HALF_UP) - exact

    @property
    def total(self) -> Decimal:
        return self.subtotal + self.tax + (self.round_off or Decimal(0))


def make_case(number: int, rng: random.Random) -> Case:
    items = rng.sample(CATALOG, rng.randint(2, 6))
    lines = [
        Line(code, name, hsn, unit, rng.randint(2, 600), Decimal(price))
        for code, name, hsn, unit, price in items
    ]
    po_date = date(2026, 1, 5) + timedelta(days=rng.randint(0, 300))
    return Case(
        number=number,
        vendor=rng.choice(VENDORS),
        buyer=rng.choice(BUYERS),
        lines=lines,
        po_number=f"PO-{rng.randint(1000, 9999)}",
        invoice_number=f"INV/{po_date.year}/{rng.randint(100, 99999):05d}",
        grn_number=f"GRN-{rng.randint(10000, 99999)}",
        po_date=po_date,
        interstate=number % 3 == 0,
        rounded=number % 2 == 0,
    )


class Canvas:
    def __init__(self) -> None:
        self.document = pymupdf.open()
        self.page = self.document.new_page(width=595, height=842)

    def text(self, x: float, y: float, value: str, size: float = 9, bold: bool = False) -> None:
        self.page.insert_text((x, y), value, fontsize=size, fontname="hebo" if bold else "helv")

    def right(self, x: float, y: float, value: str, size: float = 9, bold: bool = False) -> None:
        font = "hebo" if bold else "helv"
        width = pymupdf.get_text_length(value, fontname=font, fontsize=size)
        self.text(x - width, y, value, size, bold)

    def rule(self, y: float) -> None:
        self.page.draw_line((36, y), (559, y), width=0.5)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.document.set_metadata({})
        self.document.save(path, garbage=3, deflate=True, no_new_id=True)


# (heading, x, alignment, value function)
Column = tuple[str, float, str, callable]


def table(canvas: Canvas, y: float, columns: list[Column], lines: list[Line]) -> float:
    def put(x, y, value, align, bold=False):
        (canvas.right if align == "right" else canvas.text)(x, y, value, 9, bold)

    canvas.rule(y - 12)
    for heading, x, align, _ in columns:
        put(x, y, heading, align, bold=True)
    canvas.rule(y + 5)
    y += 20
    for index, line in enumerate(lines, start=1):
        for _, x, align, value in columns:
            put(x, y, value(index, line), align)
        y += 17
    canvas.rule(y - 8)
    return y + 10


def truth_lines(lines: list[Line], *, priced: bool, hsn: bool = True) -> list[dict]:
    result = []
    for number, line in enumerate(lines, start=1):
        item = {
            "line_no": number,
            "item_code": line.code,
            "description": line.description,
            "hsn_sac": line.hsn if hsn else None,
            "quantity": str(line.quantity),
            "unit": line.unit,
            "unit_price": str(line.price) if priced else None,
            "total_amount": str(line.total) if priced else None,
        }
        result.append(item)
    return result


def money_truth(case: Case) -> dict:
    return {
        "subtotal": str(case.subtotal),
        "tax": None,
        "cgst": None if case.interstate else str(case.half_tax),
        "sgst": None if case.interstate else str(case.half_tax),
        "igst": str(case.tax) if case.interstate else None,
        "round_off": None if case.round_off is None else str(case.round_off),
        "total_amount": str(case.total),
    }


def tax_rows(case: Case) -> list[tuple[str, Decimal]]:
    if case.interstate:
        return [("IGST @ 18%", case.tax)]
    return [("CGST @ 9%", case.half_tax), ("SGST @ 9%", case.half_tax)]


def invoice_date(case: Case) -> date:
    return case.po_date + timedelta(days=9)


def grn_date(case: Case) -> date:
    return case.po_date + timedelta(days=7)


# --- classic ----------------------------------------------------------------------------

PRICED = [
    ("Item Code", 36, "left", lambda i, v: v.code),
    ("Description", 100, "left", lambda i, v: v.description),
    ("HSN", 262, "left", lambda i, v: v.hsn),
    ("Qty", 340, "right", lambda i, v: str(v.quantity)),
    ("Unit", 358, "left", lambda i, v: v.unit),
    ("Rate", 465, "right", lambda i, v: indian(v.price)),
    ("Amount", 557, "right", lambda i, v: indian(v.total)),
]


def totals(canvas: Canvas, y: float, rows: list[tuple[str, str]], x: float = 380) -> None:
    for label, value in rows:
        canvas.text(x, y, label, bold="Total" in label)
        canvas.right(557, y, value, bold="Total" in label)
        y += 16


def classic_invoice(case: Case) -> tuple[Canvas, dict]:
    c = Canvas()
    c.text(240, 40, "TAX INVOICE", 14, True)
    c.text(36, 72, case.vendor[0], 12, True)
    c.text(36, 88, f"GSTIN: {case.vendor[1]}")
    for index, row in enumerate(
        [
            f"Invoice No: {case.invoice_number}",
            f"Invoice Date: {invoice_date(case):%d/%m/%Y}",
            f"PO Number: {case.po_number}",
            "Currency: INR",
        ]
    ):
        c.text(370, 72 + 16 * index, row)
    c.text(36, 150, "Bill To:", bold=True)
    c.text(36, 165, case.buyer[0])
    c.text(36, 180, f"GSTIN: {case.buyer[1]}")
    y = table(c, 220, PRICED, case.lines)
    rows = [("Subtotal", indian(case.subtotal))]
    rows += [(label, indian(value)) for label, value in tax_rows(case)]
    if case.round_off is not None:
        rows.append(("Round Off", indian(case.round_off)))
    rows.append(("Grand Total", indian(case.total)))
    totals(c, y, rows)
    truth = {
        "invoice_number": case.invoice_number,
        "invoice_date": invoice_date(case).isoformat(),
        "po_number": case.po_number,
        "vendor_name": case.vendor[0],
        "vendor_gstin": case.vendor[1],
        "vendor_id": None,
        "buyer_gstin": case.buyer[1],
        "currency": "INR",
        **money_truth(case),
        "line_items": truth_lines(case.lines, priced=True),
    }
    return c, truth


def classic_order(case: Case) -> tuple[Canvas, dict]:
    c = Canvas()
    c.text(225, 40, "PURCHASE ORDER", 14, True)
    c.text(36, 72, case.buyer[0], 12, True)
    c.text(36, 88, f"GSTIN: {case.buyer[1]}")
    c.text(370, 72, f"PO Number: {case.po_number}")
    c.text(370, 88, f"PO Date: {case.po_date:%d-%m-%Y}")
    c.text(36, 130, "Vendor:", bold=True)
    c.text(36, 145, case.vendor[0])
    c.text(36, 160, f"GSTIN: {case.vendor[1]}")
    c.text(36, 175, f"Vendor Code: {case.vendor[2]}")
    columns = [("Order Qty" if h == "Qty" else h, x, a, f) for h, x, a, f in PRICED]
    y = table(c, 220, columns, case.lines)
    rows = [("Sub Total", indian(case.subtotal))]
    rows += [(label, indian(value)) for label, value in tax_rows(case)]
    if case.round_off is not None:
        rows.append(("Round Off", indian(case.round_off)))
    rows.append(("PO Total", f"Rs. {indian(case.total)}"))
    totals(c, y, rows)
    truth = {
        "po_number": case.po_number,
        "po_date": case.po_date.isoformat(),
        "vendor_name": case.vendor[0],
        "vendor_gstin": case.vendor[1],
        "vendor_id": case.vendor[2],
        "buyer_gstin": case.buyer[1],
        "currency": "INR",
        **money_truth(case),
        "line_items": truth_lines(case.lines, priced=True),
    }
    return c, truth


def classic_receipt(case: Case) -> tuple[Canvas, dict]:
    c = Canvas()
    c.text(205, 40, "GOODS RECEIPT NOTE", 14, True)
    c.text(36, 80, f"GRN No: {case.grn_number}")
    c.text(36, 96, f"GRN Date: {grn_date(case):%d/%m/%Y}")
    c.text(370, 80, f"PO Number: {case.po_number}")
    c.text(36, 124, f"Supplier: {case.vendor[0]}")
    columns = [
        ("Item Code", 36, "left", lambda i, v: v.code),
        ("Description", 110, "left", lambda i, v: v.description),
        ("Ordered Qty", 370, "right", lambda i, v: str(v.quantity + 10)),
        ("Received Qty", 460, "right", lambda i, v: str(v.quantity)),
        ("Unit", 490, "left", lambda i, v: v.unit),
    ]
    y = table(c, 170, columns, case.lines)
    received = sum(line.quantity for line in case.lines)
    c.text(36, y, f"Total Received Quantity: {received}")
    c.text(36, y + 40, "Received By: Stores Department")
    truth = {
        "grn_number": case.grn_number,
        "grn_date": grn_date(case).isoformat(),
        "po_number": case.po_number,
        "vendor_name": case.vendor[0],
        "vendor_gstin": None,
        "total_received_quantity": str(received),
        "line_items": truth_lines(case.lines, priced=False, hsn=False),
    }
    return c, truth


# --- boxed ------------------------------------------------------------------------------


def stacked(canvas: Canvas, y: float, pairs: list[tuple[str, str]]) -> None:
    for index, (label, value) in enumerate(pairs):
        x = 36 + 180 * index
        canvas.text(x, y, label, 8, True)
        canvas.text(x, y + 14, value, 10)


BOXED_COLUMNS = [
    ("Sl", 36, "left", lambda i, v: str(i)),
    ("Particulars", 58, "left", lambda i, v: v.description),
    ("SKU", 215, "left", lambda i, v: v.code),
    ("UOM", 285, "left", lambda i, v: v.unit),
    ("Quantity", 375, "right", lambda i, v: str(v.quantity)),
    ("Unit Price", 460, "right", lambda i, v: indian(v.price)),
    ("Line Total", 557, "right", lambda i, v: indian(v.total)),
]


def boxed_invoice(case: Case) -> tuple[Canvas, dict]:
    c = Canvas()
    c.text(36, 45, case.vendor[0], 15, True)
    c.text(36, 62, f"Supplier GSTIN: {case.vendor[1]}")
    c.right(557, 45, "INVOICE", 16, True)
    stacked(
        c,
        100,
        [
            ("Invoice Number", case.invoice_number),
            ("Invoice Date", f"{invoice_date(case):%d %b %Y}"),
            ("Order Ref No", case.po_number),
        ],
    )
    c.text(36, 148, "Billed To", bold=True)
    c.text(36, 163, case.buyer[0])
    c.text(36, 178, f"Buyer GSTIN: {case.buyer[1]}")
    y = table(c, 225, BOXED_COLUMNS, case.lines)
    rows = [("Taxable Value", f"Rs. {indian(case.subtotal)}")]
    rows += [(label.split(" @")[0], f"Rs. {indian(value)}") for label, value in tax_rows(case)]
    rows.append(("Total Tax", f"Rs. {indian(case.tax)}"))
    if case.round_off is not None:
        rows.append(("Rounding", indian(case.round_off)))
    rows.append(("Amount Payable", f"Rs. {indian(case.total)}"))
    totals(c, y, rows, x=360)
    truth = {
        "invoice_number": case.invoice_number,
        "invoice_date": invoice_date(case).isoformat(),
        "po_number": case.po_number,
        "vendor_name": case.vendor[0],
        "vendor_gstin": case.vendor[1],
        "vendor_id": None,
        "buyer_gstin": case.buyer[1],
        "currency": "INR",
        **money_truth(case),
        "tax": str(case.tax),
        "line_items": truth_lines(case.lines, priced=True, hsn=False),
    }
    return c, truth


def boxed_order(case: Case) -> tuple[Canvas, dict]:
    c = Canvas()
    c.text(36, 45, case.buyer[0], 15, True)
    c.text(36, 62, f"GSTIN: {case.buyer[1]}")
    c.right(557, 45, "PURCHASE ORDER", 16, True)
    stacked(
        c,
        100,
        [("Order No", case.po_number), ("Order Date", f"{case.po_date:%d %B %Y}")],
    )
    c.text(36, 150, f"Supplier Name: {case.vendor[0]}")
    c.text(36, 166, f"Supplier GSTIN: {case.vendor[1]}")
    columns = [
        ("Product Code", 36, "left", lambda i, v: v.code),
        ("Material Description", 120, "left", lambda i, v: v.description),
        ("Quantity", 335, "right", lambda i, v: str(v.quantity)),
        ("UOM", 355, "left", lambda i, v: v.unit),
        ("Rate", 465, "right", lambda i, v: indian(v.price)),
        ("Value", 557, "right", lambda i, v: indian(v.total)),
    ]
    y = table(c, 210, columns, case.lines)
    rows = [("Total Before Tax", indian(case.subtotal))]
    rows += [(label, indian(value)) for label, value in tax_rows(case)]
    if case.round_off is not None:
        rows.append(("Round Off", indian(case.round_off)))
    rows.append(("Order Total", f"INR {indian(case.total)}"))
    totals(c, y, rows, x=360)
    truth = {
        "po_number": case.po_number,
        "po_date": case.po_date.isoformat(),
        "vendor_name": case.vendor[0],
        "vendor_gstin": case.vendor[1],
        "vendor_id": None,
        "buyer_gstin": case.buyer[1],
        "currency": "INR",
        **money_truth(case),
        "line_items": truth_lines(case.lines, priced=True, hsn=False),
    }
    return c, truth


def boxed_receipt(case: Case) -> tuple[Canvas, dict]:
    c = Canvas()
    c.right(557, 45, "Goods Received Note", 16, True)
    c.text(36, 45, case.buyer[0], 13, True)
    stacked(
        c,
        90,
        [
            ("Receipt No", case.grn_number),
            ("Receipt Date", f"{grn_date(case):%d-%b-%Y}"),
            ("Against PO No", case.po_number),
        ],
    )
    c.text(36, 140, "Received From", bold=True)
    c.text(36, 155, case.vendor[0])
    columns = [
        ("Description", 36, "left", lambda i, v: v.description),
        ("Code", 240, "left", lambda i, v: v.code),
        ("UOM", 330, "left", lambda i, v: v.unit),
        ("Qty Received", 450, "right", lambda i, v: str(v.quantity)),
        ("Qty Rejected", 550, "right", lambda i, v: "0"),
    ]
    table(c, 200, columns, case.lines)
    truth = {
        "grn_number": case.grn_number,
        "grn_date": grn_date(case).isoformat(),
        "po_number": case.po_number,
        "vendor_name": case.vendor[0],
        "vendor_gstin": None,
        "total_received_quantity": None,
        "line_items": truth_lines(case.lines, priced=False, hsn=False),
    }
    return c, truth


# --- heldout (do not tune extraction rules against these) --------------------------------

HELDOUT_COLUMNS = [
    ("#", 36, "left", lambda i, v: str(i)),
    ("Description of Goods", 55, "left", lambda i, v: v.description),
    ("HSN/SAC", 255, "left", lambda i, v: v.hsn),
    ("Qty", 365, "right", lambda i, v: f"{v.quantity} {v.unit}"),
    ("Rate", 450, "right", lambda i, v: indian(v.price)),
    ("Amount", 557, "right", lambda i, v: indian(v.total)),
]


def heldout_lines(case: Case) -> list[dict]:
    return [{**item, "item_code": None} for item in truth_lines(case.lines, priced=True)]


def heldout_invoice(case: Case) -> tuple[Canvas, dict]:
    c = Canvas()
    c.text(262, 32, "Tax Invoice", 12, True)
    c.text(36, 60, "Seller:", 8)
    c.text(36, 74, case.vendor[0], 11, True)
    c.text(36, 89, f"GSTIN/UIN: {case.vendor[1]}")
    c.text(330, 60, "Bill No.", 8)
    c.text(330, 74, case.invoice_number, 10, True)
    c.text(465, 60, "Dated", 8)
    c.text(465, 74, f"{invoice_date(case):%d.%m.%Y}", 10, True)
    c.text(330, 95, "Buyer's Order No.", 8)
    c.text(330, 109, case.po_number, 10, True)
    c.text(36, 128, "Buyer (Bill to):", 8)
    c.text(36, 142, case.buyer[0], 10, True)
    c.text(36, 157, f"GSTIN/UIN: {case.buyer[1]}")
    y = table(c, 200, HELDOUT_COLUMNS, case.lines)
    rows = [("Taxable Amount", indian(case.subtotal))]
    rows += [(f"Output {label}", indian(value)) for label, value in tax_rows(case)]
    if case.round_off is not None:
        rows.append(("Rounded Off", indian(case.round_off)))
    rows.append(("Total", f"INR {indian(case.total)}"))
    totals(c, y, rows, x=300)
    truth = {
        "invoice_number": case.invoice_number,
        "invoice_date": invoice_date(case).isoformat(),
        "po_number": case.po_number,
        "vendor_name": case.vendor[0],
        "vendor_gstin": case.vendor[1],
        "vendor_id": None,
        "buyer_gstin": case.buyer[1],
        "currency": "INR",
        **money_truth(case),
        "line_items": heldout_lines(case),
    }
    return c, truth


def heldout_order(case: Case) -> tuple[Canvas, dict]:
    c = Canvas()
    c.text(36, 42, case.buyer[0], 13, True)
    c.text(36, 58, f"GSTIN: {case.buyer[1]}")
    c.text(36, 90, "Purchase Order", 12, True)
    c.text(330, 90, f"P.O. No. : {case.po_number}")
    c.text(330, 106, f"Date : {case.po_date:%d.%m.%Y}")
    c.text(36, 120, "To,")
    c.text(36, 135, f"M/s {case.vendor[0]}")
    c.text(36, 150, f"GSTIN: {case.vendor[1]}")
    c.text(36, 175, "Please supply the following goods. All prices are in INR.")
    y = table(c, 215, HELDOUT_COLUMNS, case.lines)
    rows = [("Basic Value", indian(case.subtotal))]
    rows += [(label, indian(value)) for label, value in tax_rows(case)]
    if case.round_off is not None:
        rows.append(("Round off", indian(case.round_off)))
    rows.append(("Total Order Value", indian(case.total)))
    totals(c, y, rows, x=340)
    truth = {
        "po_number": case.po_number,
        "po_date": case.po_date.isoformat(),
        "vendor_name": case.vendor[0],
        "vendor_gstin": case.vendor[1],
        "vendor_id": None,
        "buyer_gstin": case.buyer[1],
        "currency": "INR",
        **money_truth(case),
        "line_items": heldout_lines(case),
    }
    return c, truth


def heldout_receipt(case: Case) -> tuple[Canvas, dict]:
    c = Canvas()
    c.text(36, 42, "Material Receipt Note", 14, True)
    c.text(36, 75, f"MRN # {case.grn_number}")
    c.text(250, 75, f"Received On: {grn_date(case):%d/%m/%y}")
    c.text(430, 75, f"PO Ref. {case.po_number}")
    c.text(36, 95, f"Supplier : {case.vendor[0]}")
    columns = [
        ("#", 36, "left", lambda i, v: str(i)),
        ("Material", 60, "left", lambda i, v: v.description),
        ("Challan Qty", 350, "right", lambda i, v: str(v.quantity + 5)),
        ("Accepted Qty", 460, "right", lambda i, v: str(v.quantity)),
        ("Units", 490, "left", lambda i, v: v.unit),
    ]
    y = table(c, 140, columns, case.lines)
    c.text(36, y + 30, "Checked By: ________      Store Keeper: ________")
    truth = {
        "grn_number": case.grn_number,
        "grn_date": grn_date(case).isoformat(),
        "po_number": case.po_number,
        "vendor_name": case.vendor[0],
        "vendor_gstin": None,
        "total_received_quantity": None,
        "line_items": [
            {**item, "item_code": None} for item in truth_lines(case.lines, priced=False, hsn=False)
        ],
    }
    return c, truth


LAYOUTS = {
    "classic": (classic_invoice, classic_order, classic_receipt),
    "boxed": (boxed_invoice, boxed_order, boxed_receipt),
    "heldout": (heldout_invoice, heldout_order, heldout_receipt),
}


def rasterise(source: Canvas, rng: random.Random) -> Canvas:
    """The page as a scanner would deliver it: an image, slightly rotated."""
    angle = rng.uniform(-0.8, 0.8)
    matrix = pymupdf.Matrix(200 / 72, 200 / 72).prerotate(angle)
    pixmap = source.page.get_pixmap(matrix=matrix, colorspace=pymupdf.csGRAY, alpha=False)
    scanned = Canvas()
    scanned.page.insert_image(scanned.page.rect, stream=pixmap.tobytes("jpg", jpg_quality=70))
    return scanned


def write(name: str, doc_type: str, layout: str, canvas: Canvas, truth: dict) -> None:
    path = SAMPLE_DIR / FOLDERS[doc_type] / f"{name}.pdf"
    canvas.save(path)
    record = {
        "file": path.relative_to(ROOT).as_posix(),
        "layout": layout,
        "document_type": doc_type,
        "data": truth,
    }
    TRUTH_DIR.mkdir(parents=True, exist_ok=True)
    (TRUTH_DIR / f"{name}_{doc_type}.json").write_text(
        json.dumps(record, indent=2) + "\n", encoding="utf-8"
    )


def main() -> None:
    types = tuple(FOLDERS)
    count = 0
    for offset, (layout, builders) in enumerate(LAYOUTS.items()):
        rng = random.Random(1000 + offset)
        for number in range(1, CASES_PER_LAYOUT + 1):
            case = make_case(number, rng)
            for doc_type, builder in zip(types, builders, strict=True):
                canvas, truth = builder(case)
                name = f"{layout}_{number:02d}"
                write(name, doc_type, layout, canvas, truth)
                count += 1
                if layout == "classic" and number <= SCANNED_CASES:
                    scan = rasterise(canvas, rng)
                    write(f"scanned_{number:02d}", doc_type, "scanned", scan, truth)
                    count += 1
    print(f"Wrote {count} documents to {SAMPLE_DIR} and their values to {TRUTH_DIR}")


if __name__ == "__main__":
    main()
