# ReconIQ

Reconciles **invoices**, **purchase orders** and **goods receipt notes (GRN)**, and explains every
discrepancy with its source. It is built for Indian business documents (INR, GST).

ReconIQ never approves invoices or starts payments. It helps a person decide.

## Status

| Phase | Scope | State |
|---|---|---|
| 1 | Setup, database, schemas, API skeleton | Done |
| 2 | Reconciliation engine | Done |
| 3 | Upload, extraction, validation, LLM adapter | Done |
| 4 | Extraction connected to the engine | Done |
| 5 | Streamlit interface | Done |
| 6 | Investigation agent | Done (tested with a scripted model; see the agent section) |
| 7 | Excel reports, evaluation, documentation | Done |

The whole workflow works in the browser: upload documents, extract them, reconcile, correct
values, recalculate and detect duplicate invoices. With an LLM configured, a discrepancy can
also be investigated by the agent, and any result can be downloaded as an Excel workbook.

ReconIQ only helps a person decide. It never approves an invoice or starts a payment.

## Run it

```powershell
docker compose up --build -d --wait
```

Open <http://127.0.0.1:8501>. To try it, create a batch under **New reconciliation** and add one
file each from [sample_data/invoices](sample_data/invoices),
[sample_data/purchase_orders](sample_data/purchase_orders) and
[sample_data/goods_receipts](sample_data/goods_receipts), using the same file name for all three
(for example `classic_01.pdf`) so that they belong to one purchase.

| Page | What you do there |
|---|---|
| Dashboard | See counts from the database, filter batches, follow recent activity |
| New reconciliation | Create a batch, add and remove files, set a document type, start processing |
| Processing | Watch each document pass through the five stages; retry failures |
| Review and compare | Compare the documents side by side; correct values next to the source page |
| Results | Status, discrepancies with highlighted sources, line pairing, tolerances, history |

Dates are entered as DD/MM/YYYY and amounts may use Indian grouping (`1,20,950.00`).

The API is documented at <http://127.0.0.1:8000/docs>. Stop with `docker compose down`; adding
`-v` also **deletes the database and stored documents**.

There is no authentication. Ports are bound to localhost; do not expose them to a network.

## See the whole flow from the command line

With the API running, this uploads synthetic documents, corrects a value, recalculates and
submits a duplicate, then deletes what it created:

```powershell
.venv\Scripts\python.exe scripts\demo.py
```

## Reconcile, correct and review

| Request | Purpose |
|---|---|
| `GET /batches/{id}/result` | Status, discrepancies, checks and line comparison |
| `PUT /documents/{id}/record` | Correct values; the result is recalculated |
| `PUT /batches/{id}/line-matches` | Pair or unpair line items by hand |
| `POST /batches/{id}/reconcile` | Recalculate, optionally with new tolerances |
| `GET /batches/{id}/history` | Earlier results and every change |
| `GET /batches/{id}/report` | The current result as an Excel workbook |

To correct a value, send the `version` from the record and only what changes. Send amounts as
text so that no precision is lost:

```json
{ "version": 1, "header": { "total_amount": "120950.00" } }
```

`line_items`, when sent, replaces the whole list. Keep each line's `line_no`.

How results stay trustworthy:

- A result is **withdrawn** as soon as documents are added or retyped, and recalculated after
  corrections and removals. Every run is kept in the history.
- No result is produced while a document is unprocessed or failed, or when a batch holds two
  invoices or two purchase orders.
- What was originally extracted is never overwritten. Corrected values are marked as manual.
- A duplicate invoice is flagged on the **later** upload, and related batches are rechecked when
  an earlier invoice is corrected or removed.

## Upload and extract

With the API running, open <http://127.0.0.1:8000/docs> and:

1. `POST /batches` to create a batch.
2. `POST /batches/{id}/documents` to upload files, for example one each from
   [sample_data/invoices](sample_data/invoices),
   [sample_data/purchase_orders](sample_data/purchase_orders) and
   [sample_data/goods_receipts](sample_data/goods_receipts).
3. `POST /batches/{id}/process`, then `GET /batches/{id}/status` until it is no longer
   `processing`.
4. `GET /documents/{id}/record` to see values, evidence and validation issues.

If a type cannot be determined, set it with `PATCH /documents/{id}` and process again.

### How extraction works

1. Text and word positions come from the PDF text layer. Pages without one go to OCR.
2. The title and labels decide the document type.
3. Header values are found by their labels, line items by table column headings.
4. If an LLM is configured, it is asked only for what the rules missed. A value it returns is
   used **only if it appears in the document**, and is labelled for confirmation.
5. Validation lists missing or invalid values.

Nothing is guessed: an unreadable number stays empty and is reported. Numeric dates are read as
DD/MM/YYYY.

**Limits:** unfamiliar labels or table layouts are often missed (see the held-out score below),
one file must hold one document, and handwriting is not supported.

### Measured accuracy

Results on synthetic documents are in
[evaluation/results/extraction.md](evaluation/results/extraction.md). They overstate what to
expect from real documents. To reproduce:

```powershell
.venv\Scripts\python.exe evaluation\generate_data.py
.venv\Scripts\python.exe evaluation\metrics.py --write
```

### Measured reconciliation

[evaluation/results/reconciliation.md](evaluation/results/reconciliation.md) injects defects
(wrong price, quantity, total, vendor, PO number, currency, a missing receipt, a duplicate, an
unordered item, a change just inside and just outside the tolerance) into the 27 synthetic
sets, and also reconciles the generated PDFs end to end. On the day it was measured: 0 of 27
clean sets were wrongly flagged, and all 351 reactions were as expected. Read that with care:
the defects are blunt, the author of the documents also wrote the engine, and the `heldout`
layout comes out as *Needs review* because extraction misses some fields there. The report lists
what is not covered.

```powershell
.venv\Scripts\python.exe evaluation\reconciliation_eval.py --write
.venv\Scripts\python.exe evaluation\agent_eval.py --write   # needs an LLM; see results/agent.md
```

Agent accuracy was measured once, with a poor result: 0 of 8 runs finished (see the agent section).

## Excel report

The **Reports** page (or `GET /batches/{id}/report`) produces a workbook with four sheets:
*Summary* (result, check counts, tolerances, documents), *Document comparison* (every header
field side by side with its check), *Discrepancies* (expected and actual values, sources and the
suggested action) and *Line items* (ordered, billed and received per item).

It is built from the stored result, so it matches what the screen shows. Amounts are numbers
with Indian digit grouping; text read from documents is always written as plain text, so a value
such as `=HYPERLINK(...)` in a document appears as text and is never evaluated. Preparing a
report is recorded in the activity log.

## Try the reconciliation engine

No database, Docker or LLM is needed:

```powershell
.venv\Scripts\python.exe scripts\reconcile_json.py sample_data\scenarios\02_unit_price_mismatch.json
.venv\Scripts\python.exe scripts\reconcile_json.py sample_data\scenarios\*.json
```

Add `--checks` to see every rule that ran. The files in
[sample_data/scenarios](sample_data/scenarios) are synthetic, with hand-specified expected
results that the tests verify.

## How reconciliation works

All rules are deterministic Python using `Decimal`; no language model takes part.

**Overall status**, first match wins:

1. **Mismatch** - at least one confirmed conflict
2. **Missing document** - no invoice, purchase order or goods receipt
3. **Needs review** - something is uncertain or missing
4. **Matched** - every required check passed

A missing value never counts as a match, even when it is missing on both sides. It is reported as
a missing field, not as a mismatch.

**Line pairing**, in order: manual pairing, item code, identical description, similar
description. The last always needs review, and items whose sizes differ (M8 and M10) are never
paired by description. Lines for one item are summed, so split deliveries work.

| Check | Mismatch | Needs review |
|---|---|---|
| Vendor (GSTIN, then vendor ID, then name) | Different identifier or clearly different name | Similar name |
| PO number | Different | Missing |
| Currency | Different | Assumed value conflicts with a stated one |
| Quantity: billed vs ordered, billed vs received | Higher | Lower (partial) |
| Quantity: received vs ordered | Higher | Lower (partial) |
| Unit price | Outside tolerance | Missing, different unit, or several prices |
| Totals: invoice vs PO | Higher | Lower, or PO tax basis unknown |
| Arithmetic and GST breakdown | Does not add up | A component is missing |
| Lines | Billed or received but not ordered | Ordered but not billed or received |
| Duplicate invoice | Same vendor and number, or identical file | Same vendor, date and amount |

**Default tolerances:** totals ±1.00, unit price ±0.01, quantity 0. Each also accepts a
percentage; the larger limit applies.

**Assumptions**, shown in the result rather than blocking it: INR when no currency is stated, and
the same unit when only one document states it.

**Not covered:** several invoices against one PO (cumulative over-billing is not detected),
discounts, freight and other charges as separate fields, credit notes, unit conversion, whether a
GST rate is correct for an HSN code, and the GSTIN check digit (only the format is checked).

## Local development

Needs Python 3.12 and Docker.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend\requirements-dev.txt
Copy-Item .env.example .env
docker compose up -d --wait db

Set-Location backend
..\.venv\Scripts\alembic.exe upgrade head
..\.venv\Scripts\uvicorn.exe app.main:app --reload
```

Then, in a second terminal, the web interface:

```powershell
Set-Location frontend
..\.venv\Scripts\streamlit.exe run app.py
```

If the Docker stack is running, stop its `api` and `web` services first
(`docker compose stop api web`), because they use the same ports.

PostgreSQL is published on port **5434** so it does not clash with other installations.
Use `127.0.0.1` rather than `localhost` in connection URLs: on some Windows machines
`localhost` stalls for minutes on IPv6.

## Tests

From the project root:

```powershell
.venv\Scripts\python.exe -m pytest
.venv\Scripts\ruff.exe check .
```

Integration tests use a separate `reconiq_test` database on the same server and empty its tables.
They are **skipped** if PostgreSQL is unreachable; set `$env:REQUIRE_DATABASE = "1"` to fail
instead.

## LLM (optional)

Set in `.env`:

| `LLM_PROVIDER` | Needs | Default model |
|---|---|---|
| `none` (default) | Nothing | - |
| `groq` | Free API key from <https://console.groq.com> | `openai/gpt-oss-20b` |
| `ollama` | [Ollama](https://ollama.com) and `ollama pull qwen3.5:4b-q4_K_M` | `qwen3.5:4b-q4_K_M` |

With `groq`, text from your documents is sent to an external service. Use `ollama` for documents
that must stay on your machine.

Check the configured provider: `.venv\Scripts\python.exe scripts\check_llm.py`

## Investigation agent (optional)

On the Results page, each discrepancy has an **Investigate** button when `LLM_PROVIDER` is set.
It starts a bounded loop (plain Python, at most `AGENT_MAX_STEPS` = 6 steps) in which the model
picks one tool per step: read the extracted data, search a document's text, read a page, calculate
(exact `Decimal` arithmetic, so the model never does sums), find related batches, propose a
correction, or draft a message to the vendor. Every step is stored and shown.

What it can and cannot do:

- It **cannot change anything**. A correction takes effect only when you press *Apply
  correction*, which goes through the same path as a manual edit (version check, audit log,
  recalculation). A proposal goes stale if the document changed after it was made.
- A proposed value is accepted only if it **appears in the document text**; otherwise the step
  is refused and the refusal is shown. The agent explains genuine discrepancies (for example
  over-billing) and drafts a vendor message instead of "fixing" them.
- Document text and tool results are passed to the model as data with an instruction not to
  follow anything written in them. That reduces, but cannot eliminate, prompt-injection risk;
  the real protection is that the agent has no tool that writes.
- With `LLM_PROVIDER=none` the button is replaced by a note and nothing else changes. If a run
  fails (rate limit, no conclusion within the step limit) it is marked failed with the reason.

`scripts/check_llm.py` sends the agent's exact request shape to your provider.

**Tested so far:** the loop, the tools and the accept/reject flow are covered by automated tests
that use a *scripted* model, against the real API and database. Against a real model it is **not
reliable yet**: with Groq `openai/gpt-oss-20b` (free tier) 0 of 8 evaluation runs finished with a
finding, because the model often replies in its own function-call format and the API rejects it
(see [evaluation/results/agent.md](evaluation/results/agent.md)). Failed runs change nothing.
Native function calling, a larger model or Ollama have not been tried.

## OCR (optional, for scanned documents)

OCR is a separate, large install:

```powershell
.venv\Scripts\python.exe -m pip install -r backend\requirements-ocr.txt
.venv\Scripts\python.exe scripts\check_ocr.py
```

The first run downloads model files into `models_cache/`. Without OCR, scanned files fail with a
message saying so; digital PDFs are unaffected. On a laptop CPU expect tens of seconds per
scanned page.

The Docker image does **not** include OCR by default. Either run the API locally, or set
`INSTALL_OCR=true` in `.env` and run `docker compose build api` (large download; this option
has not been built or tested). Models are kept in the `models` volume.

## Layout

```
backend/
  app/
    api/            HTTP routes
    core/           configuration, database, logging, errors
    domain/         reconciliation engine, independent of web and database code
    extraction/     PDF text, OCR, classification, field and table rules
    llm/            optional language model client
    models/         SQLAlchemy tables
    repositories/   queries
    schemas/        Pydantic models
    services/       use cases and transactions
  migrations/       Alembic
  tests/
frontend/           Streamlit interface; talks only to the API
sample_data/        synthetic documents and reconciliation scenarios
evaluation/         data generator, known values, extraction, reconciliation and agent evaluation
scripts/            environment checks and the JSON reconciliation command
```

## Licensing note

PDF reading uses [PyMuPDF](https://pymupdf.readthedocs.io/), which is licensed under the
AGPL-3.0 or a commercial licence. Check those terms before distributing or hosting this software.
