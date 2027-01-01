# Calibration corpus: from seed data to human evidence (#37)

CI gates judge quality on Cohen's κ against a reference corpus
(`backend/scripts/check_calibration.py`, floor κ ≥ 0.60, ≥ 30 pairs).
Until v0.8.1 that corpus (`calibration_corpus.json`, seed `20270101`,
κ = 0.7418 by construction) was **disclosed synthetic data** — it proved
the mechanism works, and said nothing about any real judge. This page
documents how human evidence replaces it, and where that replacement
honestly stands.

> **Status at v0.8.1: not yet collected.** No human-labelled pairs exist
> in this repository yet, so the synthetic seed corpus remains the CI
> default and remains labelled synthetic wherever it is referenced. The
> collection flow below is implemented and unit-tested
> (`backend/scripts/collect_calibration.py`,
> `backend/tests/unit/test_collect_calibration.py`); the first freeze
> happens the first time a deployment accumulates ≥ 30 labelled pairs
> worth gating on. Nothing in the seed corpus may be quoted as human
> calibration evidence in the meantime.

## Collection flow

1. **Label.** Humans score real run cases through the labels endpoint —
   the dashboard's annotation queue (`/annotate`, #9) or the API directly:
   `PUT /v1/runs/{run}/cases/{case}/labels/{metric}` with
   `{label, labeler, note}`. Every label carries reviewer attribution
   (`labeler`, from the signed-in member when logged in).
2. **Collect.** Export a corpus from the running server:
   ```bash
   TRACELAB_TOKEN=… backend/.venv/bin/python backend/scripts/collect_calibration.py \
     --base-url http://127.0.0.1:8000 --runs <run-id>[,<run-id>…] \
     --out backend/scripts/calibration_corpus_human.json
   ```
   The collector pairs each label with the stored score it judged using
   the *production* pairing rules (`evaluation/calibration.py`):
   conversation-level scores only, unpaired labels counted as skipped
   (never guessed), `humanPassed` at the score's threshold (else the
   metric default, else 1.0). It recomputes κ with the same
   `cohens_kappa` the API reports and stamps provenance.
3. **Verify.** Gate on the result before freezing:
   ```bash
   backend/.venv/bin/python backend/scripts/check_calibration.py \
     --corpus backend/scripts/calibration_corpus_human.json
   ```
4. **Freeze.** Commit the collected file. The freeze is a wholesale
   replacement — re-collect to refresh; never hand-edit pairs (a
   disagreement is a judge defect to investigate, not noise to erase).
   The first freeze also flips `DEFAULT_CORPUS` in
   `check_calibration.py` to the human file; the seed corpus stays in
   the repo, still labelled synthetic, as the mechanism test fixture.

## Provenance schema

Collector output keeps the checker's pair format and adds a header:

```json
{
  "description": "HUMAN calibration corpus collected … (#37) …",
  "provenance": {
    "source": "human-labels",
    "collectedAt": "2027-…Z",
    "collector": "backend/scripts/collect_calibration.py",
    "runs": ["run-…", …],
    "labelers": ["ada@example", …],
    "n": 42,
    "skippedUnpaired": 3,
    "kappa": 0.71,
    "agreement": 0.85
  },
  "pairs": [
    {"case": "…", "runId": "…", "metric": "judge.correctness",
     "labeler": "ada@example", "label": 1.0,
     "judgePassed": true, "humanPassed": true}
  ]
}
```

κ in the header is advisory (what the collector measured at collection
time); CI always **recomputes** it from the pairs. Multiple reviewers
may label the same case — each label is its own pair, mirroring the
calibration API's grouping, so κ weighs every human judgement equally.

## What the seed corpus still proves

`calibration_corpus.json` (synthetic, seed 20270101) remains the
mechanism regression fixture: known agreement in, known κ out, exit
codes pinned by `tests/unit/test_calibration_check.py`. It answers
"does the gate work?" — the human corpus answers "is this judge
calibrated?", and until the first freeze that second question is
answered only per-deployment, via `GET /v1/runs/{run}/calibration`.
