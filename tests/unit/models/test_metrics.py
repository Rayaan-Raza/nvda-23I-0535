"""Metric math against hand-computed values (Gate 3)."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from nvda_market_intelligence.models.candidates import UpRateBaseline
from nvda_market_intelligence.models.metrics import (
    brier,
    calibration_table,
    classification_metrics,
    rolling_up_rate_baseline,
    skill_vs_baseline,
    valid_probability_mask,
)

pytestmark = pytest.mark.unit

Y = [1, 0, 1, 0]
P = [0.9, 0.2, 0.4, 0.5]


def test_brier_hand_computed() -> None:
    assert brier(Y, P) == pytest.approx((0.01 + 0.04 + 0.36 + 0.25) / 4)


def test_classification_metrics_hand_computed() -> None:
    m = classification_metrics(Y, P)
    # p > 0.5 is UP, so p = 0.5 is DOWN: predictions [1, 0, 0, 0]
    assert m["confusion"] == {"tn": 2, "fp": 0, "fn": 1, "tp": 1}
    assert m["accuracy"] == pytest.approx(0.75)
    assert m["balanced_accuracy"] == pytest.approx(0.5 * (1 / 2 + 2 / 2))
    assert m["coverage"] == 1.0
    assert m["predicted_up_share"] == pytest.approx(0.25)
    assert m["up_rate"] == pytest.approx(0.5)
    assert m["mean_p_up"] == pytest.approx(0.5)
    assert m["signed_calibration_error"] == pytest.approx(0.0)
    expected_ll = -np.mean([math.log(0.9), math.log(0.8), math.log(0.4), math.log(0.5)])
    assert m["log_loss"] == pytest.approx(expected_ll)


def test_balanced_accuracy_is_undefined_for_one_class() -> None:
    m = classification_metrics([1, 1, 1], [0.7, 0.4, 0.9])
    assert m["balanced_accuracy"] is None
    assert m["accuracy"] == pytest.approx(2 / 3)


def test_invalid_probabilities_reduce_coverage_and_are_penalized() -> None:
    y = [1, 0, 1, 0, 1]
    p = [0.8, float("nan"), 1.2, -0.1, 0.6]
    assert valid_probability_mask(p).tolist() == [True, False, False, False, True]
    m = classification_metrics(y, p)
    assert m["n"] == 2
    assert m["coverage"] == pytest.approx(2 / 5)
    assert m["brier"] == pytest.approx((0.04 + 0.16) / 2)
    assert m["brier_penalized"] == pytest.approx((0.04 + 0.16 + 3 * 1.0) / 5)


def test_eligible_counts_rows_never_scored() -> None:
    m = classification_metrics([1], [1.0], eligible=4)
    assert m["coverage"] == pytest.approx(0.25)
    assert m["brier_penalized"] == pytest.approx(3 / 4)


def test_no_valid_probability_scores_one() -> None:
    m = classification_metrics([1, 0], [float("inf"), float("nan")])
    assert m == {"n": 0, "eligible": 2, "coverage": 0.0, "brier_penalized": 1.0}


def test_shape_mismatch_raises() -> None:
    with pytest.raises(ValueError, match="shape"):
        brier([1, 0], [0.5])


def test_calibration_table_bins() -> None:
    y = [0, 1, 1, 0, 1]
    p = [0.05, 0.55, 0.58, 0.95, 1.0]
    table = calibration_table(y, p)
    assert [row["bin"] for row in table] == [[0.0, 0.1], [0.5, 0.6], [0.9, 1.0]]
    assert [row["n"] for row in table] == [1, 2, 2]
    assert table[1]["observed_up_rate"] == 1.0
    assert table[2]["mean_p_up"] == pytest.approx(0.975)


def test_rolling_baseline_small_window_by_hand() -> None:
    y = pd.Series([1, 1, 0, 1, 0, 0], dtype="Int64")
    got = rolling_up_rate_baseline(y, window=3, clip=(0.05, 0.95))
    assert math.isnan(got.iloc[0])
    assert got.iloc[1:].tolist() == pytest.approx([0.95, 0.95, 2 / 3, 2 / 3, 1 / 3])


def test_rolling_baseline_matches_clipped_last_60_definition() -> None:
    rng = np.random.default_rng(1)
    y = pd.Series(rng.integers(0, 2, 300))
    got = rolling_up_rate_baseline(y)
    for t in range(1, 300):
        history = y.iloc[max(0, t - 60) : t]
        assert got.iloc[t] == pytest.approx(min(max(history.mean(), 0.05), 0.95))


def test_baseline_estimator_agrees_with_rolling_baseline() -> None:
    rng = np.random.default_rng(2)
    y = pd.Series(rng.integers(0, 2, 200))
    rolling = rolling_up_rate_baseline(y)
    for t in (1, 30, 60, 61, 199):
        est = UpRateBaseline().fit(np.zeros((t, 1)), y.iloc[:t])
        assert est.p_up_ == pytest.approx(rolling.iloc[t])


def test_skill_vs_baseline() -> None:
    s = skill_vs_baseline(0.2, 0.25)
    assert s["brier_skill"] == pytest.approx(0.2)
    assert s["rubric_skill_points"] == pytest.approx(0.4)
    assert skill_vs_baseline(0.3, 0.25)["rubric_skill_points"] == 0.0
    assert skill_vs_baseline(0.0, 0.25)["rubric_skill_points"] == 2.0
    zero = skill_vs_baseline(0.0, 0.0)
    assert math.isnan(zero["brier_skill"])
    assert zero["rubric_skill_points"] == 2.0
