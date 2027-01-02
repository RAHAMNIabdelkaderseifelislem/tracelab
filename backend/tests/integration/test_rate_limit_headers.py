"""Rate limits and security headers (SECURITY_MODEL §9.5, §3.4).

Buckets are per credential and enforced in-process; the fixture here shrinks
them through settings so the behaviour is observable in a handful of
requests. Budgets never bleed between tests because the conftest client
fixture builds a fresh app (hence a fresh limiter) per test.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from tracelab_server.api.app import RateLimit, create_app
from tracelab_server.config import reset_settings_cache
from tracelab_server.core.ratelimit import RateLimiter


@pytest.fixture
def limited_client(tenant: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("TRACELAB_READ_RATE_PER_MINUTE", "3")
    monkeypatch.setenv("TRACELAB_INGEST_RATE_PER_MINUTE", "2")
    reset_settings_cache()
    with TestClient(create_app()) as test_client:
        yield test_client
    reset_settings_cache()


def _auth(tenant: dict[str, str]) -> dict[str, str]:
    return {"authorization": f"Bearer {tenant['api_key']}"}


def test_read_bucket_limits_per_credential(
    limited_client: TestClient, tenant: dict[str, str]
) -> None:
    headers = _auth(tenant)
    for _ in range(3):
        assert limited_client.get("/v1/traces", headers=headers).status_code == 200
    blocked = limited_client.get("/v1/traces", headers=headers)
    assert blocked.status_code == 429
    assert blocked.json()["error"] == "too_many_requests"
    assert int(blocked.headers["Retry-After"]) >= 1


def test_ingest_bucket_limits(limited_client: TestClient, tenant: dict[str, str]) -> None:
    headers = _auth(tenant)
    payload = {
        "traces": [
            {
                "id": "trc_ratelimit_1",
                "projectId": "parity",
                "name": "bucket probe",
                "timestamp": "2026-12-27T10:00:00.000Z",
                "spans": [
                    {
                        "id": "spn_ratelimit_1",
                        "traceId": "trc_ratelimit_1",
                        "name": "probe",
                        "type": "llm",
                        "startTime": "2026-12-27T10:00:00.000Z",
                        "endTime": "2026-12-27T10:00:01.000Z",
                        "durationMs": 1000,
                        "status": "ok",
                    }
                ],
            }
        ]
    }
    for _ in range(2):
        accepted = limited_client.post("/v1/ingest", headers=headers, json=payload)
        assert accepted.status_code == 202, accepted.text
    blocked = limited_client.post("/v1/ingest", headers=headers, json=payload)
    assert blocked.status_code == 429


def test_security_headers_on_api_responses(client: TestClient, auth: dict[str, str]) -> None:
    ok = client.get("/v1/traces", headers=auth)
    assert ok.status_code == 200
    assert ok.headers["x-content-type-options"] == "nosniff"
    assert ok.headers["referrer-policy"] == "no-referrer"
    assert ok.headers["cache-control"] == "no-store"

    # Even short-circuit rejections carry them: the header middleware is
    # outermost, so the 401 produced inside authentication is stamped too.
    rejected = client.get("/v1/traces")
    assert rejected.status_code == 401
    assert rejected.headers["x-content-type-options"] == "nosniff"
    assert rejected.headers["cache-control"] == "no-store"

    health = client.get("/health")
    assert health.headers["x-content-type-options"] == "nosniff"
    assert "cache-control" not in health.headers


def test_rate_classification() -> None:
    limiter = RateLimit(
        None,
        RateLimiter(),
        ingest_per_minute=1000,
        read_per_minute=600,
        diagnosis_per_hour=30,
    )
    assert limiter._classify("POST", "/v1/ingest")[0] == "ingest"  # type: ignore[index]
    assert limiter._classify("POST", "/v1/ingest/otlp/v1/traces")[0] == "ingest"  # type: ignore[index]
    assert limiter._classify("POST", "/v1/runs/r1/cases/c1/diagnose")[0] == "diagnosis"  # type: ignore[index]
    assert limiter._classify("GET", "/v1/runs/r1/diagnosis")[0] == "read"  # type: ignore[index]
    assert limiter._classify("GET", "/v1/traces")[0] == "read"  # type: ignore[index]
    assert limiter._classify("POST", "/v1/scores") is None
    assert limiter._classify("GET", "/health") is None
    # Login has its own limiter in tenancy.login; the middleware must not
    # double-charge it.
    assert limiter._classify("POST", "/v1/auth/login") is None
