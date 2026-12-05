"""Gate 3 checks on the real DVC-tracked NVDA dataset.

The CI `data-dvc` job runs these after `dvc pull`. A missing dataset is a
failure, never a skip.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from nvda_market_intelligence.features.build import FEATURE_COLUMNS, WARMUP_ROWS, build_features
from nvda_market_intelligence.features.labels import make_labels
from nvda_market_intelligence.models.evaluate import make_dataset, run_evaluation

pytestmark = [pytest.mark.integration, pytest.mark.slow]

ROOT = Path(__file__).resolve().parents[2]
PROCESSED = ROOT / "data" / "processed" / "nvda.csv"
REPORTS = ROOT / "reports" / "evaluation"


@pytest.fixture(scope="module")
def bars() -> pd.DataFrame:
    assert PROCESSED.is_file(), "processed dataset missing: run `dvc pull` first"
    return pd.read_csv(PROCESSED, dtype={"date": str})


@pytest.fixture(scope="module")
def fresh_report(bars) -> dict:
    return run_evaluation(bars)


def test_real_label_counts(bars) -> None:
    labels = make_labels(bars["close"])
    assert labels.notna().sum() == 1258
    assert int((labels == 1).sum()) == 680
    assert int((labels == 0).sum()) == 578
    close = bars["close"].to_numpy()
    assert int((close[1:] == close[:-1]).sum()) == 12  # ties, all labelled DOWN


def test_real_features_are_finite_after_warmup(bars) -> None:
    feats = build_features(bars)[list(FEATURE_COLUMNS)]
    assert np.isfinite(feats.iloc[WARMUP_ROWS:].to_numpy()).all()


def test_real_usable_rows(bars) -> None:
    data = make_dataset(bars)
    assert len(data) == 1259 - WARMUP_ROWS - 1 == 1238
    assert int(data["y"].sum()) == 670


def test_committed_reports_reproduce(fresh_report) -> None:
    committed = json.loads((REPORTS / "metrics.json").read_text(encoding="utf-8"))
    assert fresh_report["selected_model"] == committed["selected_model"]
    for name, value in committed["holdout_brier"].items():
        assert fresh_report["holdout"]["metrics"][name]["brier"] == pytest.approx(value, abs=1e-6)
    for name, value in committed["cv_mean_brier"].items():
        assert fresh_report["cv_summary"][name]["mean_brier"] == pytest.approx(value, abs=1e-6)
    report = json.loads((REPORTS / "evaluation_report.json").read_text(encoding="utf-8"))
    assert report["protocol"]["logreg_selected_c"] == fresh_report["protocol"]["logreg_selected_c"]
    assert report["protocol"]["holdout_used_for_selection"] is False


def test_holdout_is_the_latest_fifth(fresh_report) -> None:
    hold = fresh_report["holdout"]
    assert hold["rows"] == 248
    assert hold["dates"] == ["2017-02-13", "2018-02-06"]
    assert fresh_report["folds"][-1]["test_dates"][1] < hold["dates"][0]
