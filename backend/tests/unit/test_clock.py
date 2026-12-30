"""The clock is pinnable, and only when asked."""

from __future__ import annotations

from datetime import UTC, datetime

from tracelab_core.clock import now, parse_iso


def test_now_is_the_real_clock_by_default(monkeypatch) -> None:
    monkeypatch.delenv("TRACELAB_FIXED_NOW", raising=False)
    assert abs((now() - datetime.now(UTC)).total_seconds()) < 5


def test_now_can_be_pinned(monkeypatch) -> None:
    """The parity harness pins it: a 24-hour statistics window measured from a
    real clock makes the fixture expire a day after it was recorded."""
    monkeypatch.setenv("TRACELAB_FIXED_NOW", "2026-12-27T10:05:00.000Z")
    assert now() == parse_iso("2026-12-27T10:05:00.000Z")


def test_a_junk_pin_is_not_silently_ignored(monkeypatch) -> None:
    """Better to fail loudly than to run on a half-configured clock."""
    monkeypatch.setenv("TRACELAB_FIXED_NOW", "not-a-date")
    try:
        now()
    except ValueError:
        return
    raise AssertionError("a malformed TRACELAB_FIXED_NOW must raise")


def test_sqlite_sets_a_busy_timeout(tmp_path) -> None:
    """Two writers on one SQLite file (API + worker) must wait, not 500.

    The number matters less than it being long enough to outlast a burst: a run
    keeps several case threads writing while an instrumented target posts its spans
    back, and at five seconds a batch arrived as a 503 to the exporter instead —
    which lost the evidence. Fifteen is the value the engine is built around.
    """
    from sqlalchemy import text

    from tracelab_server.db.session import SQLITE_BUSY_TIMEOUT_MS, create_db_engine

    engine = create_db_engine(f"sqlite+pysqlite:///{tmp_path / 'busy.db'}")
    try:
        with engine.connect() as connection:
            timeout = connection.execute(text("PRAGMA busy_timeout")).scalar()
            assert timeout == SQLITE_BUSY_TIMEOUT_MS
            assert SQLITE_BUSY_TIMEOUT_MS >= 10_000
            assert connection.execute(text("PRAGMA journal_mode")).scalar().lower() == "wal"
    finally:
        engine.dispose()


def test_concurrent_writers_serialise_instead_of_failing(tmp_path) -> None:
    """Two writers on one SQLite file used to raise `database is locked`.

    The dev stack is exactly this: an API and a worker on the same file. The
    failure was not contention on the *write* lock - the busy timeout covers
    that - but a read-then-write transaction (authenticate -> `last_used_at`)
    that SQLite refuses to upgrade once another process has committed, with no
    retry. `BEGIN IMMEDIATE` takes the write lock up front, so the two threads
    queue.
    """
    import threading

    from sqlalchemy import text

    from tracelab_server.db.session import create_db_engine

    engine = create_db_engine(f"sqlite+pysqlite:///{tmp_path / 'writers.db'}")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE t (id INTEGER PRIMARY KEY, who TEXT)"))

    errors: list[Exception] = []

    def write(who: str) -> None:
        try:
            for _ in range(40):
                with engine.begin() as connection:
                    connection.execute(text("SELECT count(*) FROM t")).scalar()
                    connection.execute(text("INSERT INTO t (who) VALUES (:who)"), {"who": who})
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=write, args=(f"t{index}",)) for index in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    engine.dispose()
    assert errors == []
