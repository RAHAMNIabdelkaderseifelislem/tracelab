"""The write doors must own their transactions, not borrow the request's.

This is a structural test on purpose. The bug it guards against was invisible to
behavioural tests: an exporter that gives up on a slow POST disconnects, the
request is cancelled, and a request-scoped session can be torn down without the
rollback that releases SQLite's write lock. The lock then stays taken for as long
as the abandoned session lives — and every other writer in the process, including
the run engine's case threads and authentication itself, waits out `busy_timeout`
and fails with `database is locked`.

It presented as: a demo agent with tracing on losing every span batch of a run,
and a 503 on `GET /v1/runs/{id}/architecture` for a run that had just succeeded.
Both doors therefore open their own session; this test fails if either ever takes
the request-scoped one again.
"""

from __future__ import annotations

import inspect

from tracelab_server.api.routes import ingest as ingest_module


def test_the_ingest_doors_take_no_request_scoped_session() -> None:
    for handler in (ingest_module.ingest, ingest_module.ingest_otlp):
        parameters = inspect.signature(handler).parameters
        assert "session" not in parameters, (
            f"{handler.__name__} takes the request-scoped session; a cancelled "
            "request can leave its transaction open and hold the write lock"
        )


def test_the_store_retry_opens_one_transaction_per_attempt() -> None:
    """A retry needs a fresh transaction; reusing a poisoned one retries nothing."""
    source = inspect.getsource(ingest_module._store_with_retry)
    assert "with session_scope()" in source
    assert "session.rollback()" not in source
