#!/usr/bin/env python
"""Collect a HUMAN calibration corpus from a running server (#37).

The committed ``calibration_corpus.json`` is a *disclosed synthetic*
seed corpus: it proves the CI mechanism, not judge quality. This
collector replaces it with evidence: human labels written through the
labels endpoint (`PUT /v1/runs/{run}/cases/{case}/labels/{metric}`, the
dashboard's annotation queue) paired against the stored scores they
judged, exported with full provenance (runs, labelers, timestamps,
measured kappa).

Pairing mirrors production (`evaluation/calibration.py`) exactly:
conversation-level scores only (`turnIndex` null), labels without a
measured score are counted as skipped — never paired by guessing — and
``humanPassed`` applies the same threshold rule (score threshold, else
the metric's default, else 1.0).

Usage:
    TRACELAB_TOKEN=... collect_calibration.py \
        --base-url http://127.0.0.1:8000 --runs run_a,run_b \
        --out calibration_corpus_human.json

Then gate on it:  check_calibration.py --corpus calibration_corpus_human.json
Freeze by committing the output; never hand-edit pairs. Re-collect to
refresh (the new file replaces the old wholesale, provenance included).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

FetchJson = Callable[[str], dict[str, Any]]


def pair_labels(
    labels_by_run: dict[str, list[dict[str, Any]]],
    cases_by_run: dict[str, list[dict[str, Any]]],
    *,
    default_thresholds: dict[str, float],
) -> tuple[list[dict[str, Any]], int]:
    """Pair human labels with stored scores. Returns (pairs, skipped)."""
    pairs: list[dict[str, Any]] = []
    skipped = 0
    for run_id in sorted(labels_by_run):
        scores: dict[tuple[str, str], dict[str, Any]] = {}
        for case in cases_by_run.get(run_id, []):
            for score in case.get("scores") or []:
                if score.get("turnIndex") is not None:
                    continue  # production pairs conversation-level rows only
                scores[(case["id"], score["metric"])] = score
        for label in labels_by_run[run_id]:
            score = scores.get((label["runCaseId"], label["metric"]))
            if score is None or score.get("value") is None:
                skipped += 1  # counted in `labelled`, cannot pair (production rule)
                continue
            threshold = score.get("threshold")
            if threshold is None:
                threshold = default_thresholds.get(label["metric"], 1.0)
            pairs.append(
                {
                    "case": label["runCaseId"],
                    "runId": run_id,
                    "metric": label["metric"],
                    "labeler": label.get("labeler"),
                    "label": float(label["label"]),
                    "judgePassed": bool(score.get("passed")),
                    "humanPassed": float(label["label"]) >= float(threshold),
                }
            )
    pairs.sort(key=lambda p: (p["runId"], p["case"], p["metric"], p["labeler"] or ""))
    return pairs, skipped


def build_document(
    pairs: list[dict[str, Any]],
    *,
    run_ids: list[str],
    skipped: int,
    collected_at: str,
    kappa: float | None,
    agreement: float | None,
) -> dict[str, Any]:
    labelers = sorted({str(p["labeler"]) for p in pairs if p.get("labeler")})
    return {
        "description": (
            "HUMAN calibration corpus collected from operator labels via the "
            "labels endpoint (collect_calibration.py, #37). Each pair is one "
            "stored judge verdict against one human label on a real run case, "
            "with reviewer attribution. Disagreements are judge defects to "
            "investigate, not noise to edit away: never hand-edit pairs; "
            "re-collect to refresh."
        ),
        "provenance": {
            "source": "human-labels",
            "collectedAt": collected_at,
            "collector": "backend/scripts/collect_calibration.py",
            "runs": list(run_ids),
            "labelers": labelers,
            "n": len(pairs),
            "skippedUnpaired": skipped,
            "kappa": kappa,
            "agreement": agreement,
        },
        "pairs": pairs,
    }


def _http_fetch(base_url: str, token: str | None) -> FetchJson:
    def fetch(path: str) -> dict[str, Any]:
        request = urllib.request.Request(
            f"{base_url.rstrip('/')}{path}",
            headers={
                "accept": "application/json",
                **({"authorization": f"Bearer {token}"} if token else {}),
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    return fetch


def collect(
    fetch: FetchJson,
    run_ids: list[str],
    *,
    default_thresholds: dict[str, float],
    collected_at: str,
) -> dict[str, Any]:
    labels_by_run: dict[str, list[dict[str, Any]]] = {}
    cases_by_run: dict[str, list[dict[str, Any]]] = {}
    for run_id in run_ids:
        labels_by_run[run_id] = fetch(f"/v1/runs/{run_id}/labels").get("items") or []
        cases_by_run[run_id] = fetch(f"/v1/runs/{run_id}/cases?limit=200").get("items") or []

    pairs, skipped = pair_labels(labels_by_run, cases_by_run, default_thresholds=default_thresholds)

    from tracelab_server.evaluation.calibration import cohens_kappa

    judge = [bool(p["judgePassed"]) for p in pairs]
    human = [bool(p["humanPassed"]) for p in pairs]
    kappa = cohens_kappa(judge, human) if pairs else None
    agreement = (
        sum(1 for j, h in zip(judge, human, strict=True) if j == h) / len(pairs) if pairs else None
    )
    return build_document(
        pairs,
        run_ids=run_ids,
        skipped=skipped,
        collected_at=collected_at,
        kappa=kappa,
        agreement=agreement,
    )


def _metric_defaults() -> dict[str, float]:
    from tracelab_server.evaluation import metrics as metrics_module

    defaults: dict[str, float] = {}
    for spec in metrics_module.REGISTRY.values():
        if spec.default_threshold is not None:
            defaults[spec.id] = float(spec.default_threshold)
    return defaults


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="collect_calibration",
        description="Export a human calibration corpus from a running server",
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--token", default=os.environ.get("TRACELAB_TOKEN"))
    parser.add_argument("--runs", required=True, help="comma-separated run ids")
    parser.add_argument(
        "--out",
        type=Path,
        default=Path(__file__).resolve().parent / "calibration_corpus_human.json",
    )
    args = parser.parse_args(argv)

    try:
        document = collect(
            _http_fetch(args.base_url, args.token),
            [r.strip() for r in args.runs.split(",") if r.strip()],
            default_thresholds=_metric_defaults(),
            collected_at=datetime.now(UTC).isoformat(),
        )
    except Exception as exc:  # network, HTTP, import: operator-facing CLI
        print(f"collection failed: {exc}", file=sys.stderr)
        return 2

    provenance = document["provenance"]
    if provenance["n"] == 0:
        print("no pairable human labels found; nothing written", file=sys.stderr)
        return 2

    args.out.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    print(
        f"wrote {args.out}: {provenance['n']} pairs "
        f"({provenance['skippedUnpaired']} unpaired skipped), "
        f"kappa={provenance['kappa']}, agreement={provenance['agreement']}"
    )
    if provenance["n"] < 30:
        print(
            "warning: fewer than 30 pairs — check_calibration.py will fail it "
            "as undersized until more cases are labelled",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
