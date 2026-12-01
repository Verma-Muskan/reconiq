# ReconIQ

Reconciles **invoices**, **purchase orders** and **goods receipt notes (GRN)**, and explains every
discrepancy with its source. It is built for Indian business documents (INR, GST).

ReconIQ never approves invoices or starts payments. It helps a person decide.

## Status

| Phase | Scope | State |
|---|---|---|
| 1 | Setup, database, schemas, API skeleton | Done |
| 2 | Reconciliation engine | Done |
| 3 | Upload, extraction, validation, LLM adapter | Not started |
| 4 | Extraction connected to the engine | Not started |
| 5 | Streamlit interface | Not started |
| 6 | Investigation agent | Not started |
| 7 | Excel reports, evaluation, documentation | Not started |

Today the API can create, list, read and delete reconciliation batches, report dashboard counts
and report health. The reconciliation engine works on structured JSON, but is **not yet connected
to the API**, and documents cannot be uploaded.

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

A missing value never counts as a match, even when it is missing on both sides.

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

## Quick start with Docker

```powershell
docker compose up --build -d --wait
```

- API documentation: <http://127.0.0.1:8000/docs>
- Health: <http://127.0.0.1:8000/api/v1/health>

Stop with `docker compose down`. Adding `-v` also **deletes the database and stored documents**.

There is no authentication. Ports are bound to localhost; do not expose them to a network.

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

## OCR (optional, for scanned documents)

OCR is installed in its own environment because it is large:

```powershell
py -3.12 -m venv .venv-ocr
.venv-ocr\Scripts\python.exe -m pip install -r backend\requirements-ocr.txt
.venv-ocr\Scripts\python.exe scripts\check_ocr.py
```

The first run downloads model files into `models_cache/`.

## Layout

```
backend/
  app/
    api/            HTTP routes
    core/           configuration, database, logging, errors
    domain/         reconciliation engine, independent of web and database code
    models/         SQLAlchemy tables
    repositories/   queries
    schemas/        Pydantic models
    services/       use cases and transactions
  migrations/       Alembic
  tests/
sample_data/        synthetic reconciliation scenarios
scripts/            environment checks and the JSON reconciliation command
```
