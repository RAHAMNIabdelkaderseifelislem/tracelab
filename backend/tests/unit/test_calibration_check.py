"""``scripts/check_calibration.py`` (v0.7.0 stage 5, roadmap criterion 4).

The script is the CI gate; these tests pin its exit codes: calibrated
corpus 0, sub-threshold / degenerate / undersized 1, unreadable corpus
2 — plus a band check on the committed disclosed corpus itself.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_calibration.py"
_spec = importlib.util.spec_from_file_location("check_calibration", _SCRIPT)
assert _spec is not None and _spec.loader is not None
check_calibration: ModuleType = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_calibration)


def _corpus(tmp_path: Path, judge: list[bool], human: list[bool]) -> str:
    doc = {
        "pairs": [
            {"case": f"t-{i}", "judgePassed": j, "humanPassed": h}
            for i, (j, h) in enumerate(zip(judge, human, strict=True))
        ]
    }
    path = tmp_path / "corpus.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return str(path)


def _good(n: int = 100, disagreements: int = 10) -> tuple[list[bool], list[bool]]:
    human = [i % 2 == 0 for i in range(n)]
    judge = [(not h) if i % (n // disagreements) == 0 else h for i, h in enumerate(human)]
    return judge, human


def test_calibrated_corpus_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    judge, human = _good()
    code = check_calibration.main(["--corpus", _corpus(tmp_path, judge, human)])
    assert code == 0
    assert "ok: kappa" in capsys.readouterr().out


def test_sub_threshold_corpus_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    human = [i % 2 == 0 for i in range(100)]
    judge = [(not h) if i % 20 < 9 else h for i, h in enumerate(human)]  # 55% agreement
    code = check_calibration.main(["--corpus", _corpus(tmp_path, judge, human)])
    assert code == 1
    assert "FAIL" in capsys.readouterr().err


def test_threshold_flag_is_honoured(tmp_path: Path) -> None:
    judge, human = _good()
    code = check_calibration.main(
        ["--corpus", _corpus(tmp_path, judge, human), "--min-kappa", "0.99"]
    )
    assert code == 1


def test_degenerate_single_class_corpus_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pairs = [True] * 60  # perfect agreement, meaningless kappa
    code = check_calibration.main(["--corpus", _corpus(tmp_path, pairs, pairs)])
    assert code == 1
    assert "undefined" in capsys.readouterr().err


def test_undersized_corpus_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    judge, human = _good(n=20, disagreements=2)
    code = check_calibration.main(["--corpus", _corpus(tmp_path, judge, human)])
    assert code == 1
    assert "undersized" in capsys.readouterr().err


def test_missing_corpus_is_usage_error(tmp_path: Path) -> None:
    code = check_calibration.main(["--corpus", str(tmp_path / "nope.json")])
    assert code == 2


def test_non_boolean_verdicts_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text(
        json.dumps({"pairs": [{"judgePassed": 1, "humanPassed": True}] * 40}),
        encoding="utf-8",
    )
    assert check_calibration.main(["--corpus", str(path)]) == 2


def test_committed_reference_corpus_clears_the_floor(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The disclosed fixture must itself pass, inside a sane band.

    Band, not exact value: the corpus is regenerated only deliberately,
    and a kappa of exactly 1.0 would mean somebody replaced the
    disclosed synthetic corpus with a rubber stamp.
    """
    code = check_calibration.main([])
    out = capsys.readouterr().out
    assert code == 0
    match = re.search(r"kappa: ([0-9.]+)", out)
    assert match is not None
    kappa = float(match.group(1))
    assert 0.60 <= kappa < 0.95
