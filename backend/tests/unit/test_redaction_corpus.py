"""The shared redaction corpus (#11): one JSON, every consumer.

``shared/redaction-corpus.json`` states, per vector, what each redaction
consumer must do. This test is the Python consumer; the TypeScript twin
(``packages/core/test/redact-corpus.test.ts``) pins the same expectations
against ``redactString``, so a language port cannot silently regress —
and a deliberately recorded divergence (see the corpus notes) fails
loudly the day either side's policy changes by accident.

Supporting a new provider key shape starts here: add a vector, watch it
fail, then extend the patterns.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from tracelab_core.redact import redact_string

from tracelab_server.diagnosis.attributor import redact_text
from tracelab_server.evaluation.metrics import CaseView, _pii_leak

ROOT = Path(__file__).resolve().parents[3]
CORPUS = json.loads((ROOT / "shared" / "redaction-corpus.json").read_text())
VECTORS: list[dict[str, Any]] = CORPUS["vectors"]


def _case(text: str) -> CaseView:
    return CaseView(
        output=text,
        output_text=text,
        expected_output=None,
        expected_tools=[],
        expected_facts=[],
        tool_calls=[],
        usage=None,
        cost_usd=None,
        latency_ms=None,
        steps=None,
        status="succeeded",
        error_class=None,
        tags=[],
    )


def test_corpus_is_well_formed() -> None:
    ids = [vector["id"] for vector in VECTORS]
    assert len(ids) == len(set(ids)), "duplicate vector ids"
    for vector in VECTORS:
        assert vector["core"] in vector["text"], vector["id"]
        for consumer, expectation in vector["expect"].items():
            assert consumer in {"shared", "attributor", "pii_leak"}, vector["id"]
            assert expectation in {"scrubbed", "unchanged", "flagged", "clean"}, vector["id"]


@pytest.mark.parametrize("vector", VECTORS, ids=[v["id"] for v in VECTORS])
def test_shared_policy(vector: dict[str, Any]) -> None:
    expectation = vector["expect"]["shared"]
    redacted = redact_string(vector["text"])
    if expectation == "scrubbed":
        assert vector["core"] not in redacted, vector["id"]
        assert redacted != vector["text"], vector["id"]
    else:
        assert redacted == vector["text"], vector["id"]


@pytest.mark.parametrize("vector", VECTORS, ids=[v["id"] for v in VECTORS])
def test_attributor_redaction(vector: dict[str, Any]) -> None:
    expectation = vector["expect"]["attributor"]
    redacted = redact_text(vector["text"])
    if expectation == "scrubbed":
        assert vector["core"] not in redacted, vector["id"]
        assert redacted != vector["text"], vector["id"]
    else:
        assert redacted == vector["text"], vector["id"]


@pytest.mark.parametrize("vector", VECTORS, ids=[v["id"] for v in VECTORS])
def test_pii_leak_metric(vector: dict[str, Any]) -> None:
    expectation = vector["expect"]["pii_leak"]
    outcome = _pii_leak(_case(vector["text"]), {})
    if expectation == "flagged":
        assert outcome.value == 0.0 and outcome.passed is False, vector["id"]
        # The detector must never echo the leak into stored scores.
        assert vector["core"] not in (outcome.reason or ""), vector["id"]
    else:
        assert outcome.value == 1.0 and outcome.passed is True, vector["id"]
