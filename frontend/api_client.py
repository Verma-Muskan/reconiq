"""Everything the interface knows about the backend. It never touches the database."""

import os
from typing import Any

import httpx2

DEFAULT_URL = "http://127.0.0.1:8000/api/v1"


class ApiError(Exception):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


def _error_message(response: httpx2.Response) -> str:
    try:
        body = response.json()
        if "error" in body:
            return body["error"]["message"]
        return "; ".join(
            f"{'.'.join(str(part) for part in item['loc'][1:])}: {item['msg']}"
            for item in body["detail"]
        )
    except (ValueError, KeyError, TypeError):
        return f"The server returned HTTP {response.status_code}."


class ApiClient:
    def __init__(self, http: httpx2.Client | None = None, prefix: str = "") -> None:
        base_url = os.environ.get("API_URL", DEFAULT_URL).rstrip("/") + "/"
        self._http = http or httpx2.Client(base_url=base_url, timeout=60)
        self._prefix = prefix

    def _send(self, method: str, path: str, **options: Any) -> httpx2.Response:
        try:
            return self._http.request(method, self._prefix + path, **options)
        except httpx2.HTTPError as error:
            raise ApiError(
                "The ReconIQ API cannot be reached. Start it with `docker compose up -d --wait`."
            ) from error

    def _call(self, method: str, path: str, **options: Any) -> Any:
        response = self._send(method, path, **options)
        if response.status_code >= 400:
            raise ApiError(_error_message(response), response.status_code)
        return response.json() if response.content else None

    # --- Batches --------------------------------------------------------------------------

    def dashboard(self) -> dict:
        return self._call("GET", "dashboard/summary")

    def list_batches(
        self, *, limit: int = 20, offset: int = 0, result_status: str | None = None
    ) -> dict:
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if result_status:
            params["result_status"] = result_status
        return self._call("GET", "batches", params=params)

    def get_batch(self, batch_id: str) -> dict:
        return self._call("GET", f"batches/{batch_id}")

    def create_batch(self, name: str, tolerances: dict[str, str]) -> dict:
        return self._call("POST", "batches", json={"name": name, "tolerances": tolerances})

    def delete_batch(self, batch_id: str) -> None:
        self._call("DELETE", f"batches/{batch_id}")

    # --- Documents ------------------------------------------------------------------------

    def documents(self, batch_id: str) -> list[dict]:
        return self._call("GET", f"batches/{batch_id}/documents")

    def upload(self, batch_id: str, files: list[tuple[str, bytes]]) -> dict:
        response = self._send(
            "POST",
            f"batches/{batch_id}/documents",
            files=[("files", (name, content)) for name, content in files],
        )
        # A 422 with a "rejected" list means every file was refused, with reasons.
        if response.status_code == 201 or (
            response.status_code == 422 and "rejected" in response.json()
        ):
            return response.json()
        raise ApiError(_error_message(response), response.status_code)

    def document(self, document_id: str) -> dict:
        return self._call("GET", f"documents/{document_id}")

    def delete_document(self, document_id: str) -> None:
        self._call("DELETE", f"documents/{document_id}")

    def set_document_type(self, document_id: str, doc_type: str) -> dict:
        return self._call("PATCH", f"documents/{document_id}", json={"doc_type": doc_type})

    def process(self, batch_id: str) -> dict:
        return self._call("POST", f"batches/{batch_id}/process")

    def status(self, batch_id: str) -> dict:
        return self._call("GET", f"batches/{batch_id}/status")

    def record(self, document_id: str) -> dict:
        return self._call("GET", f"documents/{document_id}/record")

    def correct(self, document_id: str, body: dict) -> dict:
        return self._call("PUT", f"documents/{document_id}/record", json=body)

    def page_image(
        self, document_id: str, page: int, highlight: list[float] | None = None
    ) -> bytes:
        params = {}
        if highlight:
            params["highlight"] = ",".join(f"{value:.2f}" for value in highlight)
        response = self._send("GET", f"documents/{document_id}/pages/{page}", params=params)
        if response.status_code >= 400:
            raise ApiError(_error_message(response), response.status_code)
        return response.content

    # --- Results --------------------------------------------------------------------------

    def result(self, batch_id: str) -> tuple[dict | None, str | None]:
        """The current result, or the reason there is none."""
        try:
            return self._call("GET", f"batches/{batch_id}/result"), None
        except ApiError as error:
            if error.status in (404, 409):
                return None, error.message
            raise

    def reconcile(self, batch_id: str, tolerances: dict[str, str] | None = None) -> dict:
        body = {"tolerances": tolerances} if tolerances else None
        return self._call("POST", f"batches/{batch_id}/reconcile", json=body)

    def set_line_matches(self, batch_id: str, version: int, overrides: list[dict]) -> dict:
        return self._call(
            "PUT",
            f"batches/{batch_id}/line-matches",
            json={"version": version, "overrides": overrides},
        )

    def history(self, batch_id: str) -> dict:
        return self._call("GET", f"batches/{batch_id}/history")

    def report(self, batch_id: str) -> bytes:
        response = self._send("GET", f"batches/{batch_id}/report")
        if response.status_code >= 400:
            raise ApiError(_error_message(response), response.status_code)
        return response.content

    # --- Investigation agent --------------------------------------------------------------

    def agent_status(self) -> dict:
        return self._call("GET", "agent/status")

    def agent_runs(self, batch_id: str) -> list[dict]:
        return self._call("GET", f"batches/{batch_id}/agent-runs")["runs"]

    def agent_run(self, run_id: str) -> dict:
        return self._call("GET", f"agent-runs/{run_id}")

    def investigate(self, discrepancy_id: str) -> dict:
        return self._call("POST", f"discrepancies/{discrepancy_id}/investigate")

    def decide_proposal(self, proposal_id: str, accept: bool) -> dict:
        action = "accept" if accept else "reject"
        return self._call("POST", f"agent-proposals/{proposal_id}/{action}")
