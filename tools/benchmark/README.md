# Fault-injection benchmark

Measures how well failure diagnosis localises seeded defects in the demo
agent. Corpus and expected labels are frozen in `corpus.py` (committed
before the gate existed); results are published as measured in
`docs/benchmarks/v0.7.0-results.md`, including bad numbers.

## Run it

```bash
cd backend
.venv/bin/python ../tools/benchmark/run_benchmark.py
```

One command: boots the API in-process (temp SQLite), starts the demo
agent with an OTLP sink, then for every fault (clean control first)
switches the fault, runs the golden dataset, replays spans into
ingestion, reads each case's diagnosis and scores it. Writes
`docs/benchmarks/v0.7.0-results.json` (full per-case records) and
`docs/benchmarks/v0.7.0-results.md` (summary tables).

Options: `--faults loop,none` for a subset; `--out-dir` for alternate
output. Model modes run only when a judge is configured:

```bash
TRACELAB_BENCH_JUDGE='{"provider":"openai","model":"...","apiKeyEnv":"OPENAI_API_KEY"}' \
  .venv/bin/python ../tools/benchmark/run_benchmark.py
```

Without it, model/both columns are recorded as `unavailable`.

## Method

- **Ground truth is per (fault, item).** The demo routes by lane
  (order / policy / general), so a fault only affects the items on its
  lane. Unaffected items under a fault — and every item under the
  `none` control — are control instances: any finding there is a
  false positive.
- **Splits.** Tune items: refunds, shipping, A-1001. Held-out items:
  pricing, A-9999, bitcoin. Headline numbers are held-out. The split was
  fixed in the corpus commit, before results existed, and no analyzer
  tuning is done against held-out outcomes.
- **Modes.** Rules = deterministic findings only. Model = model
  attributor findings only. Both = rules ranking with model findings
  appended (the shipped semantics: model never overrides rules).
- **Metrics.** Top-1/top-3 kind accuracy and top-1 component accuracy
  per fault and overall; false-positive rate over control instances.
  `slow` is scored on kind only (its suspect is the slowest span, not a
  fixed component). `flaky` is scored on the cases that actually
  errored, since request parity is not freezable.
- **Not a CI gate.** Exact accuracies are machine-dependent (latency
  fault especially), so CI runs a two-fault smoke of the measurement
  pipeline instead (`backend/tests/integration/test_benchmark_smoke.py`)
  plus pure scoring unit tests. The published numbers are the record.
