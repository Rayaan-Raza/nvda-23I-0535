"""Causal, scale-free features (Gate 3, DECISIONS.md D-007, risk R1)."""

from __future__ import annotations

import inspect
import re

import numpy as np
import pandas as pd
import pytest

from nvda_market_intelligence.features import build as feature_module
from nvda_market_intelligence.features.build import (
    FEATURE_COLUMNS,
    WARMUP_ROWS,
    build_features,
    feature_schema_hash,
)

pytestmark = pytest.mark.unit

PRICE = ["open", "high", "low", "close"]


def test_output_shape_and_columns(make_bars) -> None:
    bars = make_bars(120)
    feats = build_features(bars)
    assert list(feats.columns) == ["date", *FEATURE_COLUMNS]
    assert len(feats) == len(bars)
    assert feats["date"].tolist() == bars["date"].tolist()


def test_warmup_rows_are_nan_and_later_rows_finite(make_bars) -> None:
    feats = build_features(make_bars(200))[list(FEATURE_COLUMNS)]
    assert feats.iloc[:WARMUP_ROWS].isna().any(axis=1).all()
    assert np.isfinite(feats.iloc[WARMUP_ROWS:].to_numpy()).all()


def test_hand_computed_values() -> None:
    bars = pd.DataFrame(
        {
            "date": [f"2025-01-{d:02d}" for d in range(2, 8)],
            "open": [10.0, 10.0, 11.0, 12.0, 11.0, 12.0],
            "high": [10.5, 11.5, 12.0, 12.5, 12.0, 13.0],
            "low": [9.5, 9.8, 10.8, 11.0, 10.5, 11.5],
            "close": [10.0, 11.0, 11.5, 11.2, 11.8, 12.5],
            "volume": [100, 200, 300, 400, 500, 600],
        }
    )
    f = build_features(bars).iloc[5]
    assert f["ret_1"] == pytest.approx(12.5 / 11.8 - 1)
    assert f["ret_2"] == pytest.approx(12.5 / 11.2 - 1)
    assert f["ret_5"] == pytest.approx(12.5 / 10.0 - 1)
    assert f["intraday_ret"] == pytest.approx(12.5 / 12.0 - 1)
    assert f["range_pct"] == pytest.approx((13.0 - 11.5) / 12.5)
    assert f["close_loc"] == pytest.approx((12.5 - 11.5) / (13.0 - 11.5))
    assert f["gap"] == pytest.approx(12.0 / 11.8 - 1)
    assert f["sma_ratio_5"] == pytest.approx(12.5 / np.mean([11.0, 11.5, 11.2, 11.8, 12.5]) - 1)
    rets = np.array([11.5 / 11.0, 11.2 / 11.5, 11.8 / 11.2, 12.5 / 11.8, 11.0 / 10.0]) - 1
    assert f["vol_5"] == pytest.approx(np.std(rets, ddof=1))


@pytest.mark.parametrize("cut", [WARMUP_ROWS, 60, 150, 239])
def test_future_rows_never_change_past_features(make_bars, cut: int) -> None:
    """Causality mutation test: alter, drop or append rows after `cut`."""
    bars = make_bars(240, seed=7)
    base = build_features(bars).iloc[: cut + 1]

    truncated = build_features(bars.iloc[: cut + 1])
    pd.testing.assert_frame_equal(truncated, base)

    mutated = bars.copy()
    later = mutated.index > cut
    mutated.loc[later, PRICE] *= 3.7
    mutated.loc[later, "volume"] = 1
    pd.testing.assert_frame_equal(build_features(mutated).iloc[: cut + 1], base)

    extra = make_bars(40, seed=99)
    extra["date"] = pd.bdate_range("2030-01-01", periods=40).strftime("%Y-%m-%d")
    appended = pd.concat([bars, extra], ignore_index=True)
    pd.testing.assert_frame_equal(build_features(appended).iloc[: cut + 1], base)


@pytest.mark.parametrize("factor", [10.0, 0.25, 1 / 40])
def test_features_survive_a_price_split(make_bars, factor: float) -> None:
    bars = make_bars(150, seed=11)
    split = bars.copy()
    split[PRICE] = split[PRICE] * factor
    a = build_features(bars)[list(FEATURE_COLUMNS)].to_numpy()
    b = build_features(split)[list(FEATURE_COLUMNS)].to_numpy()
    np.testing.assert_allclose(a, b, rtol=1e-9, atol=1e-12, equal_nan=True)


def test_volume_feature_is_relative(make_bars) -> None:
    bars = make_bars(150, seed=12)
    scaled = bars.copy()
    scaled["volume"] = scaled["volume"] * 4  # share-count change from a 4:1 split
    a = build_features(bars)["rel_volume_20"]
    b = build_features(scaled)["rel_volume_20"]
    np.testing.assert_allclose(a, b, atol=1e-5, equal_nan=True)


def test_flat_bar_and_zero_volume_stay_finite(make_bars) -> None:
    bars = make_bars(60, seed=5)
    bars.loc[40, PRICE] = bars.loc[39, "close"]  # high == low == open == close
    bars.loc[40:, "volume"] = 0
    f = build_features(bars).iloc[40:]
    assert f.loc[40, "close_loc"] == 0.5
    assert np.isfinite(f[list(FEATURE_COLUMNS)].to_numpy()).all()


@pytest.mark.parametrize(
    "mutate",
    [
        lambda b: b.iloc[::-1].reset_index(drop=True),
        lambda b: pd.concat([b, b.iloc[[-1]]], ignore_index=True),
        lambda b: b.drop(columns=["volume"]),
    ],
    ids=["unsorted", "duplicate-date", "missing-column"],
)
def test_rejects_bad_input(make_bars, mutate) -> None:
    with pytest.raises(ValueError):
        build_features(mutate(make_bars(50)))


def test_source_has_no_look_ahead_constructs() -> None:
    """Static guard: no back-fill, centered window or negative shift in feature code."""
    src = re.sub(r"\s+", "", inspect.getsource(feature_module))
    code = re.sub(r'""".*?"""', "", src, flags=re.S)  # docstrings may mention them
    for forbidden in ("bfill", "backfill", "center=True", "shift(-", "method='bfill'", "fillna("):
        assert forbidden not in code, forbidden


def test_schema_hash_is_stable() -> None:
    h = feature_schema_hash()
    assert re.fullmatch(r"[0-9a-f]{64}", h)
    assert feature_schema_hash() == h
