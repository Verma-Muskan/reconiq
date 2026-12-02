"""Smoke test for the configured LLM: structured output and tool calling.

Uses a made-up sentence only. Reads LLM_PROVIDER, LLM_MODEL and LLM_API_KEY from .env.

    .venv\\Scripts\\python.exe scripts\\check_llm.py
"""

import json
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import httpx2  # noqa: E402

from app.agent.runner import ACTION_SCHEMA, SYSTEM, TOOL_HELP, Action  # noqa: E402
from app.core.config import LLMProvider, Settings  # noqa: E402

SAMPLE = "Invoice INV-77 from Sharma Traders. Grand total Rs. 11,800.00."

INVOICE_SCHEMA = {
    "type": "object",
    "properties": {
        "invoice_number": {"type": "string"},
        "vendor_name": {"type": "string"},
        "total_amount": {"type": "string", "description": "Digits and decimal point only"},
    },
    "required": ["invoice_number", "vendor_name", "total_amount"],
    "additionalProperties": False,
}

CALCULATE_TOOL = {
    "type": "function",
    "function": {
        "name": "calculate",
        "description": "Evaluate an arithmetic expression exactly.",
        "parameters": {
            "type": "object",
            "properties": {"expression": {"type": "string"}},
            "required": ["expression"],
            "additionalProperties": False,
        },
    },
}


def chat(client: httpx2.Client, body: dict[str, Any]) -> dict[str, Any]:
    response = client.post("chat/completions", json=body)
    if response.status_code != 200:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:400]}")
    return response.json()["choices"][0]["message"]


def check_structured_output(client: httpx2.Client, model: str) -> str:
    message = chat(
        client,
        {
            "model": model,
            "messages": [{"role": "user", "content": f"Extract the fields.\n\n{SAMPLE}"}],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "invoice", "strict": True, "schema": INVOICE_SCHEMA},
            },
        },
    )
    data = json.loads(message["content"])
    if data["invoice_number"] != "INV-77":
        raise RuntimeError(f"Unexpected values: {data}")
    return str(data)


def check_tool_call(client: httpx2.Client, model: str) -> str:
    message = chat(
        client,
        {
            "model": model,
            "messages": [
                {"role": "user", "content": "Use the calculate tool to work out 1180 / 1000."}
            ],
            "tools": [CALCULATE_TOOL],
        },
    )
    calls = message.get("tool_calls") or []
    if not calls or calls[0]["function"]["name"] != "calculate":
        raise RuntimeError(f"No tool call. Reply: {message.get('content')!r}")
    arguments = json.loads(calls[0]["function"]["arguments"])
    return f"calculate({arguments['expression']!r})"


def check_agent_step(client: httpx2.Client, model: str) -> str:
    """The exact request the investigation agent sends, with a made-up case."""
    user = (
        "Discrepancy\n- description: Invoice total differs from the purchase order.\n\n"
        "Documents in this batch\n- id 1: invoice (a.pdf)\n\n"
        f"{TOOL_HELP}\n\nWhat has happened so far\nNo steps yet.\n\nStep 1 of at most 6. "
        "First, read the extracted data of the invoice."
    )
    message = chat(
        client,
        {
            "model": model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": user},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "agent_step", "strict": True, "schema": ACTION_SCHEMA},
            },
        },
    )
    action = Action.model_validate(json.loads(message["content"]))
    return f"{action.tool} {action.arguments()}"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    settings = Settings()
    if settings.llm_provider is LLMProvider.NONE:
        print("LLM_PROVIDER is 'none'. Set it to 'groq' or 'ollama' in .env to run this check.")
        return 2
    headers = {}
    if settings.llm_api_key:
        headers["Authorization"] = f"Bearer {settings.llm_api_key.get_secret_value()}"
    elif settings.llm_provider is LLMProvider.GROQ:
        print("LLM_API_KEY is empty. Add your Groq key to .env.")
        return 2

    model = str(settings.llm_model)
    print(f"Provider: {settings.llm_provider}  Model: {model}")
    failures = 0
    base_url = str(settings.llm_base_url).rstrip("/") + "/"
    with httpx2.Client(
        base_url=base_url, headers=headers, timeout=settings.llm_timeout_seconds
    ) as client:
        for name, check in (
            ("structured output", check_structured_output),
            ("tool calling", check_tool_call),
            ("agent step", check_agent_step),
        ):
            start = time.perf_counter()
            try:
                detail = check(client, model)
                outcome = "PASS"
            except (httpx2.HTTPError, RuntimeError, KeyError, TypeError, ValueError) as error:
                detail = f"{type(error).__name__}: {error}"
                outcome = "FAIL"
                failures += 1
            print(f"{outcome} {name} ({time.perf_counter() - start:.1f}s): {detail}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
