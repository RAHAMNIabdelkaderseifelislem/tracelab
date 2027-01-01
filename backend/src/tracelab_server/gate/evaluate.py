"""Gate verdict logic (v0.7.0): pure comparison-document -> verdict.

Two independent regression triggers, either one blocks:

* **Drop trigger** — a metric measured on at least ``min_measured`` cases
  on both sides whose mean fell by more than ``max_drop`` (absolute, on
  the normalised 0..1 scale).
* **Systematic trigger** — a cross-run localisation finding of scope
  ``systematic``: the metric newly fails (nearly) everywhere while the
  baseline was quiet. Trips regardless of drop size, because "fails on
  every case" is the signature of a broken deployment, not noise.

Anything that cannot be judged is **inconclusive**, never quietly
passed: a metric present on either side but measured too few times (or
missing on one side) means the candidate was not actually verified on
it. Undersized data plus a regression trigger is still a regression —
we only call it inconclusive when nothing tripped *and* something
needed judging could not be judged.
"""

from __future__ import annotations

from typing import Any

#: Verdicts and their process exit codes. Exit 2 is reserved for
#: "cannot tell", so CI can distinguish "broken" from "unverified".
EXIT_CODES: dict[str, int] = {"pass": 0, "regression": 1, "inconclusive": 2}

#: Float guard for the drop boundary: 1.0 - 0.95 is 0.050000000000000044,
#: and a drop that is exactly ``max_drop`` must pass, not trip on noise.
_EPSILON = 1e-9


def evaluate(
    comparison: dict[str, Any],
    *,
    max_drop: float = 0.05,
    min_measured: int = 3,
) -> dict[str, Any]:
    """Judge a comparison document. Returns the machine-readable report."""
    rows: list[dict[str, Any]] = comparison.get("metrics") or []
    findings: list[dict[str, Any]] = comparison.get("findings") or []
    systematic = [f for f in findings if f.get("scope") == "systematic"]

    metric_verdicts: list[dict[str, Any]] = []
    regression_reasons: list[str] = []
    undersized: list[str] = []
    comparable_count = 0

    for row in rows:
        metric = str(row.get("metric") or "?")
        baseline_measured = int(row.get("baselineMeasured") or 0)
        candidate_measured = int(row.get("candidateMeasured") or 0)
        delta = row.get("delta")
        comparable = (
            delta is not None
            and baseline_measured >= min_measured
            and candidate_measured >= min_measured
        )

        drop: float | None = None
        tripped = False
        if comparable:
            comparable_count += 1
            higher_is_better = bool(row.get("higherIsBetter", True))
            if higher_is_better:
                drop = float(row["baselineMean"]) - float(row["candidateMean"])
            else:  # pragma: no cover - no registered metric declares this yet
                drop = float(row["candidateMean"]) - float(row["baselineMean"])
            tripped = drop > max_drop + _EPSILON
            if tripped:
                regression_reasons.append(
                    f"{metric} dropped {drop:.3f} (threshold {max_drop:g}): "
                    f"{row['baselineMean']:.3f} -> {row['candidateMean']:.3f} "
                    f"over {candidate_measured} measured cases"
                )
        elif baseline_measured > 0 or candidate_measured > 0:
            undersized.append(metric)

        metric_verdicts.append(
            {
                "metric": metric,
                "baselineMean": row.get("baselineMean"),
                "candidateMean": row.get("candidateMean"),
                "delta": delta,
                "drop": drop,
                "baselineMeasured": baseline_measured,
                "candidateMeasured": candidate_measured,
                "comparable": comparable,
                "tripped": tripped,
            }
        )

    for finding in systematic:
        metrics = ", ".join(finding.get("metrics") or []) or "unknown metric"
        summary = str(finding.get("summary") or "")
        regression_reasons.append(f"systematic regression on {metrics}: {summary}".rstrip(": "))

    if regression_reasons:
        verdict = "regression"
        reasons = regression_reasons
    elif undersized or comparable_count == 0:
        verdict = "inconclusive"
        reasons = []
        if comparable_count == 0:
            reasons.append(
                "no metric is measured at least "
                f"{min_measured} times on both sides; nothing can be judged"
            )
        if undersized:
            reasons.append(
                "undersized or one-sided metrics cannot be judged: " + ", ".join(sorted(undersized))
            )
    else:
        verdict = "pass"
        reasons = [f"all {comparable_count} comparable metric(s) within max drop {max_drop:g}"]

    return {
        "verdict": verdict,
        "exitCode": EXIT_CODES[verdict],
        "thresholds": {"maxDrop": max_drop, "minMeasured": min_measured},
        "metrics": metric_verdicts,
        "systematicFindings": systematic,
        "undersizedMetrics": sorted(undersized),
        "comparableMetrics": comparable_count,
        "reasons": reasons,
    }
