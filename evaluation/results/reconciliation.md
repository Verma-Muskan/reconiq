# Reconciliation results

Measured on 2026-12-02 with `evaluation/reconciliation_eval.py`, rules only (no language model), on synthetic documents. Machine: Windows 11, AMD64 Family 25 Model 80 Stepping 0, AuthenticAMD.

These documents and the engine were written by the same author, so the numbers show that the rules do what was intended. They do not predict accuracy on real documents.

## Part 1: the engine on known data

27 clean sets, each also reconciled once per defect below.

**Clean sets** (every one should be Matched): 27 matched
False positive rate: 0.0% (0/27).

| Defect injected | Correct reaction | Expected discrepancy type present | Wrong reaction |
|---|---|---|---|
| unit price higher on invoice | 100.0% (27/27) | 100.0% (27/27) | - |
| billed more than ordered | 100.0% (27/27) | 100.0% (27/27) | - |
| received less than billed | 100.0% (27/27) | 100.0% (27/27) | - |
| invoice total changed | 100.0% (27/27) | 100.0% (27/27) | - |
| invoice total +1.01 (just outside the 1.00 tolerance) | 100.0% (27/27) | 100.0% (27/27) | - |
| invoice total +1.00 (inside tolerance, should NOT be flagged) | 100.0% (27/27) | 100.0% (27/27) | - |
| different vendor | 100.0% (27/27) | 100.0% (27/27) | - |
| wrong PO number | 100.0% (27/27) | 100.0% (27/27) | - |
| wrong currency | 100.0% (27/27) | 100.0% (27/27) | - |
| item that was not ordered | 100.0% (27/27) | 100.0% (27/27) | - |
| invoice total missing | 100.0% (27/27) | 100.0% (27/27) | - |
| goods receipt missing | 100.0% (27/27) | 100.0% (27/27) | - |
| duplicate invoice | 100.0% (27/27) | 100.0% (27/27) | - |

Wrong reactions overall: 0.0% (0/351). A defect that should be flagged and was not is a false negative; a within-tolerance change that was flagged is a false positive.
Median engine time per reconciliation: 3.6 ms.

## Part 2: end to end on the PDFs (extraction, then the engine)

| Layout | Sets | Own documents | Invoice against another set's order and receipt | Failed to read | Median seconds per set |
|---|---|---|---|---|---|
| boxed | 8 | 8 matched | 8 mismatch | 0 | 0.06 |
| classic | 8 | 8 matched | 8 mismatch | 0 | 0.07 |
| heldout | 8 | 8 needs review | 8 mismatch | 0 | 0.06 |
