#!/usr/bin/env bash
# Time the whole promise: clone to a finished run, on the demo agent.
#
# The claim in the v0.3.0 spec is "a new user goes from clone to a finished run on
# the demo agent in 10 minutes". A claim like that decays silently, so this script
# measures it and fails when it stops being true. It prints a phase-by-phase
# breakdown, because "12 minutes" is useless without knowing which minute was slow.
#
#   scripts/timed_quickstart.sh            # fresh clone in a temp dir
#   BUDGET_SECONDS=600 scripts/timed_quickstart.sh
#
# What it does, in order — no shortcuts, no pre-built venv:
#   1. clone the repository (the working tree, by default, so it times the code you
#      are looking at, not whatever is on the remote)
#   2. install the Python packages into a fresh virtualenv
#   3. migrate a fresh SQLite database and mint an API key
#   4. start the API
#   5. register the demo agent as a target and probe it
#   6. upload its golden dataset
#   7. run the dataset and wait for the result
#   8. assert the run passed, then say how long it took

set -uo pipefail

REPO_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
BUDGET_SECONDS=${BUDGET_SECONDS:-600}
WORKDIR=${WORKDIR:-$(mktemp -d "${TMPDIR:-/tmp}/tracelab-quickstart.XXXXXX")}
PORT=${PORT:-8791}
TARGET_PORT=${TARGET_PORT:-8099}
# Three cases in flight is the default the run engine ships with, and the demo's
# spans are written back while the run is going, so this exercises the contended
# path rather than a quiet one. Override it to see the same run under a different
# load: TRACELAB_QUICKSTART_CONCURRENCY=8 ./scripts/timed_quickstart.sh
CONCURRENCY=${TRACELAB_QUICKSTART_CONCURRENCY:-3}

START=$(date +%s)
PHASES=()

step() {
  local name=$1
  local now
  now=$(date +%s)
  PHASES+=("$((now - START))s  ${name}")
  echo "==> ${name}"
}

elapsed() { echo "$(($(date +%s) - START))"; }

cleanup() {
  local code=$?
  [[ -n ${API_PID:-} ]] && kill "$API_PID" 2>/dev/null
  [[ -n ${AGENT_PID:-} ]] && kill "$AGENT_PID" 2>/dev/null
  wait 2>/dev/null
  if [[ $code -ne 0 ]]; then
    echo
    echo "-- failure log (API) --"
    tail -40 "$WORKDIR/api.log" 2>/dev/null
  fi
  return $code
}
trap cleanup EXIT

step "clone"
if [[ -d "$REPO_ROOT/.git" && ${USE_WORKTREE:-1} == "1" ]]; then
  # Copy the working tree, .venv and node_modules excluded: this is what a clone
  # looks like without waiting for the network.
  mkdir -p "$WORKDIR/tracelab"
  tar -C "$REPO_ROOT" -cf - \
    --exclude=.git --exclude=node_modules --exclude=.venv --exclude=.next \
    --exclude=.local --exclude=__pycache__ . 2>/dev/null |
    tar -C "$WORKDIR/tracelab" -xf -
else
  git clone --depth 1 "${CLONE_URL:-https://github.com/RAHAMNIabdelkaderseifeliselm/tracelab.git}" \
    "$WORKDIR/tracelab"
fi
cd "$WORKDIR/tracelab"

step "install (python -m venv + pip install -e)"
python3 -m venv .venv-api
./.venv-api/bin/pip install --quiet --upgrade pip
./.venv-api/bin/pip install --quiet -e ./shared -e ./backend
API_PY=$WORKDIR/tracelab/.venv-api/bin/python

step "migrate (fresh sqlite) + mint an api key"
export TRACELAB_DATABASE_URL="sqlite+pysqlite:///$WORKDIR/quickstart.db"
export TRACELAB_SECRET_KEY
TRACELAB_SECRET_KEY=$("$API_PY" -c "import base64,os;print(base64.b64encode(os.urandom(32)).decode())")
"$WORKDIR/tracelab/.venv-api/bin/tracelab-db" upgrade >/dev/null
BOOTSTRAP=$("$WORKDIR/tracelab/.venv-api/bin/tracelab-db" bootstrap --project quickstart)
API_KEY=$(printf '%s' "$BOOTSTRAP" | sed -n 's/.*\(tl_[a-z0-9]\{20,\}\).*/\1/p' | head -1)
if [[ -z $API_KEY ]]; then
  echo "could not read an API key from bootstrap output:"; echo "$BOOTSTRAP"; exit 1
fi
export TRACELAB_API_KEY=$API_KEY

step "start the api"
TRACELAB_PORT=$PORT TRACELAB_HOST=127.0.0.1 TRACELAB_ALLOW_PRIVATE_TARGETS=1 \
  "$API_PY" -c "from tracelab_server.cli import api; api()" >"$WORKDIR/api.log" 2>&1 &
API_PID=$!
for _ in $(seq 1 100); do
  curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1 && break
  sleep 0.2
done
curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null || { echo "api did not start"; exit 1; }

step "start the demo agent"
# Tracing is opt-in by environment: with these two variables the demo emits OTLP
# spans for every hop, carrying the trace id TraceLab sent, so the finished run has
# a graph instead of a black box. Unset them and the demo still answers — it is just
# L0, which is the other half of what this release promises.
# Started directly rather than through a subshell: a subshell's pid is not the
# interpreter's, so cleanup could not reliably stop the agent and the next run found
# the port taken — silently, because the *old*, uninstrumented agent still answered.
TRACELAB_OTLP_URL="http://127.0.0.1:$PORT/v1/ingest/otlp/v1/traces" \
  TRACELAB_API_KEY="$API_KEY" \
  "$API_PY" examples/demo-agent/serve.py --port "$TARGET_PORT" >"$WORKDIR/agent.log" 2>&1 &
AGENT_PID=$!
for _ in $(seq 1 50); do
  curl -fsS "http://127.0.0.1:$TARGET_PORT/health" >/dev/null 2>&1 && break
  sleep 0.2
done
# Ask the agent whether it is the instrumented one. Without this, a stale demo left
# answering on this port makes the run pass and the graph empty for no visible reason.
AGENT_HEALTH=$(curl -fsS "http://127.0.0.1:$TARGET_PORT/health")
if ! grep -q '"enabled": *true' <<<"$AGENT_HEALTH"; then
  echo "the demo agent is not tracing: $AGENT_HEALTH"
  exit 1
fi

AUTH=(-H "authorization: Bearer $API_KEY" -H "content-type: application/json")
step "register the target"
# The declaration is the claim the architecture report checks the spans against, so
# it is part of registering the target, not an afterthought. Parsed with python
# rather than sed: a greedy pattern over this response would find the id of a
# declared component instead of the target's.
read -r -d '' TARGET_JSON <<JSON || true
{"name":"demo-agent","environment":"sandbox","connectorKind":"http_json",
 "config":{"url":"http://127.0.0.1:$TARGET_PORT/run","method":"POST",
   "body":{"input":"{{input}}"},
   "response":{"outputPath":"$.output","textPath":"$.output.text",
     "toolCallsPath":"$.toolCalls","usagePath":"$.usage",
     "costPath":"$.costUsd","stepsPath":"$.steps","contextPath":"$.context"}},
 "declaredComponents":[
   {"id":"router","name":"Router","kind":"agent"},
   {"id":"retriever","name":"Retriever","kind":"retriever"},
   {"id":"order-agent","name":"Order agent","kind":"agent"},
   {"id":"writer","name":"Writer","kind":"agent"}],
 "declaredEdges":[
   {"from":"router","to":"retriever","relation":"retrieves"},
   {"from":"router","to":"order-agent","relation":"delegates"},
   {"from":"retriever","to":"writer","relation":"supplies"},
   {"from":"order-agent","to":"writer","relation":"supplies"}]}
JSON
TARGET_ID=$(curl -fsS "${AUTH[@]}" -X POST "http://127.0.0.1:$PORT/v1/targets" -d "$TARGET_JSON" |
  "$API_PY" -c 'import json,sys; print(json.load(sys.stdin)["id"])')
[[ -n $TARGET_ID ]] || { echo "target create failed"; exit 1; }
TARGET_VERSION_ID=$(curl -fsS "${AUTH[@]}" "http://127.0.0.1:$PORT/v1/targets/$TARGET_ID" |
  "$API_PY" -c 'import json,sys; print(json.load(sys.stdin)["versions"][-1]["id"])')
PROBE=$(curl -fsS "${AUTH[@]}" -X POST "http://127.0.0.1:$PORT/v1/targets/$TARGET_ID/probe" -d '{}')
case "$PROBE" in *'"ok":true'*) ;; *) echo "probe failed: $PROBE"; exit 1;; esac

step "upload the golden dataset"
DATASET_JSON=$("$API_PY" - <<'PY' "$(cat examples/demo-agent/golden.jsonl)"
import json, sys
print(json.dumps({"name": "demo-golden", "format": "jsonl", "content": sys.argv[1]}))
PY
)
DATASET_RESPONSE=$(printf '%s' "$DATASET_JSON" |
  curl -fsS "${AUTH[@]}" -X POST "http://127.0.0.1:$PORT/v1/datasets" -d @-)
DATASET_VERSION_ID=$(printf '%s' "$DATASET_RESPONSE" |
  "$API_PY" -c "import json,sys; d=json.load(sys.stdin); print(d['version']['id'])")

step "run the dataset"
RUN_ID=$(curl -fsS "${AUTH[@]}" -X POST "http://127.0.0.1:$PORT/v1/runs" -d @- <<JSON |
{"datasetVersionId":"$DATASET_VERSION_ID","targetVersionId":"$TARGET_VERSION_ID",
 "metrics":["status.ok","output.exact","output.contains","facts.covered","tools.expected","latency.budget"],
 "metricParams":{"latency.budget":{"maxMs":2000}},"concurrency":3,"retries":1}
JSON
"$API_PY" -c "import json,sys; print(json.load(sys.stdin)['id'])")

STATUS=queued
for _ in $(seq 1 300); do
  RUN=$(curl -fsS "${AUTH[@]}" "http://127.0.0.1:$PORT/v1/runs/$RUN_ID")
  STATUS=$("$API_PY" -c "import json,sys; print(json.load(sys.stdin)['status'])" <<<"$RUN")
  case "$STATUS" in queued|running) sleep 0.2;; *) break;; esac
done

step "read the result"
# The JSON goes in the environment, not on stdin: stdin is the script itself.
RUN_JSON=$RUN "$API_PY" - <<'PY'
import json, os
run = json.loads(os.environ["RUN_JSON"])
print(f"  status      {run['status']}")
print(f"  cases       {run['completedCases']}/{run['totalCases']} completed, {run['errorCases']} errors, {run['failedCases']} failed")
print(f"  level       {run['level']}")
for row in run['coverage']['metrics']:
    mean = 'n/a' if row['mean'] is None else f"{row['mean']:.2f}"
    unavailable = row['unavailable']
    print(f"  {row['metric']:<18} mean {mean:>5}  measured {row['measured']}/{run['totalCases']}"
          + (f"  unavailable {unavailable}" if unavailable else ""))
PY

step "read the architecture graph"
# The demo agent traced every hop, so the run has a graph. Spans are flushed after
# the reply and ingestion is asynchronous by design, so this retries briefly rather
# than asserting on the first read — the honest shape of "evidence arrives late".
GRAPH_OK=0
for _ in $(seq 1 50); do
  ARCH=$(curl -fsS "${AUTH[@]}" "http://127.0.0.1:$PORT/v1/runs/$RUN_ID/architecture")
  if grep -q '"complete":true' <<<"$ARCH"; then GRAPH_OK=1; break; fi
  sleep 0.2
done
ARCH_JSON=$ARCH "$API_PY" - <<'GRAPH'
import json, os
report = json.loads(os.environ["ARCH_JSON"])
summary = report["summary"]
print(f"  components  {summary['observedComponents']} observed of "
      f"{summary['declaredComponents']} declared, {summary['spans']} spans")
for edge in report["observed"]["edges"]:
    print(f"  edge        {edge['from']} -> {edge['to']}  ({edge['count']} call(s))")
if not summary["complete"]:
    print("  gaps        " + json.dumps(report["gaps"], sort_keys=True))
GRAPH
if [[ $GRAPH_OK -ne 1 ]]; then
  echo "FAIL: the observed spans do not match the declared architecture"
  exit 1
fi


TOTAL=$(elapsed)
echo
printf '%s\n' "${PHASES[@]}"
echo
if [[ $STATUS != "succeeded" ]]; then
  echo "FAIL: the run finished as '$STATUS', not 'succeeded'"
  exit 1
fi
if ((TOTAL > BUDGET_SECONDS)); then
  echo "FAIL: clone to finished run took ${TOTAL}s, budget is ${BUDGET_SECONDS}s"
  exit 1
fi
echo "PASS: clone to finished run in ${TOTAL}s (budget ${BUDGET_SECONDS}s)"
echo "      database: $WORKDIR/quickstart.db   logs: $WORKDIR"
