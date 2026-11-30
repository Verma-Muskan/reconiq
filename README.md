# ReconIQ

Reconciles **invoices**, **purchase orders** and **goods receipt notes (GRN)**, and explains every
discrepancy with its source. It is built for Indian business documents (INR, GST).

ReconIQ never approves invoices or starts payments. It helps a person decide.

## Status

| Phase | Scope | State |
|---|---|---|
| 1 | Setup, database, schemas, API skeleton | Done |
| 2 | Reconciliation engine | Not started |
| 3 | Upload, extraction, validation, LLM adapter | Not started |
| 4 | Extraction connected to the engine | Not started |
| 5 | Streamlit interface | Not started |
| 6 | Investigation agent | Not started |
| 7 | Excel reports, evaluation, documentation | Not started |

Today the API can create, list, read and delete reconciliation batches, report dashboard counts
and report health. It cannot upload or reconcile documents yet.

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
    domain/         business rules, independent of web and database code
    models/         SQLAlchemy tables
    repositories/   queries
    schemas/        Pydantic models
    services/       use cases and transactions
  migrations/       Alembic
  tests/
scripts/            environment checks
```
