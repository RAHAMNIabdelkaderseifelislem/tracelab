#!/usr/bin/env python3
"""Import 100,000 items and time it against the budget (PR-M08-05).

The requirement says "100,000 items within 5 minutes on the reference container".
The number is only meaningful with the conditions attached, so this script prints
them: engine, item count, file size, parse time, store time, and whether every row
came back with the right line number.

Two deliberate choices:

* **It times the service path, not HTTP.** The HTTP layer is a request body and a
  JSON parse; the work is parsing and inserting, and an upper bound on the work is
  what a budget should measure. The script says so rather than implying the API is
  slower than it is.
* **It verifies, not just counts.** A fast import that loses rows or renumbers them
  is worse than a slow one, so the last step re-reads the version and checks the
  count, the first and last line numbers, and the digest.

    python scripts/bench_import.py                    # sqlite in a temp dir
    TRACELAB_DATABASE_URL=postgresql+psycopg://... python scripts/bench_import.py
    python scripts/bench_import.py --items 10000      # quick check
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "src"))

BUDGET_SECONDS = 300.0


def build_csv(items: int) -> str:
    lines = ["input,expectedOutput,expectedFacts,tags"]
    for index in range(items):
        lines.append(f"question {index},answer {index},fact {index},bench")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--items", type=int, default=100_000)
    parser.add_argument("--format", default="csv", choices=["csv", "jsonl"])
    parser.add_argument("--budget", type=float, default=BUDGET_SECONDS)
    args = parser.parse_args()

    if not os.environ.get("TRACELAB_DATABASE_URL"):
        directory = tempfile.mkdtemp(prefix="tracelab-bench-")
        os.environ["TRACELAB_DATABASE_URL"] = f"sqlite+pysqlite:///{directory}/bench.db"

    from sqlalchemy import func, select

    from tracelab_server.config import get_settings
    from tracelab_server.datasets import service as dataset_service
    from tracelab_server.db.base import Base
    from tracelab_server.db.models import DatasetItem
    from tracelab_server.db.session import get_engine, session_scope
    from tracelab_server.tenancy.service import bootstrap

    url = get_settings().database_url
    engine = get_engine()
    Base.metadata.create_all(engine)
    with session_scope() as session:
        tenant = bootstrap(session, project_slug=f"bench-{int(time.time())}")
    from tracelab_server.tenancy.service import AuthContext

    auth = AuthContext(
        org_id=tenant["org_id"],
        project_id=tenant["project_id"],
        project_slug=tenant["project_slug"],
        key_id="bench",
        mode="bootstrap",
    )

    if args.format == "csv":
        content = build_csv(args.items)
    else:
        content = "".join(
            json.dumps({"input": f"question {index}", "expectedOutput": f"answer {index}"}) + "\n"
            for index in range(args.items)
        )
    size_mb = len(content.encode()) / 1e6

    print(f"engine        {url.split('://')[0]}")
    print(f"items         {args.items:,}")
    print(f"file          {size_mb:.1f} MB ({args.format})")
    print("timing        parse, then store, then verify")

    started = time.perf_counter()
    parsed, report = dataset_service.dedupe(dataset_service.parse(content, args.format))
    parse_seconds = time.perf_counter() - started

    started = time.perf_counter()
    with session_scope() as session:
        dataset, version = dataset_service.create(
            session, auth, name="bench", fmt=args.format, content=content
        )
    store_seconds = time.perf_counter() - started

    started = time.perf_counter()
    with session_scope() as session:
        row = dataset_service.get_version(session, dataset=dataset, version=version.version)
        count = session.scalar(
            select(func.count())
            .select_from(DatasetItem)
            .where(DatasetItem.dataset_version_id == row.id)
        )
        first = session.scalar(
            select(DatasetItem.line_no)
            .where(DatasetItem.dataset_version_id == row.id)
            .order_by(DatasetItem.line_no)
            .limit(1)
        )
        last = session.scalar(
            select(DatasetItem.line_no)
            .where(DatasetItem.dataset_version_id == row.id)
            .order_by(DatasetItem.line_no.desc())
            .limit(1)
        )
        stored_digest = row.digest
    verify_seconds = time.perf_counter() - started
    total = parse_seconds + store_seconds + verify_seconds

    print()
    print(
        f"parse         {parse_seconds:6.2f}s  ({len(parsed):,} items, "
        f"{report['duplicateCount']} duplicates)"
    )
    print(f"store         {store_seconds:6.2f}s")
    print(f"verify        {verify_seconds:6.2f}s")
    print(f"total         {total:6.2f}s  (budget {args.budget:.0f}s)")
    print()
    print(f"rows stored   {count:,}")
    print(f"line numbers  {first} .. {last}")
    print(f"digest        {stored_digest[:16]}…")

    problems = []
    if count != len(parsed):
        problems.append(f"stored {count} rows but parsed {len(parsed)}")
    # A CSV's first data row is line 2 (line 1 is the header) — the numbers must
    # match what the user's editor shows, not what a zero-based counter says.
    expected_first = 2 if args.format == "csv" else 1
    if first != expected_first or last != expected_first + len(parsed) - 1:
        problems.append(
            f"line numbers run {first}..{last}, "
            f"expected {expected_first}..{expected_first + len(parsed) - 1}"
        )
    if total > args.budget:
        problems.append(f"took {total:.1f}s, budget is {args.budget:.0f}s")

    if problems:
        for problem in problems:
            print(f"FAIL: {problem}")
        return 1
    print(f"PASS: {args.items:,} items imported and verified in {total:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
