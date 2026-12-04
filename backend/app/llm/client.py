"""A client for OpenAI-compatible chat APIs, which both Groq and Ollama provide."""

import json
import logging
import time
from collections.abc import Callable
from typing import Any, Protocol

import httpx2

from app.core.config import LLMProvider, Settings

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
MAX_WAIT_SECONDS = 30.0


class LLMError(Exception):
    """The model could not give a usable answer. Callers carry on without it."""


class LLMClient(Protocol):
    provider: str
    model: str

    def complete_json(
        self, *, system: str, user: str, schema_name: str, schema: dict[str, Any]
    ) -> dict[str, Any]: ...


def _error_code(response: httpx2.Response) -> str | None:
    """The short error code of the service, never its message, which can echo document text."""
    try:
        code = response.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return None
    return code if isinstance(code, str) and len(code) <= 60 else None


def _unusable_generation(response: httpx2.Response) -> bool:
    """Groq answers 400 when the model produced a malformed or tool-style reply. A second try
    usually works, because the model is not deterministic even at temperature 0."""
    return response.status_code == 400 and _error_code(response) in (
        "tool_use_failed",
        "json_validate_failed",
        "output_parse_failed",
    )


class OpenAICompatibleClient:
    def __init__(
        self,
        *,
        provider: str,
        base_url: str,
        model: str,
        api_key: str | None = None,
        timeout: float = 120,
        reasoning_effort: str | None = None,
        transport: httpx2.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.provider = provider
        self.model = model
        self._reasoning_effort = reasoning_effort
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx2.Client(
            base_url=base_url.rstrip("/") + "/",
            headers=headers,
            timeout=timeout,
            transport=transport,
        )
        self._sleep = sleep

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        """Retries rate limits and server errors, which free tiers return often."""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                response = self._http.post("chat/completions", json=body)
            except httpx2.HTTPError as error:
                raise LLMError(f"Request failed: {type(error).__name__}") from error
            if response.status_code == 200:
                try:
                    return response.json()["choices"][0]["message"]
                except (ValueError, KeyError, IndexError, TypeError) as error:
                    raise LLMError("The response had an unexpected shape.") from error
            retryable = (
                response.status_code == 429
                or response.status_code >= 500
                or _unusable_generation(response)
            )
            if not retryable or attempt == MAX_ATTEMPTS:
                # The body is not logged: it can echo document text.
                code = _error_code(response)
                detail = f" ({code})" if code else ""
                raise LLMError(f"The service returned HTTP {response.status_code}{detail}.")
            try:
                wait = float(response.headers.get("retry-after", ""))
            except ValueError:
                wait = 2.0**attempt
            if wait > MAX_WAIT_SECONDS:
                raise LLMError("The service rate limit will not clear soon.")
            logger.info("LLM returned %s; retrying in %.0fs", response.status_code, wait)
            self._sleep(wait)
        raise LLMError("No response.")

    def complete_json(
        self, *, system: str, user: str, schema_name: str, schema: dict[str, Any]
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "strict": True, "schema": schema},
            },
        }
        if self._reasoning_effort:
            body["reasoning_effort"] = self._reasoning_effort
        message = self._post(body)
        try:
            data = json.loads(message["content"])
        except (KeyError, TypeError, ValueError) as error:
            raise LLMError("The model did not return JSON.") from error
        if not isinstance(data, dict):
            raise LLMError("The model did not return a JSON object.")
        return data


def build_llm_client(settings: Settings) -> LLMClient | None:
    if settings.llm_provider is LLMProvider.NONE:
        return None
    key = settings.llm_api_key.get_secret_value() if settings.llm_api_key else None
    if settings.llm_provider is LLMProvider.GROQ and not key:
        logger.warning("LLM_PROVIDER is groq but LLM_API_KEY is empty; the LLM is disabled")
        return None
    return OpenAICompatibleClient(
        provider=settings.llm_provider.value,
        base_url=str(settings.llm_base_url),
        model=str(settings.llm_model),
        api_key=key,
        timeout=settings.llm_timeout_seconds,
        # Without this, gpt-oss on Groq often writes its reasoning instead of the JSON.
        reasoning_effort="low" if "gpt-oss" in str(settings.llm_model) else None,
    )
