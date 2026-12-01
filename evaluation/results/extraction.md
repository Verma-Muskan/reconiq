# Extraction results

Measured on 2026-12-01 on synthetic documents from `generate_data.py`, with rules only (no language model).

`classic` and `boxed` were used to develop the rules, so their scores show only that the rules handle them. `heldout` was not used for tuning, though the same author wrote it. `scanned` is `classic` rendered as images and read with OCR. Real documents will score lower.

Machine: Windows 11, AMD64 Family 25 Model 80 Stepping 0, AuthenticAMD. OCR models: PP-OCRv5_mobile_det, en_PP-OCRv5_mobile_rec.

| Layout | Documents | Classification | Header fields | Invented values | Line recall | Line precision | Median seconds |
|---|---|---|---|---|---|---|---|
| classic | 24 | 100.0% (24/24) | 100.0% (220/220) | 0/60 | 100.0% (84/84) | 100.0% (84/84) | 0.04 |
| boxed | 24 | 100.0% (24/24) | 100.0% (212/212) | 0/68 | 100.0% (84/84) | 100.0% (84/84) | 0.04 |
| heldout | 24 | 100.0% (24/24) | 81.4% (166/204) | 0/76 | 100.0% (102/102) | 100.0% (102/102) | 0.05 |
| scanned | 9 | 100.0% (9/9) | 100.0% (81/81) | 0/24 | 92.9% (39/42) | 92.9% (39/42) | 28.59 |

A line counts as correct only if all of its fields are correct.

**heldout errors** (count of documents or lines):
- purchase_order.vendor_name: 8
- purchase_order.vendor_gstin: 8
- purchase_order.subtotal: 8
- invoice.cgst: 6
- invoice.sgst: 6
- invoice.igst: 2

**scanned errors** (count of documents or lines):
- goods_receipt.line: 1
- invoice.line: 1
- purchase_order.line: 1

