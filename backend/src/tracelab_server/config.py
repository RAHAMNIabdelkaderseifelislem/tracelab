"""Process configuration. Environment only; never a secret in code."""

from __future__ import annotations

import os
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings.

    ``database_url`` accepts both PostgreSQL and SQLite. SQLite exists for fast
    local development and hermetic tests; CI runs the same suite against
    PostgreSQL because the two differ exactly where this service is interesting
    (JSON operators, ``ON CONFLICT`` and timestamptz rounding).
    """

    model_config = SettingsConfigDict(env_prefix="TRACELAB_", extra="ignore")

    database_url: str = "sqlite+pysqlite:///./tracelab.db"
    log_level: str = "INFO"
    #: Required by every authenticated endpoint. When unset the API starts
    #: **closed** for writes and says so, rather than silently accepting them.
    bootstrap_api_key: str | None = None
    #: Hard caps per request, mirrored from the TypeScript contract.
    max_traces_per_ingest: int = 200
    max_scores_per_ingest: int = 500
    #: Largest accepted request body, in bytes. The reference has no limit; this
    #: is a deliberate hardening difference (see PARITY.md).
    max_request_bytes: int = 8 * 1024 * 1024
    #: Background jobs.
    worker_poll_seconds: float = 1.0
    worker_batch: int = 10
    job_max_attempts: int = 5
    job_lease_seconds: int = 60
    cors_allow_origins: str = Field(default="*")

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    """Used by tests after changing the environment."""
    get_settings.cache_clear()
    os.environ.pop("TRACELAB_WORKER_SECRET", None)
