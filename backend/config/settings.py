"""Application settings from environment variables (or a local .env file).

Secrets are never given defaults here. LLM API keys are injected by the
deployment environment (or a secrets manager), not committed.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg:///cxpilot?host=/var/run/postgresql"
    cxpilot_env: str = "development"  # "demo" = public site without a login: the web app then refuses private data
    # Shared secret for the HTTP API (header X-API-Key). Unset = no auth, for local development only.
    cxpilot_api_key: str | None = None

    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dim: int = 384
    embedding_batch_size: int = 32  # measured fastest on CPU

    # Translate reviews in Hindi, or Hindi mixed with English, so their complaints are counted too. Runs on this computer:
    # a 1.9 GB download once and about 2.2 GB more memory.
    translate_hindi: bool = False

    # LLM provider: "anthropic" (Claude API, needs a Claude API key), "openrouter" (any
    # OpenAI-compatible endpoint), or "auto" = anthropic when a Claude API key is set.
    llm_provider: str = "auto"
    # Claude Code cloud sessions reserve ANTHROPIC_API_KEY for their own login and do not pass
    # it to commands, so CXPILOT_ANTHROPIC_API_KEY is accepted too (checked first).
    anthropic_api_key: str | None = Field(
        default=None, validation_alias=AliasChoices("CXPILOT_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY")
    )
    anthropic_model: str = "claude-haiku-5-5"

    # OpenAI-compatible endpoint (OpenRouter by default). In the cloud environment the
    # key is injected by the network proxy, so LLM_API_KEY can stay unset.
    llm_base_url: str = "https://openrouter.ai/api/v1"
    llm_model: str = "anthropic/claude-haiku-5.5"
    llm_api_key: str | None = None
    # False on public demo deployments without an LLM key: stored investigations stay readable,
    # starting new ones returns 503 instead of failing (or spending someone's credits).
    llm_enabled: bool = True

    @property
    def resolved_llm_provider(self) -> str:
        if self.llm_provider != "auto":
            return self.llm_provider
        return "anthropic" if self.anthropic_api_key else "openrouter"

    @property
    def default_llm_model(self) -> str:
        return self.anthropic_model if self.resolved_llm_provider == "anthropic" else self.llm_model


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
