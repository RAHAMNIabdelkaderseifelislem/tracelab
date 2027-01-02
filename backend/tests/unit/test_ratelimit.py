"""RateLimiter: token buckets and sliding-window failure counters (§9.5)."""

from __future__ import annotations

from tracelab_server.core.ratelimit import AUTH_ACCOUNT_FAILURES, RateLimiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _limiter() -> tuple[RateLimiter, FakeClock]:
    clock = FakeClock()
    return RateLimiter(now=clock), clock


def test_bucket_allows_up_to_capacity_then_refuses() -> None:
    limiter, _clock = _limiter()
    for _ in range(3):
        allowed, _retry = limiter.allow("k", capacity=3, refill_per_second=1.0)
        assert allowed
    allowed, retry_after = limiter.allow("k", capacity=3, refill_per_second=1.0)
    assert not allowed
    assert retry_after >= 1


def test_bucket_refills_over_time() -> None:
    limiter, clock = _limiter()
    for _ in range(2):
        assert limiter.allow("k", capacity=2, refill_per_second=1.0)[0]
    assert not limiter.allow("k", capacity=2, refill_per_second=1.0)[0]
    clock.advance(1.0)
    assert limiter.allow("k", capacity=2, refill_per_second=1.0)[0]


def test_buckets_are_independent_per_key() -> None:
    limiter, _clock = _limiter()
    assert limiter.allow("a", capacity=1, refill_per_second=1.0)[0]
    assert not limiter.allow("a", capacity=1, refill_per_second=1.0)[0]
    assert limiter.allow("b", capacity=1, refill_per_second=1.0)[0]


def test_failure_window_refuses_at_the_limit() -> None:
    limiter, clock = _limiter()
    key = "auth:account:op@example.com"
    for _ in range(AUTH_ACCOUNT_FAILURES):
        exceeded, _retry = limiter.failures_exceeded(key, AUTH_ACCOUNT_FAILURES, 60.0)
        assert not exceeded
        limiter.record_failure(key)
    exceeded, retry_after = limiter.failures_exceeded(key, AUTH_ACCOUNT_FAILURES, 60.0)
    assert exceeded
    assert 1 <= retry_after <= 60
    clock.advance(61.0)
    exceeded, _retry = limiter.failures_exceeded(key, AUTH_ACCOUNT_FAILURES, 60.0)
    assert not exceeded


def test_reset_failures_clears_the_window() -> None:
    limiter, _clock = _limiter()
    key = "auth:account:op@example.com"
    for _ in range(AUTH_ACCOUNT_FAILURES):
        limiter.record_failure(key)
    assert limiter.failures_exceeded(key, AUTH_ACCOUNT_FAILURES, 60.0)[0]
    limiter.reset_failures(key)
    assert not limiter.failures_exceeded(key, AUTH_ACCOUNT_FAILURES, 60.0)[0]
