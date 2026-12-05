"""Causal, scale-free feature engineering (DECISIONS.md D-007).

Every feature for session t uses only bars dated <= t. All windows are trailing
(`rolling(n)` includes t and the n-1 sessions before it). There is no centered
window, back-fill or negative shift.

Every feature is a ratio, return or dispersion, so none depends on the price
level. Multiplying all prices by a constant (as a stock split does) leaves them
unchanged. The development CSV (2013-2018) and the replay bars (2025) differ in
price level by more than 10x because of the 2021 and 2024 splits; this feature
set is unaffected.

Warm-up: the first rows lack enough history for the longest window. Their
features are NaN and those rows are excluded from fitting, never imputed.
"""

from __future__ import annotations

import hashlib
import json
from typing import Final

import numpy as np
import pandas as pd

from nvda_market_intelligence.data.schema import CONTRACT_COLUMNS

FEATURE_SCHEMA_VERSION: Final = "nvda-features/1.0"

RETURN_LAGS: Final = (1, 2, 5, 10)
VOL_WINDOWS: Final = (5, 10, 20)
SMA_WINDOWS: Final = (5, 10, 20)
VOLUME_WINDOW: Final = 20

FEATURE_COLUMNS: Final[tuple[str, ...]] = (
    *(f"ret_{k}" for k in RETURN_LAGS),
    "intraday_ret",
    "range_pct",
    "close_loc",
    "gap",
    *(f"vol_{n}" for n in VOL_WINDOWS),
    *(f"sma_ratio_{n}" for n in SMA_WINDOWS),
    "rel_volume_20",
)

# Number of leading rows with at least one undefined feature: the 20-session
# volatility of 1-session returns needs 21 closes, so rows 0..19 are warm-up.
WARMUP_ROWS: Final = max(VOL_WINDOWS)


def feature_schema_hash() -> str:
    """Stable fingerprint of the feature contract, recorded with every model."""
    spec = {
        "version": FEATURE_SCHEMA_VERSION,
        "columns": list(FEATURE_COLUMNS),
        "return_lags": list(RETURN_LAGS),
        "vol_windows": list(VOL_WINDOWS),
        "sma_windows": list(SMA_WINDOWS),
        "volume_window": VOLUME_WINDOW,
    }
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()


def build_features(bars: pd.DataFrame) -> pd.DataFrame:
    """Compute features for each bar. Returns `date` plus FEATURE_COLUMNS, same row order."""
    missing = [c for c in CONTRACT_COLUMNS if c not in bars.columns]
    if missing:
        raise ValueError(f"bars missing columns: {missing}")
    dates = bars["date"].astype(str)
    if not dates.is_monotonic_increasing or not dates.is_unique:
        raise ValueError("bars must be sorted by unique ascending date")

    o = bars["open"].astype("float64")
    h = bars["high"].astype("float64")
    lo = bars["low"].astype("float64")
    c = bars["close"].astype("float64")
    v = bars["volume"].astype("float64")
    prev_c = c.shift(1)

    out = pd.DataFrame({"date": dates.to_numpy()}, index=bars.index)
    for k in RETURN_LAGS:
        out[f"ret_{k}"] = c / c.shift(k) - 1.0
    out["intraday_ret"] = c / o - 1.0
    out["range_pct"] = (h - lo) / c
    span = h - lo
    out["close_loc"] = np.where(span > 0, (c - lo) / span.where(span > 0, 1.0), 0.5)
    out["gap"] = o / prev_c - 1.0

    ret_1 = out["ret_1"]
    for n in VOL_WINDOWS:
        out[f"vol_{n}"] = ret_1.rolling(n, min_periods=n).std(ddof=1)
    for n in SMA_WINDOWS:
        out[f"sma_ratio_{n}"] = c / c.rolling(n, min_periods=n).mean() - 1.0

    # Relative activity: log of today's volume versus the trailing 20-session
    # median. The +1 keeps zero-volume sessions (allowed by the contract) finite.
    med = v.rolling(VOLUME_WINDOW, min_periods=VOLUME_WINDOW).median()
    out["rel_volume_20"] = np.log((v + 1.0) / (med + 1.0))

    return out.loc[:, ["date", *FEATURE_COLUMNS]]
