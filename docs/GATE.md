# Regression gate (`tracelab gate`)

The gate judges one candidate run against a baseline run and answers
the only question CI cares about: *did quality regress?* It is a thin
verdict layer over the run-comparison API — metric deltas, case
transitions and cross-run localisation are computed by
`GET /v1/runs/{id}/comparison`; the gate decides what counts as a
regression and turns the answer into a process exit code.

## Usage

```bash
tracelab gate --run <candidate-run-id> --baseline <mainline|evr_...>
```

| Flag | Default | Meaning |
| --- | --- | --- |
| `--run` | *(required)* | Candidate run id (`evr_…`) |
| `--baseline` | *(required)* | Baseline **name** or run id |
| `--base-url` | `$TRACELAB_BASE_URL` or `http://localhost:8000` | Tracelab server |
| `--api-key` | `$TRACELAB_API_KEY` | Project API key |
| `--max-drop` | `0.05` | Max tolerable mean drop per metric (absolute, 0..1 scale) |
| `--min-measured` | `3` | Min measured cases on **both** sides for a metric to be judged |
| `--json-out` / `--html-out` | — | Write JSON / HTML report to a file |
| `--json` | — | Also print the JSON report to stdout |

Promote a known-good run to a named baseline once, then gate against
the name forever:

```bash
curl -X POST $TRACELAB_BASE_URL/v1/baselines \
  -H "Authorization: Bearer $TRACELAB_API_KEY" \
  -d '{"name": "mainline", "runId": "evr_…"}'
```

## Verdicts and exit codes

| Verdict | Exit | Meaning |
| --- | --- | --- |
| `pass` | 0 | Every comparable metric within tolerance; data sufficient |
| `regression` | 1 | A metric dropped too far, or a systematic failure appeared |
| `inconclusive` | 2 | Nothing tripped, but something needed judging could not be judged |
| *(error)* | 3 | Gate error: server unreachable, unknown baseline/run, bad flags |

Exit 2 is deliberately distinct from exit 1: "broken" and "unverified"
must never look alike in CI. **Undersized data is `inconclusive`, never
a quiet pass** — a metric measured fewer than `--min-measured` times on
either side, a metric present on only one side, or an empty comparable
set all land there. If a regression trigger fires, the verdict is
`regression` even when other metrics are undersized.

### The two regression triggers

1. **Drop.** For each metric measured at least `--min-measured` times
   on both sides, `drop = baselineMean − candidateMean` (all metrics
   are normalised 0..1 higher-is-better). `drop > --max-drop` trips.
   A drop exactly at the threshold passes (with a float guard).
2. **Systematic localisation.** A cross-run finding of scope
   `systematic` — the metric newly fails on (nearly) every measured
   candidate case while the baseline was quiet — trips regardless of
   drop size. "Fails everywhere" is the signature of a broken
   deployment, not noise. Case-specific findings (one case, one input)
   trip only via the drop trigger, judged by size.

## Reports

- **Stdout:** one-screen human summary (verdict, reasons, per-metric
  table) — what CI logs show.
- **`--json-out`:** the machine report (verdict, thresholds, per-metric
  rows, systematic findings, undersized list, reasons). Archive it as a
  build artefact; it is deterministic (sorted keys).
- **`--html-out`:** a self-contained HTML report (inline CSS, no
  external assets) — the human-readable surface in 0.7.0. There is no
  gate web UI in this release, deliberately: the API is the machine
  surface, the HTML file is the human one.

## CI patterns

**Block a PR.** Your eval job creates the candidate run through the
API, then gates it. Exit 1 fails the job and blocks the merge; exit 2
fails it too — undersized evidence should be loud, and the summary
says exactly which metric was under-measured. A complete example
workflow is in [`examples/gate-regression/gate-workflow.yml`](../examples/gate-regression/gate-workflow.yml),
with a recorded end-to-end run (seeded regression blocks, fix
unblocks) in [`examples/gate-regression/transcript.md`](../examples/gate-regression/transcript.md).

**Alert on a schedule.** Per [ADR-0029](adr/0029-alerts-and-incidents-after-1-0.md),
the scheduled gate is the pre-1.0 alerting primitive: a cron job (or
scheduled workflow) that runs `tracelab gate` for the latest candidate
and exits non-zero is an honest alert — no pager bought before the
thresholds were measured. GitHub's scheduled-run failure notifications
are the delivery channel for now; post-1.0 alerting (ADR-0029) replaces
this. Treat `inconclusive` on a schedule as an alert too: it usually
means the candidate stopped measuring something.

## Thresholds are yours

The defaults (`--max-drop 0.05`, `--min-measured 3`) are conservative
starting points, not truths. Tighten `--max-drop` as your datasets
grow; raise `--min-measured` before trusting the compare on small
suites. The verdict logic is fixed; the numbers are policy. Re-promote
the baseline deliberately when the new normal becomes the standard —
the gate records that decision, it does not make it for you.
