import pytest
from pydantic import ValidationError

from app.core.config import LLMProvider, Settings


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LLM_PROVIDER", "LLM_MODEL", "LLM_BASE_URL", "LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)


def make_settings(**values: object) -> Settings:
    return Settings(_env_file=None, **values)


def test_llm_is_off_and_currency_is_inr_by_default() -> None:
    settings = make_settings()
    assert settings.llm_provider is LLMProvider.NONE
    assert settings.llm_model is None
    assert settings.default_currency == "INR"


@pytest.mark.parametrize(
    ("provider", "url_part", "model"),
    [
        ("groq", "api.groq.com", "openai/gpt-oss-20b"),
        ("ollama", "127.0.0.1:11434", "qwen3.5:4b-q4_K_M"),
    ],
)
def test_provider_defaults(provider: str, url_part: str, model: str) -> None:
    settings = make_settings(llm_provider=provider)
    assert url_part in str(settings.llm_base_url)
    assert settings.llm_model == model


def test_explicit_model_wins_over_default() -> None:
    settings = make_settings(llm_provider="groq", llm_model="openai/gpt-oss-120b")
    assert settings.llm_model == "openai/gpt-oss-120b"


def test_api_key_is_not_shown_in_repr() -> None:
    settings = make_settings(llm_provider="groq", llm_api_key="secret-value")
    assert "secret-value" not in repr(settings)


def test_unknown_provider_is_rejected() -> None:
    with pytest.raises(ValidationError):
        make_settings(llm_provider="something-else")
