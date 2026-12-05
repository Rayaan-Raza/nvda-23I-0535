"""Probability and classification metrics used in evaluation and, later, in the quality gate.

Brier score is the primary metric, because the instructor's replay skill is
Brier-based. Accuracy and balanced accuracy are reported alongside it.
Balanced accuracy is None when only one class is present, because it is
undefined there.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from nvda_market_intelligence.models.candidates import BASELINE_CLIP, BASELINE_WINDOW


def _arrays(y: Any, p: Any) -> tuple[np.ndarray, np.ndarray]:
    ya = np.asarray(y, dtype=float)
    pa = np.asarray(p, dtype=float)
    if ya.shape != pa.shape:
        raise ValueError(f"shape mismatch y{ya.shape} p{pa.shape}")
    return ya, pa


def valid_probability_mask(p: Any) -> np.ndarray:
    pa = np.asarray(p, dtype=float)
    return np.isfinite(pa) & (pa >= 0.0) & (pa <= 1.0)


def brier(y: Any, p: Any) -> float:
    ya, pa = _arrays(y, p)
    return float(np.mean((pa - ya) ** 2))


def classification_metrics(y: Any, p: Any, *, eligible: int | None = None) -> dict[str, Any]:
    """Metrics over rows with a valid probability.

    Coverage is the share of eligible rows that received a valid probability.
    `brier_penalized` scores missing or invalid rows as loss 1, as the
    instructor's replay scoring does.
    """
    ya, pa = _arrays(y, p)
    mask = valid_probability_mask(pa)
    n_eligible = len(ya) if eligible is None else eligible
    yv, pv = ya[mask], pa[mask]
    n = int(mask.sum())
    if n == 0:
        return {"n": 0, "eligible": n_eligible, "coverage": 0.0, "brier_penalized": 1.0}

    pred = (pv > 0.5).astype(int)
    yi = yv.astype(int)
    tp = int(((pred == 1) & (yi == 1)).sum())
    tn = int(((pred == 0) & (yi == 0)).sum())
    fp = int(((pred == 1) & (yi == 0)).sum())
    fn = int(((pred == 0) & (yi == 1)).sum())
    both_classes = (yi == 1).any() and (yi == 0).any()
    balanced = 0.5 * (tp / (tp + fn) + tn / (tn + fp)) if both_classes else None
    eps = 1e-15
    pc = np.clip(pv, eps, 1 - eps)
    sq = (pv - yv) ** 2
    missing = n_eligible - n
    return {
        "n": n,
        "eligible": n_eligible,
        "coverage": n / n_eligible if n_eligible else 0.0,
        "brier": float(sq.mean()),
        "brier_penalized": float((sq.sum() + missing * 1.0) / n_eligible),
        "log_loss": float(-np.mean(yv * np.log(pc) + (1 - yv) * np.log(1 - pc))),
        "accuracy": float((pred == yi).mean()),
        "balanced_accuracy": None if balanced is None else float(balanced),
        "up_rate": float(yv.mean()),
        "mean_p_up": float(pv.mean()),
        "signed_calibration_error": float((yv - pv).mean()),
        "predicted_up_share": float(pred.mean()),
        "confusion": {"tn": tn, "fp": fp, "fn": fn, "tp": tp},
    }


def calibration_table(y: Any, p: Any, bins: int = 10) -> list[dict[str, Any]]:
    """Equal-width probability bins. Empty bins are omitted."""
    ya, pa = _arrays(y, p)
    edges = np.linspace(0.0, 1.0, bins + 1)
    idx = np.clip(np.digitize(pa, edges[1:-1], right=False), 0, bins - 1)
    rows = []
    for b in range(bins):
        m = idx == b
        if m.any():
            rows.append(
                {
                    "bin": [round(float(edges[b]), 2), round(float(edges[b + 1]), 2)],
                    "n": int(m.sum()),
                    "mean_p_up": float(pa[m].mean()),
                    "observed_up_rate": float(ya[m].mean()),
                }
            )
    return rows


def rolling_up_rate_baseline(
    y: pd.Series, window: int = BASELINE_WINDOW, clip: tuple[float, float] = BASELINE_CLIP
) -> pd.Series:
    """The instructor's per-event baseline, from labels matured before each row.

    At session t, the most recent observable label is y[t-1], which needs
    close[t]. The baseline is therefore the clipped mean of y[t-window .. t-1].
    The first row has no history and gets NaN.
    """
    history = y.astype("float64").shift(1)
    rate = history.rolling(window, min_periods=1).mean()
    return rate.clip(*clip)


def skill_vs_baseline(model_brier: float, baseline_brier: float) -> dict[str, float]:
    """Brier skill score, and the replay rubric's points: 2 * clamp(1 - m/b, 0, 1)."""
    if baseline_brier == 0:
        points = 2.0 if model_brier == 0 else 0.0
        return {"brier_skill": math.nan, "rubric_skill_points": points}
    skill = 1.0 - model_brier / baseline_brier
    return {"brier_skill": skill, "rubric_skill_points": 2.0 * min(max(skill, 0.0), 1.0)}
