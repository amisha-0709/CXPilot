"""Application settings from environment variables (or a local .env file).

Secrets are never given defaults here. LLM API keys are injected by the
deployment environment (or a secrets manager), not committed.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg:///cxpilot?host=/var/run/postgresql"
    cxpilot_env: str = "development"

    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dim: int = 384
    embedding_batch_size: int = 32  # measured fastest on CPU


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
