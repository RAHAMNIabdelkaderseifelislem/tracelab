# Recorded gate proof — seeded regression blocks, fix unblocks (v0.7.0)

Exit criterion 6, recorded 2026-12-27 by running `run_demo.py` in this
directory against a throwaway Tracelab server (SQLite, migrated schema)
and the demo agent, all over real HTTP. The gate subprocess is the
shipped CLI (`python -m tracelab_server.cli gate` from a source
checkout; installed deployments run `tracelab gate`).

Scenario: clean run promoted to baseline `mainline`; a clean candidate
passes (exit 0); a candidate with the demo's `hallucinate` fault
injected fails the gate (exit 1) on `facts.covered` (−0.250) and
`output.exact` (−0.167); with the fault removed the gate passes again
(exit 0). Per-step reports are written to `out/` (`control.*`,
`regression.*`, `fixed.*`) — gitignored build output, so this
transcript is the committed record.

```text
demo agent : http://127.0.0.1:35431
tracelab   : http://127.0.0.1:37895 (sqlite throwaway at /tmp/tracelab-gate-demo-7wh5odp_)

project ready: default (prj_01MB7ZR8JKWP9SWD5N8614SW9M)

=== setup: dataset + target from the demo agent example ===
dataset version dsv_01MB7ZRA4HGJQ5KJ8APPGHBC5X (6 items)
target version tgtv_01MB7ZRA4ZAV8DTTWW5EBZ6SVV (probe ok)

=== step 1: clean run becomes the baseline ===
baseline 'mainline' -> evr_01MB7ZRA81Y5VC83495DQJS9V7

=== step 2: control candidate (no fault) ===

=== gate: control (expecting exit 0) ===
gate: PASS (exit 0) candidate evr_01MB7ZRAFWRVGZS94Q3MBBYW2R
  baseline mainline (evr_01MB7ZRA81Y5VC83495DQJS9V7)
  thresholds: max drop 0.05, min measured 3
  - all 4 comparable metric(s) within max drop 0.05
  [ok] facts.covered: 1.000 -> 1.000 (drop 0.000, measured 4/4)
  [ok] latency.budget: 1.000 -> 1.000 (drop 0.000, measured 6/6)
  [ok] output.exact: 1.000 -> 1.000 (drop 0.000, measured 6/6)
  [ok] status.ok: 1.000 -> 1.000 (drop 0.000, measured 6/6)
exit code: 0
OK   expectation met: control

=== step 3: seeded regression candidate (hallucinate fault) ===

=== gate: regression (expecting exit 1) ===
gate: REGRESSION (exit 1) candidate evr_01MB7ZRAYN49XBZY4CT1J0WQ8W
  baseline mainline (evr_01MB7ZRA81Y5VC83495DQJS9V7)
  thresholds: max drop 0.05, min measured 3
  - facts.covered dropped 0.250 (threshold 0.05): 1.000 -> 0.750 over 4 measured cases
  - output.exact dropped 0.167 (threshold 0.05): 1.000 -> 0.833 over 6 measured cases
  [TRIPPED] facts.covered: 1.000 -> 0.750 (drop 0.250, measured 4/4)
  [ok] latency.budget: 1.000 -> 1.000 (drop 0.000, measured 6/6)
  [TRIPPED] output.exact: 1.000 -> 0.833 (drop 0.167, measured 6/6)
  [ok] status.ok: 1.000 -> 1.000 (drop 0.000, measured 6/6)
exit code: 1
OK   expectation met: regression

=== step 4: fault removed (the fix), candidate again ===

=== gate: fixed (expecting exit 0) ===
gate: PASS (exit 0) candidate evr_01MB7ZRBDJQBM57EBDZ736QF97
  baseline mainline (evr_01MB7ZRA81Y5VC83495DQJS9V7)
  thresholds: max drop 0.05, min measured 3
  - all 4 comparable metric(s) within max drop 0.05
  [ok] facts.covered: 1.000 -> 1.000 (drop 0.000, measured 4/4)
  [ok] latency.budget: 1.000 -> 1.000 (drop 0.000, measured 6/6)
  [ok] output.exact: 1.000 -> 1.000 (drop 0.000, measured 6/6)
  [ok] status.ok: 1.000 -> 1.000 (drop 0.000, measured 6/6)
exit code: 0
OK   expectation met: fixed

=== summary ===
all expectations met: control 0, regression 1, fixed 0
```

Reproduce: `../../backend/.venv/bin/python run_demo.py` from this
directory (backend venv required). Run ids and ports differ per run;
the verdicts and exit codes are the contract.
