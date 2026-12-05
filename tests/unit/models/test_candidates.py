"""Model portfolio behaviour (Gate 3, DECISIONS.md D-013)."""

from __future__ import annotations

import numpy as np
import pytest

from nvda_market_intelligence.features.build import FEATURE_COLUMNS
from nvda_market_intelligence.models.candidates import (
    CANDIDATES,
    LOGREG_C_GRID,
    SUPERVISED,
    UpRateBaseline,
    make_hgb,
    make_logreg,
)
from nvda_market_intelligence.models.evaluate import make_dataset

pytestmark = pytest.mark.unit


@pytest.fixture
def xy(make_bars):
    data = make_dataset(make_bars(400, seed=21))
    return data[list(FEATURE_COLUMNS)].to_numpy(), data["y"].to_numpy()


def test_baseline_uses_last_window_and_clips() -> None:
    y = np.array([0] * 100 + [1] * 45 + [0] * 15)
    est = UpRateBaseline().fit(np.zeros((160, 2)), y)
    assert est.p_up_ == pytest.approx(45 / 60)
    assert UpRateBaseline().fit(np.zeros((5, 1)), np.ones(5)).p_up_ == 0.95
    assert UpRateBaseline().fit(np.zeros((5, 1)), np.zeros(5)).p_up_ == 0.05
    assert UpRateBaseline(window=2).fit(np.zeros((3, 1)), [1, 0, 1]).p_up_ == 0.5


def test_baseline_rejects_no_labels() -> None:
    with pytest.raises(ValueError):
        UpRateBaseline().fit(np.zeros((0, 1)), np.array([]))


def test_baseline_direction_is_up_only_above_half() -> None:
    est = UpRateBaseline(window=2).fit(np.zeros((2, 1)), [1, 0])
    assert est.predict(np.zeros((3, 1))).tolist() == [0, 0, 0]


@pytest.mark.parametrize("name", list(CANDIDATES))
def test_probabilities_are_finite_and_in_unit_interval(xy, name: str) -> None:
    X, y = xy
    model = CANDIDATES[name]().fit(X[:300], y[:300])
    p = model.predict_proba(X[300:])
    assert p.shape == (len(X) - 300, 2)
    assert np.isfinite(p).all()
    assert ((p >= 0) & (p <= 1)).all()
    np.testing.assert_allclose(p.sum(axis=1), 1.0)
    np.testing.assert_array_equal(model.predict(X[300:]), (p[:, 1] > 0.5).astype(int))


@pytest.mark.parametrize("name", list(CANDIDATES))
def test_fits_are_deterministic(xy, name: str) -> None:
    X, y = xy
    a = CANDIDATES[name]().fit(X[:300], y[:300]).predict_proba(X[300:])
    b = CANDIDATES[name]().fit(X[:300], y[:300]).predict_proba(X[300:])
    np.testing.assert_array_equal(a, b)


def test_scaler_is_fitted_on_training_rows_only(xy) -> None:
    X, y = xy
    model = make_logreg().fit(X[:250], y[:250])
    scaler = model.named_steps["scale"]
    np.testing.assert_allclose(scaler.mean_, X[:250].mean(axis=0))
    assert not np.allclose(scaler.mean_, X.mean(axis=0))


def test_logreg_c_is_configurable_and_grid_is_fixed() -> None:
    assert make_logreg(C=1e-3).named_steps["clf"].C == 1e-3
    assert tuple(sorted(LOGREG_C_GRID)) == LOGREG_C_GRID
    assert len(set(LOGREG_C_GRID)) == len(LOGREG_C_GRID)


def test_strong_regularization_shrinks_toward_prior(xy) -> None:
    X, y = xy
    p = make_logreg(C=1e-6).fit(X, y).predict_proba(X)[:, 1]
    assert np.ptp(p) < 1e-3
    assert p.mean() == pytest.approx(y.mean(), abs=1e-3)


def test_hgb_has_a_fixed_seed() -> None:
    assert make_hgb().named_steps["clf"].random_state == 0


def test_supervised_set_excludes_the_baseline() -> None:
    assert set(SUPERVISED) <= set(CANDIDATES)
    assert "baseline_up_rate" not in SUPERVISED
