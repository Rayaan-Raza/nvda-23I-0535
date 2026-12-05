"""Shared test fixtures. Synthetic bars only: no test here reads real market data."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import pandas as pd
import pytest


def synthetic_bars(n: int = 300, seed: int = 0, start_price: float = 50.0) -> pd.DataFrame:
    """A random-walk OHLCV series that satisfies the data contract.

    Business-day dates, positive prices, high >= max(open, close) and
    low <= min(open, close), integer volume. Some exact ties in close are
    planted so tie handling is exercised.
    """
    rng = np.random.default_rng(seed)
    rets = rng.normal(0.0005, 0.02, n)
    close = start_price * np.exp(np.cumsum(rets))
    close[10::37] = np.roll(close, 1)[10::37]  # planted ties: close[t] == close[t-1]
    open_ = np.concatenate([[start_price], close[:-1]]) * np.exp(rng.normal(0, 0.005, n))
    high = np.maximum(open_, close) * (1 + rng.uniform(0, 0.02, n))
    low = np.minimum(open_, close) * (1 - rng.uniform(0, 0.02, n))
    volume = rng.integers(1_000_000, 5_000_000, n)
    dates = pd.bdate_range("2015-01-02", periods=n).strftime("%Y-%m-%d")
    return pd.DataFrame(
        {"date": dates, "open": open_, "high": high, "low": low, "close": close, "volume": volume}
    )


@pytest.fixture(scope="session")
def make_bars() -> Callable[..., pd.DataFrame]:
    return synthetic_bars
