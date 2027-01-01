#!/usr/bin/env python
"""Prove judge calibration on the reference corpus (CI gate).

Roadmap v0.7.0 criterion 4: "Judge calibration runs in CI and fails
below kappa < 0.60 on the reference corpus."

The mechanism under test is the production one — the same
``cohens_kappa`` the calibration API reports — fed with a committed,
**disclosed synthetic** corpus (``calibration_corpus.json`` beside this
script, generated with a fixed seed at a known disagreement rate). The
corpus proves the pipeline loads pairs, computes kappa, applies the
threshold and sets the exit code. It is *not* evidence that any real
judge is calibrated: that comes from operator labels through
``evaluation/calibration.py``, collected into a human corpus by
``scripts/collect_calibration.py`` (see docs/calibration-corpus.md) and
gated on with ``--corpus`` here once frozen.

Exit codes: 0 = kappa at/above threshold; 1 = below threshold,
degenerate (single-class) corpus, or undersized corpus; 2 = usage or
IO error (missing/corrupt corpus, package not installed).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
DEFAULT_CORPUS = HERE / "calibration_corpus.json"
DEFAULT_MIN_KAPPA = 0.60
DEFAULT_MIN_PAIRS = 30


class CorpusError(RuntimeError):
    """The corpus file could not be loaded or validated (exit 2)."""


def load_pairs(path: Path) -> tuple[list[bool], list[bool]]:
    """Read (judge, human) verdict pairs from a corpus JSON document."""
    try:
        doc: Any = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise CorpusError(f"cannot read corpus {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise CorpusError(f"corpus {path} is not valid JSON: {exc}") from exc
    raw = doc.get("pairs") if isinstance(doc, dict) else None
    if not isinstance(raw, list):
        raise CorpusError(f"corpus {path} has no 'pairs' list")
    judge: list[bool] = []
    human: list[bool] = []
    for index, pair in enumerate(raw):
        if not isinstance(pair, dict):
            raise CorpusError(f"pair {index} is not an object")
        j, h = pair.get("judgePassed"), pair.get("humanPassed")
        if type(j) is not bool or type(h) is not bool:
            raise CorpusError(
                f"pair {index} must carry boolean judgePassed/humanPassed, "
                f"got judgePassed={j!r} humanPassed={h!r}"
            )
        judge.append(j)
        human.append(h)
    return judge, human


def confusion(judge: list[bool], human: list[bool]) -> dict[str, int]:
    counts = {"both_pass": 0, "judge_only": 0, "human_only": 0, "both_fail": 0}
    for j, h in zip(judge, human, strict=True):
        if j and h:
            counts["both_pass"] += 1
        elif j:
            counts["judge_only"] += 1
        elif h:
            counts["human_only"] += 1
        else:
            counts["both_fail"] += 1
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_calibration",
        description="Fail unless judge calibration kappa clears the threshold",
    )
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--min-kappa", type=float, default=DEFAULT_MIN_KAPPA)
    parser.add_argument("--min-pairs", type=int, default=DEFAULT_MIN_PAIRS)
    args = parser.parse_args(argv)

    try:
        from tracelab_server.evaluation.calibration import cohens_kappa
    except ImportError as exc:  # pragma: no cover - environment dependent
        print(
            "tracelab-server is not installed; run via the backend venv "
            f"(pip install -e backend): {exc}",
            file=sys.stderr,
        )
        return 2

    try:
        judge, human = load_pairs(args.corpus)
    except CorpusError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    counts = confusion(judge, human)
    n = len(judge)
    agreement = (counts["both_pass"] + counts["both_fail"]) / n if n else 0.0
    print(f"corpus: {args.corpus} ({n} pairs)")
    print(
        "confusion: "
        f"both_pass={counts['both_pass']} judge_only={counts['judge_only']} "
        f"human_only={counts['human_only']} both_fail={counts['both_fail']}"
    )
    print(f"agreement: {agreement:.3f}")

    if n < args.min_pairs:
        print(
            f"FAIL: corpus undersized ({n} < {args.min_pairs} pairs); "
            "kappa over so few pairs proves nothing",
            file=sys.stderr,
        )
        return 1

    kappa = cohens_kappa(judge, human)
    if kappa is None:
        print(
            "FAIL: kappa undefined — the corpus is single-classed, so "
            "agreement is perfect and meaningless (chance agreement is total)",
            file=sys.stderr,
        )
        return 1

    print(f"kappa: {kappa:.4f} (threshold {args.min_kappa:g})")
    if kappa < args.min_kappa:
        print(
            f"FAIL: kappa {kappa:.4f} < {args.min_kappa:g}; judge calibration "
            "is below the floor. Do not ship scores from this judge config.",
            file=sys.stderr,
        )
        return 1

    print(f"ok: kappa {kappa:.4f} >= {args.min_kappa:g} on {n} reference pairs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
