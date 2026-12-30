"""Calibration statistics, verified against arithmetic done by hand."""

from __future__ import annotations

import pytest

from tracelab_server.evaluation.calibration import cohens_kappa, pearson


def test_pearson_matches_the_hand_computation() -> None:
    # x=[0,1,1,0], y=[0,1,0,0]: means .5/.25; sxy=.75... r = 1/sqrt(3).
    assert pearson([0, 1, 1, 0], [0, 1, 0, 0]) == pytest.approx(1 / 3**0.5)
    # Perfect linear relationship.
    assert pearson([0.0, 0.5, 1.0], [0.2, 0.4, 0.6]) == pytest.approx(1.0)
    # Perfect negative.
    assert pearson([0.0, 1.0], [1.0, 0.0]) == pytest.approx(-1.0)


def test_pearson_is_none_when_undefined() -> None:
    assert pearson([1.0], [1.0]) is None  # n < 2
    assert pearson([1.0, 1.0, 1.0], [0.0, 0.5, 1.0]) is None  # judge constant
    assert pearson([], []) is None


def test_kappa_matches_the_hand_computation() -> None:
    # po=3/4; marginals judge .5 pos, human .25 pos; pe=.5; kappa=(.75-.5)/.5=.5
    assert cohens_kappa([True, True, False, False], [True, False, False, False]) == 0.5
    # Chance-level agreement.
    assert cohens_kappa([True, False], [False, True]) == pytest.approx(-1.0)
    # Perfect agreement with both classes present.
    assert cohens_kappa([True, False], [True, False]) == 1.0


def test_kappa_is_none_when_chance_agreement_is_total() -> None:
    # Both sides all-pass: po=1, pe=1, kappa is 0/0 — undefined, not 1.
    assert cohens_kappa([True, True, True], [True, True, True]) is None
    assert cohens_kappa([], []) is None
