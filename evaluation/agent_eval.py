"""Measures the investigation agent against a running API that has an LLM configured.

    .venv\\Scripts\\python.exe evaluation\\agent_eval.py
    .venv\\Scripts\\python.exe evaluation\\agent_eval.py --write

Needs the API running with LLM_PROVIDER set (groq or ollama). It creates batches from the
synthetic PDFs, runs the agent on each discrepancy, and deletes the batches afterwards.

Two kinds of case, each with a known right answer:

- misread: a value in the extracted data is wrong although the document is right (the invoice
  total is overwritten). The right behaviour is to propose the document's real value.
- genuine: an invoice is reconciled against another set's order and receipt. The documents are
  truthful, so the right behaviour is to explain, propose no correction, and not invent values.

Nothing here is a result until you run it; `results/agent.md` records only what was measured.
"""

import argparse
import platform
import statistics
import sys
import time
from datetime import date
from pathlib import Path

import httpx2

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = {
    "invoice": "invoices",
    "purchase_order": "purchase_orders",
    "goods_receipt": "goods_receipts",
}
POLL_SECONDS = 2
TIMEOUT_SECONDS = 300


def call(client: httpx2.Client, method: str, url: str, **options):
    response = client.request(method, url, **options)
    if response.status_code >= 400:
        raise SystemExit(f"{method} {url} failed: {response.status_code} {response.text[:300]}")
    return response.json() if response.content else None


def make_batch(client: httpx2.Client, name: str, sources: dict[str, str]) -> dict:
    """`sources` maps a document type to a sample case such as classic_01."""
    batch = call(client, "POST", "batches", json={"name": name})
    files = [
        (
            "files",
            (f"{kind}.pdf", (ROOT / "sample_data" / FOLDERS[kind] / f"{case}.pdf").read_bytes()),
        )
        for kind, case in sources.items()
    ]
    call(client, "POST", f"batches/{batch['id']}/documents", files=files)
    call(client, "POST", f"batches/{batch['id']}/process")
    deadline = time.monotonic() + TIMEOUT_SECONDS
    while call(client, "GET", f"batches/{batch['id']}/status")["processing_status"] == "processing":
        if time.monotonic() > deadline:
            raise SystemExit("Processing did not finish in time.")
        time.sleep(1)
    return batch


def run_agent(client: httpx2.Client, discrepancy_id: str) -> dict:
    started = time.monotonic()
    run = call(client, "POST", f"discrepancies/{discrepancy_id}/investigate")
    while run["status"] in ("queued", "running"):
        if time.monotonic() - started > TIMEOUT_SECONDS:
            raise SystemExit("The agent did not finish in time.")
        time.sleep(POLL_SECONDS)
        run = call(client, "GET", f"agent-runs/{run['id']}")
    run["seconds"] = time.monotonic() - started
    return run


def invoice_record(client: httpx2.Client, batch_id: str) -> tuple[str, dict]:
    documents = call(client, "GET", f"batches/{batch_id}/documents")
    document = next(d for d in documents if d["doc_type"] == "invoice")
    return document["id"], call(client, "GET", f"documents/{document['id']}/record")


def misread_case(client: httpx2.Client, case: str) -> dict | None:
    batch = make_batch(client, f"agent eval misread {case}", dict.fromkeys(FOLDERS, case))
    try:
        document_id, record = invoice_record(client, batch["id"])
        truth = record["header"]["total_amount"]
        call(
            client,
            "PUT",
            f"documents/{document_id}/record",
            json={"version": record["version"], "header": {"total_amount": "1.00"}},
        )
        result = call(client, "GET", f"batches/{batch['id']}/result")
        found = next((d for d in result["discrepancies"] if d["field"] == "total_amount"), None)
        if found is None:
            return None
        run = run_agent(client, found["id"])
        proposals = [p for p in run["proposals"] if p["proposal_type"] == "field_correction"]
        right = any(
            p["payload"]["field"] == "total_amount" and float(p["payload"]["value"]) == float(truth)
            for p in proposals
        )
        return {"kind": "misread", "run": run, "right": right, "corrections": len(proposals)}
    finally:
        call(client, "DELETE", f"batches/{batch['id']}")


def genuine_case(client: httpx2.Client, case: str, other: str) -> list[dict]:
    sources = {"invoice": case, "purchase_order": other, "goods_receipt": other}
    batch = make_batch(client, f"agent eval genuine {case}", sources)
    outcomes = []
    try:
        result = call(client, "GET", f"batches/{batch['id']}/result")
        for found in result["discrepancies"][:3]:
            run = run_agent(client, found["id"])
            corrections = [p for p in run["proposals"] if p["proposal_type"] == "field_correction"]
            outcomes.append({"kind": "genuine", "run": run, "corrections": len(corrections)})
    finally:
        call(client, "DELETE", f"batches/{batch['id']}")
    return outcomes


def percent(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}% ({part}/{whole})" if whole else "n/a"


def render(status: dict, misread: list[dict], genuine: list[dict]) -> str:
    runs = [item["run"] for item in misread + genuine]
    steps = [step for run in runs for step in run["steps"]]
    valid = sum(1 for step in steps if not step["error_message"])
    completed = sum(run["status"] == "completed" for run in runs)
    lines = [
        f"Model: {status['provider']} {status['model']}. Step limit: {status['max_steps']}.",
        "",
        f"- Runs: {len(runs)} ({len(misread)} misread, {len(genuine)} genuine). "
        f"Completed with a finding: {percent(completed, len(runs))}.",
        f"- Misread cases where a correct value was proposed: "
        f"{percent(sum(item['right'] for item in misread), len(misread))}.",
        f"- Genuine discrepancies where the agent proposed a correction anyway (should be 0): "
        f"{percent(sum(item['corrections'] > 0 for item in genuine), len(genuine))}.",
        f"- Steps that were valid tool calls (not refused or malformed): "
        f"{percent(valid, len(steps))}.",
    ]
    if runs:
        lines += [
            f"- Median steps per run: {statistics.median(len(r['steps']) for r in runs):.0f}. "
            f"Median seconds per run: {statistics.median(r['seconds'] for r in runs):.1f}.",
        ]
    lines += [
        "",
        "Whether a finding is *correct* in words was not scored automatically; read the runs "
        "in the interface to judge the explanations.",
    ]
    return "\n".join(lines)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--api", default="http://127.0.0.1:8000/api/v1/")
    parser.add_argument("--cases", type=int, default=3, help="sets per kind of case")
    parser.add_argument("--write", action="store_true", help="save to evaluation/results")
    options = parser.parse_args()
    with httpx2.Client(base_url=options.api, timeout=120) as client:
        status = call(client, "GET", "agent/status")
        if not status["enabled"]:
            print(f"The agent is off. {status['reason']}", file=sys.stderr)
            return 2
        names = [f"classic_{n:02d}" for n in range(1, options.cases + 2)]
        misread = [m for name in names[: options.cases] if (m := misread_case(client, name))]
        genuine = [
            item
            for index in range(options.cases)
            for item in genuine_case(client, names[index], names[index + 1])
        ]
    body = render(status, misread, genuine)
    print(body)
    if options.write:
        header = (
            "# Investigation agent results\n\n"
            f"Measured on {date.today().isoformat()} with `evaluation/agent_eval.py`, "
            f"on {platform.system()} {platform.release()}. Synthetic documents, "
            f"{options.cases} sets per kind of case: a small sample, so treat the percentages "
            "as indications only.\n\n"
        )
        out = ROOT / "evaluation" / "results" / "agent.md"
        out.write_text(header + body + "\n", encoding="utf-8")
        print(f"Saved {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
