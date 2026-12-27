"""Process configuration. Environment only; never a secret in code."""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings.

    `database_url` is required for anything real; the API refuses to start
    without it (`/readyz` would lie otherwise).
    """

    model_config = SettingsConfigDict(env_prefix="TRACELAB_", extra="ignore")

    database_url: str = "postgresql+psycopg://tracelab:tracelab@127.0.0.1:5432/tracelab"
    log_level: str = "INFO"
    #: How many test cases a run executes concurrently.
    run_concurrency: int = 4
    #: Per-request timeout when calling a registered target, in seconds.
    target_timeout_seconds: float = 15.0
    #: Hard cap on cases per run in this release (a run is executed inline).
    max_cases_per_run: int = 500
    #: Bootstrap credential for the local single-user mode. When unset, writes
    #: are rejected rather than silently open.
    bootstrap_api_key: str | None = None
    cors_allow_origins: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
