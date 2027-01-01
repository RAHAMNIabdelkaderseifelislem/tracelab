# Gate example: a seeded regression blocks CI, the fix unblocks it

The v0.7.0 regression gate, demonstrated end to end against the demo
agent. This directory is the recorded proof for the release criterion
"CI blocks a PR in the example workflow, then unblocks after the fix".

## The scenario

`run_demo.py` boots a throwaway Tracelab server (SQLite, freshly
migrated) and the demo agent, then:

1. runs the clean demo → promotes the run to baseline `mainline`;
2. runs a clean candidate → `tracelab gate` → **exit 0** (control);
3. injects the demo's `hallucinate` fault → candidate run →
   `tracelab gate` → **exit 1** (`facts.covered` −0.250,
   `output.exact` −0.167 vs the 0.05 threshold);
4. removes the fault (the fix) → candidate run → `tracelab gate` →
   **exit 0** again.

The captured terminal output is [`transcript.md`](transcript.md); the
per-step JSON/HTML reports are written to `out/` (gitignored build
output — this transcript is the committed record). Reproduce anytime:

```bash
cd examples/gate-regression
../../backend/.venv/bin/python run_demo.py   # backend venv required
```

## Using the gate in your own CI

[`gate-workflow.yml`](gate-workflow.yml) is a copy-paste GitHub Actions
workflow (dispatch-driven, with the scheduled-gate shape included).
Copy it to `.github/workflows/gate.yml` in your repo, set
`TRACELAB_BASE_URL` (repo variable) and `TRACELAB_API_KEY` (secret),
and:

- **Block PRs:** in your eval job, create the candidate run via the API
  (`POST /v1/runs`), then run `tracelab gate --run <id> --baseline
  mainline`. Exit 1 fails the job; exit 2 means the run carried too
  little measured data to judge — investigate, don't merge around it.
- **Alert on a schedule (pre-1.0 primitive, ADR-0029):** a cron-triggered
  workflow that runs the gate nightly/weekly. A non-zero exit fails the
  scheduled run, which notifies you — that failure *is* the alert until
  post-1.0 alerting exists. See `docs/GATE.md`.

Baselines: promote a known-good run once
(`POST /v1/baselines {"name": "mainline", "runId": "evr_…"}`), then gate
against the name forever. Re-promote deliberately when the new normal
is the baseline — that decision is yours, the gate just records scores.
