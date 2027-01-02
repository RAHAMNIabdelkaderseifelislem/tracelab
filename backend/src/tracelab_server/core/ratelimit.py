"""In-process rate limiting (SECURITY_MODEL §9.5).

Two mechanisms, both keyed by caller-chosen strings:

- **token buckets** for steady-state request classes (ingest, reads,
  diagnosis): ``allow()`` takes one token, refilling continuously;
- **sliding-window failure counters** for login: only *failures* count, so
  legitimate traffic (successful logins, routine reads) is never throttled
  by a budget it cannot see, while guessing against one account or one IP
  hits a wall within a minute.

State is per-process by design. That is exact for the single-instance
self-hosted deployment this product ships as, an approximation behind
replicas (each enforces its own budget, so limits loosen with instance
count), and replaceable by a Redis-backed implementation behind this same
interface when that deployment shape exists. Buckets and failure windows
are pruned lazily on access; distinct-key growth is bounded in practice by
the credential/IP population of one deployment.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable

#: Login throttling (§9.5): failed attempts only, per account and per IP.
AUTH_ACCOUNT_FAILURES = 5
AUTH_IP_FAILURES = 10
AUTH_WINDOW_SECONDS = 60.0


class RateLimiter:
    """Thread-safe token buckets plus sliding-window failure counters."""

    def __init__(self, now: Callable[[], float] = time.monotonic) -> None:
        self._now = now
        self._lock = threading.Lock()
        self._buckets: dict[str, tuple[float, float]] = {}
        self._failures: dict[str, deque[float]] = {}

    # -- token buckets ----------------------------------------------------

    def allow(self, key: str, capacity: float, refill_per_second: float) -> tuple[bool, int]:
        """Take one token from ``key``'s bucket.

        Returns ``(True, 0)`` when a token was taken, else ``(False,
        retry_after_seconds)`` with a whole-second ceiling of at least 1.
        """
        if capacity <= 0 or refill_per_second <= 0:
            return False, 60
        with self._lock:
            now = self._now()
            tokens, updated = self._buckets.get(key, (capacity, now))
            tokens = min(capacity, tokens + (now - updated) * refill_per_second)
            if tokens >= 1.0:
                self._buckets[key] = (tokens - 1.0, now)
                return True, 0
            self._buckets[key] = (tokens, now)
            return False, max(1, math.ceil((1.0 - tokens) / refill_per_second))

    # -- sliding-window failure counters ------------------------------------

    def _window(self, key: str, window_s: float) -> deque[float]:
        stamps = self._failures.get(key)
        if stamps is None:
            stamps = deque()
            self._failures[key] = stamps
            return stamps
        cutoff = self._now() - window_s
        while stamps and stamps[0] <= cutoff:
            stamps.popleft()
        return stamps

    def failures_exceeded(self, key: str, limit: int, window_s: float) -> tuple[bool, int]:
        """``(exceeded, retry_after_seconds)`` for ``key``'s failure window."""
        with self._lock:
            stamps = self._window(key, window_s)
            if len(stamps) < limit:
                return False, 0
            retry_after = math.ceil(stamps[0] + window_s - self._now())
            return True, max(1, retry_after)

    def record_failure(self, key: str) -> None:
        with self._lock:
            self._failures.setdefault(key, deque()).append(self._now())

    def reset_failures(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
