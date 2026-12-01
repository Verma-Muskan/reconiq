"""Walk through the whole flow against a running API, using synthetic documents.

.venv\\Scripts\\python.exe scripts\\demo.py
.venv\\Scripts\\python.exe scripts\\demo.py --keep   (leave the batches in place)
"""

import argparse
import sys
import time
from pathlib import Path

import httpx2

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ["invoices", "purchase_orders", "goods_receipts"]


def call(client: httpx2.Client, method: str, url: str, **options):
    response = client.request(method, url, **options)
    if response.status_code >= 400:
        raise SystemExit(f"{method} {url} failed: {response.status_code} {response.text}")
    return response.json() if response.content else None


def create_batch(client: httpx2.Client, name: str, suffix: bytes = b"") -> dict:
    batch = call(client, "POST", "batches", json={"name": name})
    files = [
        (
            "files",
            (f"{folder}.pdf", (ROOT / "sample_data" / folder / "classic_01.pdf").read_bytes()
             + suffix),
        )
        for folder in SAMPLES
    ]  # fmt: skip
    call(client, "POST", f"batches/{batch['id']}/documents", files=files)
    call(client, "POST", f"batches/{batch['id']}/process")
    deadline = time.monotonic() + 300
    while True:
        state = call(client, "GET", f"batches/{batch['id']}/status")
        if state["processing_status"] != "processing":
            break
        if time.monotonic() > deadline:
            raise SystemExit("Processing did not finish in time.")
        time.sleep(1)
    batch["documents"] = {item["doc_type"]: item["id"] for item in state["documents"]}
    return batch


def show(client: httpx2.Client, batch: dict) -> None:
    result = call(client, "GET", f"batches/{batch['id']}/result")
    status = result["status"].replace("_", " ").upper()
    print(f"   {batch['reference']}  run {result['run_no']}  ->  {status}")
    for item in result["discrepancies"]:
        line = f" [{item['line_key']}]" if item["line_key"] else ""
        print(f"     - {item['severity'].upper()} {item['type']}{line}: {item['description']}")
        if item["expected_value"] or item["actual_value"]:
            print(f"       expected {item['expected_value']}, actual {item['actual_value']}")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://127.0.0.1:8000/api/v1/")
    parser.add_argument("--keep", action="store_true", help="do not delete the demo batches")
    options = parser.parse_args()

    created = []
    with httpx2.Client(base_url=options.url, timeout=60) as client:
        try:
            call(client, "GET", "health")
        except httpx2.HTTPError:
            print("The API is not running. Start it with: docker compose up -d --wait")
            return 1

        print("1. Upload an invoice, purchase order and goods receipt that agree")
        first = create_batch(client, "Demo: first submission")
        created.append(first)
        show(client, first)

        print("\n2. Correct the invoice: raise the first unit price by 18%")
        url = f"documents/{first['documents']['invoice']}/record"
        record = call(client, "GET", url)
        lines = record["line_items"]
        original = [dict(line) for line in lines]
        lines[0]["unit_price"] = f"{float(lines[0]['unit_price']) * 1.18:.2f}"
        record = call(client, "PUT", url, json={"version": record["version"], "line_items": lines})
        show(client, first)

        print("\n3. Put the original price back")
        call(client, "PUT", url, json={"version": record["version"], "line_items": original})
        show(client, first)

        print("\n4. Submit the same invoice again in a new batch")
        second = create_batch(client, "Demo: second submission", b"\n% second copy")
        created.append(second)
        show(client, second)

        if options.keep:
            print("\nThe two demo batches were kept.")
        else:
            for batch in reversed(created):
                call(client, "DELETE", f"batches/{batch['id']}")
            print("\nDemo batches deleted. Use --keep to leave them in place.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
