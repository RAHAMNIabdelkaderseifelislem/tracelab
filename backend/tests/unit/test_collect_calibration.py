"""``scripts/collect_calibration.py`` (#37): human labels → corpus, honestly.

Fixture payloads below mimic the labels/cases API wires. They are test
fixtures, not calibration evidence — the collector's job is to pair what
a server reports, with production pairing semantics and provenance.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "collect_calibration.py"
_spec = importlib.util.spec_from_file_location("collect_calibration", _SCRIPT)
assert _spec is not None and _spec.loader is not None
collect_calibration: ModuleType = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(collect_calibration)


def _label(
    case: str, value: float, labeler: str = "ada", metric: str = "judge.correctness"
) -> dict[str, Any]:
    return {
        "id": f"hl-{case}-{labeler}",
        "runId": "run-1",
        "runCaseId": case,
        "metric": metric,
        "label": value,
        "labeler": labeler,
        "note": None,
        "createdAt": "2027-01-01T00:00:00+00:00",
        "updatedAt": "2027-01-01T00:00:00+00:00",
    }


def _case(case_id: str, scores: list[dict[str, Any]]) -> dict[str, Any]:
    return {"id": case_id, "scores": scores}


def _score(
    value: float | None,
    passed: bool | None,
    *,
    threshold: float | None = 0.5,
    turn: int | None = None,
) -> dict[str, Any]:
    return {
        "metric": "judge.correctness",
        "turnIndex": turn,
        "value": value,
        "passed": passed,
        "threshold": threshold,
    }


def test_pairing_mirrors_production_rules() -> None:
    labels = {
        "run-1": [
            _label("c1", 1.0),  # judge passed, human passes -> pair agree
            _label("c2", 0.0),  # judge passed, human fails -> pair disagree
            _label("c3-nolabel-score", 0.5),
            _label("c4", 0.2),  # only a per-turn score exists -> skipped
            _label("c5", 0.9),  # score unavailable (value null) -> skipped
        ]
    }
    cases = {
        "run-1": [
            _case("c1", [_score(0.9, True)]),
            _case("c2", [_score(0.8, True)]),
            _case("c4", [_score(0.1, False, turn=0)]),
            _case("c5", [_score(None, None)]),
        ]
    }
    pairs, skipped = collect_calibration.pair_labels(
        labels, cases, default_thresholds={"judge.correctness": 0.5}
    )
    assert skipped == 3
    assert [(p["case"], p["judgePassed"], p["humanPassed"]) for p in pairs] == [
        ("c1", True, True),
        ("c2", True, False),
    ]
    assert pairs[0]["labeler"] == "ada"
    assert pairs[0]["runId"] == "run-1"


def test_threshold_falls_back_like_production() -> None:
    labels = {"run-1": [_label("c1", 0.6)]}
    cases = {"run-1": [_case("c1", [_score(0.6, True, threshold=None)])]}
    pairs, _ = collect_calibration.pair_labels(
        labels, cases, default_thresholds={"judge.correctness": 0.7}
    )
    # 0.6 < default 0.7 -> human fails even though the stored verdict passed.
    assert pairs[0]["humanPassed"] is False


def test_collect_end_to_end_with_fake_transport() -> None:
    payloads = {
        "/v1/runs/run-1/labels": {"items": [_label("c1", 1.0), _label("c2", 0.0, labeler="ben")]},
        "/v1/runs/run-1/cases?limit=200": {
            "items": [_case("c1", [_score(1.0, True)]), _case("c2", [_score(1.0, True)])]
        },
    }

    def fetch(path: str) -> dict[str, Any]:
        return payloads[path]

    doc = collect_calibration.collect(
        fetch,
        ["run-1"],
        default_thresholds={"judge.correctness": 0.5},
        collected_at="2027-01-01T00:00:00+00:00",
    )
    provenance = doc["provenance"]
    assert provenance["source"] == "human-labels"
    assert provenance["runs"] == ["run-1"]
    assert provenance["labelers"] == ["ada", "ben"]
    assert provenance["n"] == 2
    assert provenance["skippedUnpaired"] == 0
    assert provenance["agreement"] == 0.5
    # Output must be consumable by the CI checker unchanged.
    pairs = doc["pairs"]
    assert all(
        isinstance(p["judgePassed"], bool) and isinstance(p["humanPassed"], bool) for p in pairs
    )
    json.dumps(doc)  # serialisable
