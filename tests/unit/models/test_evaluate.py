"""Leakage-safe chronological evaluation (Gate 3, DECISIONS.md D-013)."""

from __future__ import annotations

import itertools
import json

import numpy as np
import pandas as pd
import pytest

from nvda_market_intelligence.features.build import FEATURE_COLUMNS, WARMUP_ROWS
from nvda_market_intelligence.models import evaluate
from nvda_market_intelligence.models.candidates import LOGREG_C_GRID
from nvda_market_intelligence.models.evaluate import (
    _assert_causal,
    chronological_split,
    make_dataset,
    run_evaluation,
    select_model,
    summary_markdown,
    tune_logreg_c,
    walk_forward_folds,
)

pytestmark = pytest.mark.unit

SMALL = {"n_folds": 3, "min_train": 120}
PRICE = ["open", "high", "low", "close"]


@pytest.fixture(scope="module")
def bars(make_bars) -> pd.DataFrame:
    return make_bars(420, seed=4)


@pytest.fixture(scope="module")
def report(bars) -> dict:
    return run_evaluation(bars, **SMALL)


# ---- dataset -------------------------------------------------------------------


def test_dataset_drops_warmup_and_final_row_only(bars) -> None:
    data = make_dataset(bars)
    assert len(data) == len(bars) - WARMUP_ROWS - 1
    assert data["date"].iloc[0] == bars["date"].iloc[WARMUP_ROWS]
    assert data["date"].iloc[-1] == bars["date"].iloc[-2]
    assert data["y"].dtype == "int64"
    assert data[list(FEATURE_COLUMNS)].notna().all().all()
    assert (data["label_date"] > data["date"]).all()


# ---- splits and folds -------------------------------------------------------------


def test_chronological_split_is_ordered_and_complete() -> None:
    dev, hold = chronological_split(100, 0.2)
    assert dev.tolist() == list(range(80))
    assert hold.tolist() == list(range(80, 100))


@pytest.mark.parametrize("frac", [0.0, 1.0, -0.1])
def test_chronological_split_rejects_bad_fraction(frac: float) -> None:
    with pytest.raises(ValueError):
        chronological_split(100, frac)


def test_walk_forward_folds_expand_and_never_overlap() -> None:
    folds = walk_forward_folds(990, 5, 250)
    assert len(folds) == 5
    covered = np.concatenate([f.test for f in folds])
    assert covered.tolist() == list(range(250, 990))  # contiguous, disjoint, complete
    for prev, cur in itertools.pairwise(folds):
        assert len(cur.train) > len(prev.train)
    for f in folds:
        assert f.train.tolist() == list(range(f.test[0]))  # expanding from row 0
        assert f.train.max() < f.test.min()


def test_walk_forward_needs_enough_rows() -> None:
    with pytest.raises(ValueError):
        walk_forward_folds(100, 5, 99)


def test_causality_guard_rejects_immature_labels() -> None:
    data = pd.DataFrame(
        {
            "date": ["2025-01-02", "2025-01-03", "2025-01-06"],
            "label_date": ["2025-01-03", "2025-01-06", "2025-01-07"],
        }
    )
    assert _assert_causal(data, np.array([0]), np.array([1, 2])) == "2025-01-03"
    with pytest.raises(AssertionError, match="leakage"):
        _assert_causal(data, np.array([0, 1]), np.array([1, 2]))


# ---- selection ------------------------------------------------------------------


def test_selection_prefers_lower_brier_and_breaks_ties_to_logreg() -> None:
    assert select_model({"logreg": {"mean_brier": 0.25}, "hgb": {"mean_brier": 0.24}}) == "hgb"
    assert select_model({"logreg": {"mean_brier": 0.25}, "hgb": {"mean_brier": 0.25}}) == "logreg"


def test_c_tuning_returns_the_grid_argmin(bars) -> None:
    data = make_dataset(bars)
    X, y = data[list(FEATURE_COLUMNS)].to_numpy(), data["y"].to_numpy()
    folds = walk_forward_folds(300, 3, 120)
    best, scores = tune_logreg_c(X, y, folds)
    assert set(scores) == {repr(c) for c in LOGREG_C_GRID}
    assert best in LOGREG_C_GRID
    assert scores[repr(best)] == min(scores.values())


def test_c_tuning_breaks_ties_toward_smaller_c(monkeypatch) -> None:
    monkeypatch.setattr(evaluate, "_fit_predict", lambda *_a: np.full(2, 0.5))
    folds = [evaluate.Fold(0, np.arange(2), np.arange(2, 4))]
    best, _ = tune_logreg_c(np.zeros((4, 1)), np.array([0, 1, 0, 1]), folds)
    assert best == min(LOGREG_C_GRID)


# ---- full evaluation --------------------------------------------------------------


def test_every_fold_is_causal(report) -> None:
    for fold in report["folds"]:
        assert fold["max_train_label_date"] <= fold["test_dates"][0]
        assert fold["train_dates"][1] < fold["test_dates"][0]
    hold = report["holdout"]
    assert hold["max_train_label_date"] <= hold["dates"][0]
    assert report["folds"][-1]["test_dates"][1] < hold["dates"][0]


def test_report_records_protocol_and_choice(report) -> None:
    p = report["protocol"]
    assert p["holdout_used_for_selection"] is False
    assert p["logreg_selected_c"] in LOGREG_C_GRID
    assert report["selected_model"] in ("logreg", "hgb")
    assert set(report["holdout"]["metrics"]) == {
        "baseline_up_rate",
        "logreg",
        "hgb",
        "instructor_rolling_baseline",
    }
    for m in report["holdout"]["metrics"].values():
        assert m["coverage"] == 1.0
        assert 0.0 <= m["brier"] <= 1.0


def test_fit_calls_never_train_on_test_or_holdout_rows(bars, monkeypatch) -> None:
    """Spy on every fit: training rows always precede the rows being scored."""
    data = make_dataset(bars)
    X = data[list(FEATURE_COLUMNS)].to_numpy()
    position = {row.tobytes(): i for i, row in enumerate(X)}
    _, hold = chronological_split(len(data))
    hold_start = int(hold[0])
    calls: list[tuple[np.ndarray, np.ndarray]] = []
    real = evaluate._fit_predict

    def spy(factory, X_tr, y_tr, X_te):
        tr = np.array([position[r.tobytes()] for r in X_tr])
        te = np.array([position[r.tobytes()] for r in X_te])
        calls.append((tr, te))
        return real(factory, X_tr, y_tr, X_te)

    monkeypatch.setattr(evaluate, "_fit_predict", spy)
    run_evaluation(bars, **SMALL)
    assert calls
    for tr, te in calls:
        assert tr.max() < te.min()
        assert tr.max() < hold_start  # the holdout is never trained on
        if te.max() >= hold_start:  # only the final fits score the holdout ...
            assert tr.tolist() == list(range(hold_start))  # ... trained on all dev rows
            assert te.tolist() == hold.tolist()


def test_holdout_outcomes_cannot_change_selection(bars, report) -> None:
    """Rewrite every bar after the first holdout session: selection must not move."""
    data = make_dataset(bars)
    _, hold = chronological_split(len(data))
    first_hold_date = data["date"].iloc[hold[0]]
    mutated = bars.copy()
    later = mutated["date"] > first_hold_date
    rng = np.random.default_rng(123)
    mutated.loc[later, PRICE] = mutated.loc[later, PRICE].mul(
        rng.uniform(0.5, 1.5, later.sum()), axis=0
    )

    other = run_evaluation(mutated, **SMALL)
    assert other["selected_model"] == report["selected_model"]
    assert other["protocol"] == report["protocol"]
    assert other["folds"] == report["folds"]
    assert other["cv_summary"] == report["cv_summary"]
    assert other["holdout"]["metrics"] != report["holdout"]["metrics"]  # the mutation did bite


def test_evaluation_is_deterministic(bars, report) -> None:
    again = run_evaluation(bars, **SMALL)
    assert json.dumps(again, sort_keys=True) == json.dumps(report, sort_keys=True)


def test_report_is_json_serializable_and_summary_renders(report) -> None:
    json.dumps(report, allow_nan=False)
    md = summary_markdown(report)
    assert "Selected model" in md
    assert "instructor_rolling_baseline" in md


def test_cli_writes_three_lf_files(bars, tmp_path) -> None:
    data = tmp_path / "nvda.csv"
    bars.to_csv(data, index=False)
    out = {k: tmp_path / "out" / f"{k}.x" for k in ("report", "metrics", "summary")}
    argv = ["--data", str(data)] + [a for k, p in out.items() for a in (f"--{k}", str(p))]
    assert evaluate.main(argv) == 0
    for path in out.values():
        raw = path.read_bytes()
        assert raw and b"\r\n" not in raw
    metrics = json.loads(out["metrics"].read_text(encoding="utf-8"))
    assert metrics["selected_model"] in ("logreg", "hgb")
