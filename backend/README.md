# TraceLab backend (v0.2.0)

The Python API: FastAPI + SQLAlchemy 2.0 + Alembic + psycopg 3, on PostgreSQL.
It evaluates a golden dataset against a user's HTTP endpoint and explains the
failures with recorded evidence.

Read [../ARCHITECTURE.md](../ARCHITECTURE.md) for the shape,
[../API_DESIGN.md](../API_DESIGN.md) for contracts, and
[../docs/adr/](../docs/adr/README.md) for the decisions this code implements —
notably ADR-0025 (evaluation first), ADR-0026 (levels), ADR-0027 (unavailable
metrics) and ADR-0028 (inline runs).

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'

export TRACELAB_DATABASE_URL=postgresql+psycopg://user:pass@127.0.0.1:5432/tracelab
alembic upgrade head                 # schema, 16 tables, one head
python -m tracelab.cli bootstrap     # prints one API key; it is stored hashed only
python -m tracelab.api               # http://127.0.0.1:8787/docs
```

`python -m tracelab.cli doctor` reports what is missing (unstaged schema, no
active key) before you hit a 401.

### Environment

Every setting is environment-only (`TRACELAB_` prefix); nothing secret lives in
code or in a committed file.

| Variable | Default | Meaning |
| --- | --- | --- |
| `TRACELAB_DATABASE_URL` | local postgres | SQLAlchemy URL, psycopg 3 driver |
| `TRACELAB_LOG_LEVEL` | `INFO` | structured JSON logs |
| `TRACELAB_RUN_CONCURRENCY` | `4` | cases executed in parallel per run |
| `TRACELAB_TARGET_TIMEOUT_SECONDS` | `15` | per-call timeout against a target |
| `TRACELAB_MAX_CASES_PER_RUN` | `500` | inline execution cap |
| `TRACELAB_BOOTSTRAP_API_KEY` | unset | provision this exact key on first boot; unset means the API starts **closed** |
| `TRACELAB_CORS_ALLOW_ORIGINS` | empty | comma-separated allowlist |

Target credentials are **never** stored. A target carries `secretRef`, the *name*
of an environment variable (`UPPER_SNAKE`); the value is read at call time. If the
variable is unset, the call fails with `auth_failed` and names the variable —
it never sends an unauthenticated request.

## Test it

```bash
# unit tests (no database)
pytest tests/unit

# integration tests: create a throwaway database, apply the real migrations,
# and call a real HTTP server on loopback as the target
export TRACELAB_TEST_DATABASE_URL=postgresql+psycopg://user:pass@127.0.0.1:5432/postgres
pytest --cov=tracelab --cov-report=term-missing

ruff check . && ruff format --check . && mypy     # strict
python scripts/check_migrations.py                # up -> down -1 -> up, single head
```

Integration tests are **skipped** when `TRACELAB_TEST_DATABASE_URL` is unset, and
the skip is reported. CI runs both suites against a PostgreSQL 18 service.

## How it fits together

```
api/          HTTP surface: routes, schemas, dependencies, serialisation, errors
catalog/      the metric catalog; each metric declares the level it needs
targets/      the only egress point: call, classify, detect level, probe
datasets/     immutable versions with content-addressed hashes
runs/         executor (two phases) -> ranker (pure) -> service (persist, read)
tenancy/      org/workspace/project, API keys, bootstrap
audit/        append-only audit trail, enforced by a trigger
core/         ids, levels, errors, clock, logging
db/           engine, session, model registry
```

Non-negotiables this code is built around:

- **Never claim more than the level supports.** A run's level is the minimum any
  case observed; at L0 no internal component may be blamed.
- **`null` with a reason beats a zero.** Enforced in `MetricOutcome`, by a
  database CHECK, and by a test on real run output.
- **The ranker never guesses.** No matching rule yields `inconclusive` with the
  reason, and a passing case produces no fault.
- **Typed errors, one envelope.** `{error, code, message, requestId}` with the
  same id as the `x-request-id` header, including for errors raised before the
  handler ran.

## Not done in this release

Trace ingestion (`/v1/ingest/*`), the Python SDK, the trace read path, gates,
alerts, multi-user auth, and 24 of the 40 tables. `GET /v1/meta/capabilities`
returns the same list to clients.
