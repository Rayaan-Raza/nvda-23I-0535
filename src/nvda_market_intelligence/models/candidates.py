"""The fixed, small model portfolio compared in chronological evaluation (DECISIONS.md D-013).

* `baseline_up_rate` is the instructor's scoring baseline: the UP fraction over
  up to the latest 60 labelled transitions, clipped to [0.05, 0.95]. It is a
  benchmark, not a supervised model.
* `logreg`: StandardScaler + L2 logistic regression. Simple, calibrated-ish, and
  compact to reload.
* `hgb`: a conservatively regularized HistGradientBoostingClassifier, as one
  non-linear challenger.

Hyperparameters are fixed up front, except logreg's C, which is picked from
the fixed LOGREG_C_GRID by walk-forward Brier on development folds. Nothing is
ever tuned on the final holdout. Each candidate is a scikit-learn Pipeline, so
preprocessing is fitted inside every training fold only.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

import numpy as np
from sklearn.base import BaseEstimator, ClassifierMixin
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

BASELINE_WINDOW: Final = 60
BASELINE_CLIP: Final = (0.05, 0.95)
RANDOM_STATE: Final = 0


class UpRateBaseline(ClassifierMixin, BaseEstimator):
    """Predicts the clipped UP rate of the last `window` training labels for every row.

    It matches the instructor's scoring baseline when the training labels are
    the matured labels visible at prediction time.
    """

    def __init__(self, window: int = BASELINE_WINDOW, clip: tuple[float, float] = BASELINE_CLIP):
        self.window = window
        self.clip = clip

    def fit(self, X: Any, y: Any) -> UpRateBaseline:
        labels = np.asarray(y, dtype=float)
        if labels.size == 0:
            raise ValueError("UpRateBaseline needs at least one label")
        rate = float(labels[-self.window :].mean())
        self.p_up_ = float(np.clip(rate, *self.clip))
        self.classes_ = np.array([0, 1])
        self.n_features_in_ = np.asarray(X).shape[1] if np.ndim(X) == 2 else 0
        return self

    def predict_proba(self, X: Any) -> np.ndarray:
        n = len(X)
        return np.column_stack([np.full(n, 1.0 - self.p_up_), np.full(n, self.p_up_)])

    def predict(self, X: Any) -> np.ndarray:
        return (self.predict_proba(X)[:, 1] > 0.5).astype(int)


# Inverse L2 strength, chosen by mean walk-forward Brier on DEVELOPMENT folds
# only (never the holdout). On the Gate 3 data, smaller C (stronger
# shrinkage toward the long-run UP rate) gave better out-of-sample Brier.
LOGREG_C_GRID: Final = (1e-4, 1e-3, 1e-2, 1e-1, 1.0)
# Used only when no tuned value is supplied (e.g. unit tests); evaluation passes the tuned C.
LOGREG_DEFAULT_C: Final = 1e-2


def make_logreg(C: float = LOGREG_DEFAULT_C) -> Pipeline:
    return Pipeline(
        [
            ("scale", StandardScaler()),
            ("clf", LogisticRegression(C=C, max_iter=2000)),
        ]
    )


def make_hgb() -> Pipeline:
    return Pipeline(
        [
            (
                "clf",
                HistGradientBoostingClassifier(
                    learning_rate=0.03,
                    max_iter=150,
                    max_depth=3,
                    min_samples_leaf=40,
                    l2_regularization=1.0,
                    early_stopping=False,
                    random_state=RANDOM_STATE,
                ),
            )
        ]
    )


def make_baseline() -> UpRateBaseline:
    return UpRateBaseline()


CANDIDATES: Final[dict[str, Callable[[], Any]]] = {
    "baseline_up_rate": make_baseline,
    "logreg": make_logreg,
    "hgb": make_hgb,
}
SUPERVISED: Final = ("logreg", "hgb")
