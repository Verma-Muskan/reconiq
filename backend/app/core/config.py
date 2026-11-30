"""Application settings, read from environment variables and the project `.env` file."""

from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class LLMProvider(StrEnum):
    NONE = "none"
    GROQ = "groq"
    OLLAMA = "ollama"


# Both providers expose an OpenAI-compatible API.
LLM_DEFAULTS: dict[LLMProvider, tuple[str, str]] = {
    LLMProvider.GROQ: ("https://api.groq.com/openai/v1", "openai/gpt-oss-20b"),
    LLMProvider.OLLAMA: ("http://127.0.0.1:11434/v1", "qwen3.5:4b-q4_K_M"),
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    # 127.0.0.1, not localhost: the latter can stall for minutes on IPv6 (::1) under Windows.
    database_url: str = "postgresql+psycopg://reconiq:reconiq_local@127.0.0.1:5434/reconiq"
    log_level: str = "INFO"

    storage_dir: Path = PROJECT_ROOT / "storage"
    max_upload_mb: int = Field(default=20, gt=0)
    max_pages_per_document: int = Field(default=30, gt=0)

    default_currency: str = Field(default="INR", min_length=3, max_length=3)

    llm_provider: LLMProvider = LLMProvider.NONE
    llm_model: str | None = None
    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    llm_timeout_seconds: float = Field(default=120, gt=0)
    agent_max_steps: int = Field(default=6, ge=1, le=20)

    @model_validator(mode="after")
    def apply_llm_defaults(self) -> "Settings":
        if self.llm_provider is LLMProvider.NONE:
            return self
        base_url, model = LLM_DEFAULTS[self.llm_provider]
        self.llm_base_url = self.llm_base_url or base_url
        self.llm_model = self.llm_model or model
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
