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
    #: Request-class rate limits per credential (SECURITY_MODEL §9.5): token
    #: buckets enforced in-process (see core/ratelimit.py for the
    #: multi-instance caveat). Login failures are throttled separately in
    #: tenancy.login, from the same limiter instance.
    ingest_rate_per_minute: int = 1000
    read_rate_per_minute: int = 600
    diagnosis_rate_per_hour: int = 30
    #: Largest accepted request body, in bytes. The reference has no limit; this
    #: is a deliberate hardening difference (see SECURITY_MODEL.md §6.2 rule 7).
    max_request_bytes: int = 8 * 1024 * 1024
    #: Re-run the SDK's redaction policy server-side on ingest (defence in
    #: depth). On by default: the API is reachable without the SDK, and a
    #: credential posted by a raw client used to be stored verbatim. It can be
    #: turned off for a deployment that must store payloads byte-for-byte, and
    #: `SECURITY_MODEL.md` §6.2 explains what that costs.
    server_redaction: bool = True
    #: Background jobs.
    worker_poll_seconds: float = 1.0
    worker_batch: int = 10
    job_max_attempts: int = 5
    job_lease_seconds: int = 60
    #: Origins allowed to call the API cross-origin (comma-separated). The
    #: default is the local dashboard origins only: API keys are bearer
    #: secrets, so a wildcard must be opted into explicitly with
    #: ``TRACELAB_CORS_ALLOW_ORIGINS=*`` rather than shipped as the default
    #: posture of a self-hosted deployment (#30).
    cors_allow_origins: str = Field(default="http://localhost:3000,http://127.0.0.1:3000")

    # -- v0.3.0: targets, credentials, runs ---------------------------------
    #: Master key for credentials encrypted at rest, base64 of 32 bytes
    #: (``python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"``).
    #: Unset means encrypted credentials are refused, not stored in the clear.
    secret_key: str | None = None
    #: Rotates with the key so a ciphertext says which key sealed it.
    secret_key_id: str = "k1"
    #: Used to derive non-reversible fingerprints for write-only credentials.
    #: Falls back to ``secret_key``; a fingerprint is never reversible either way.
    fingerprint_key: str | None = None
    #: Allow targets on private/loopback networks - local development only.
    #: Deliberate, documented, and off by default: see SECURITY_MODEL.md S7.
    allow_private_targets: bool = False
    #: Host:port pairs always permitted even when the above is off, for the
    #: demo agent (``127.0.0.1:8811``) and similar single-purpose exceptions.
    target_allowlist: str = ""
    #: Run engine defaults; overridable per run.
    run_concurrency: int = 4
    run_retries: int = 2
    run_cost_cap_usd: float | None = None
    run_case_timeout_ms: int = 30_000
    #: Largest dataset upload accepted, in bytes.
    max_dataset_bytes: int = 32 * 1024 * 1024
    #: Model judge defaults. The judge is opt-in: with no key configured a run
    #: that asks for judge metrics is rejected rather than silently scored by a
    #: deterministic stand-in.
    judge_provider: str = "openai"
    judge_model: str = "gpt-4o-mini"
    judge_base_url: str = "https://api.openai.com/v1"
    judge_api_key_env: str = "TRACELAB_JUDGE_API_KEY"
    judge_temperature: float = 0.0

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
