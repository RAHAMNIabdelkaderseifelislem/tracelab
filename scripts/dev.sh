#!/usr/bin/env bash
#
#  scripts/dev.sh - start the whole TraceLab stack with one command.
#
#      ./scripts/dev.sh                 # migrations, API, worker, dashboard
#      ./scripts/dev.sh --install       # also (re)create the venv and npm deps
#      ./scripts/dev.sh --sqlite        # explicit SQLite (the default here)
#      TRACELAB_DATABASE_URL=postgresql+psycopg://... ./scripts/dev.sh
#
#  Everything runs as child processes of this script; Ctrl-C stops all of them.
#  Without TRACELAB_DATABASE_URL the stack uses a SQLite file under .local/, so
#  a first run needs no database server at all. Postgres is what CI and Docker
#  use; the code and migrations are the same.
#
#  Exports (also written to .local/dev.env for `make example`):
#      TRACELAB_ENDPOINT   http://127.0.0.1:8787
#      TRACELAB_API_KEY    a fixed local-only key
#      TRACELAB_PROJECT    the project slug the dashboard reads
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

INSTALL=0
for arg in "$@"; do
  case "$arg" in
    --install) INSTALL=1 ;;
    --sqlite) TRACELAB_DATABASE_URL="" ;;
    -h | --help)
      sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

API_PORT="${TRACELAB_PORT:-8787}"
API_HOST="127.0.0.1"
WEB_PORT="${PORT:-3000}"
PROJECT="${TRACELAB_PROJECT_ID:-default}"
# A local key is generated once and remembered in .local/dev.key (git-ignored)
# rather than committed as a literal: a default in a public repository is a
# credential the whole internet knows, and "it is only local" stops being true
# the first time someone runs this on a shared host.
KEYFILE="$ROOT/.local/dev.key"
KEY="${TRACELAB_BOOTSTRAP_API_KEY:-}"
if [ -z "$KEY" ] && [ -s "$KEYFILE" ]; then
  KEY="$(cat "$KEYFILE")"
fi
if [ -z "$KEY" ]; then
  KEY="tl_dev_$(python3 -c 'import secrets; print(secrets.token_hex(16))')"
  (umask 077; printf '%s\n' "$KEY" >"$KEYFILE")
fi
DB_URL="${TRACELAB_DATABASE_URL:-sqlite+pysqlite:///$ROOT/.local/tracelab.db}"

mkdir -p .local
VENV="$ROOT/backend/.venv"
PY="$VENV/bin/python"

if [ "$INSTALL" = "1" ] || [ ! -x "$PY" ]; then
  echo "==> preparing the Python environment (backend/.venv)"
  [ -x "$PY" ] || python3 -m venv "$VENV"
  "$VENV/bin/pip" install --quiet --upgrade pip
  "$VENV/bin/pip" install --quiet -e ./shared -e ./backend -e ./sdk/python
  echo "==> installing workspace dependencies"
  npm install --silent
fi

export TRACELAB_DATABASE_URL="$DB_URL"
export TRACELAB_BOOTSTRAP_API_KEY="$KEY"
export TRACELAB_PORT="$API_PORT"
export TRACELAB_HOST="$API_HOST"
export TRACELAB_LOG_LEVEL="${TRACELAB_LOG_LEVEL:-INFO}"
export TRACELAB_CORS_ALLOW_ORIGINS="${TRACELAB_CORS_ALLOW_ORIGINS:-http://localhost:$WEB_PORT}"

cat >.local/dev.env <<EOF
TRACELAB_ENDPOINT=http://$API_HOST:$API_PORT
TRACELAB_API_KEY=$KEY
TRACELAB_PROJECT=$PROJECT
EOF

pids=()
cleanup() {
  trap - EXIT INT TERM
  for pid in "${pids[@]}"; do
    kill "$pid" 2>/dev/null || true
  done
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "==> applying migrations ($DB_URL)"
"$VENV/bin/tracelab-db" upgrade >/dev/null
# The bootstrap key only authenticates when a project exists; provision the
# tenancy (idempotent, prints no credential) so a fresh database is usable.
"$VENV/bin/tracelab-db" ensure --project "$PROJECT" >/dev/null

echo "==> starting the API on http://$API_HOST:$API_PORT"
"$VENV/bin/tracelab-api" &
pids+=($!)

echo "==> starting the worker"
"$VENV/bin/tracelab-worker" &
pids+=($!)

for _ in $(seq 1 100); do
  if curl -fsS "http://$API_HOST:$API_PORT/health" >/dev/null 2>&1; then
    break
  fi
  sleep 0.2
done
if ! curl -fsS "http://$API_HOST:$API_PORT/health" >/dev/null 2>&1; then
  echo "the API did not become healthy; see the log above" >&2
  exit 1
fi

echo "==> starting the dashboard on http://localhost:$WEB_PORT"
TRACELAB_API_URL="http://$API_HOST:$API_PORT" \
  TRACELAB_API_KEY="$KEY" \
  TRACELAB_PROJECT_ID="$PROJECT" \
  PORT="$WEB_PORT" \
  npm run dev --workspace @tracelab/web -- --port "$WEB_PORT" &
pids+=($!)

cat <<EOF

  TraceLab is up.

    dashboard  http://localhost:$WEB_PORT
    api        http://$API_HOST:$API_PORT/docs
    project    $PROJECT

  Send a trace from another terminal:

    make example          # or: set -a; . .local/dev.env; set +a; $PY examples/python-agent/agent.py

  Ctrl-C stops the API, the worker and the dashboard.

EOF

wait
