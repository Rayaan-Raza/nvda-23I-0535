"""Next-session direction labels (Gate 3, DECISIONS.md D-001)."""

from __future__ import annotations

import pandas as pd
import pytest

from nvda_market_intelligence.features.labels import label_dates, make_labels

pytestmark = pytest.mark.unit


def test_hand_worked_five_sessions() -> None:
    # t:      0     1     2     3     4
    # close: 10 -> 11 -> 11 -> 10.5 -> 12
    # y:      1     0(tie) 0    1     <NA>
    labels = make_labels(pd.Series([10.0, 11.0, 11.0, 10.5, 12.0]))
    assert labels.dtype == "Int64"
    assert labels.iloc[:4].tolist() == [1, 0, 0, 1]
    assert labels.iloc[4] is pd.NA


def test_ties_are_down() -> None:
    labels = make_labels(pd.Series([5.0, 5.0, 5.0]))
    assert labels.iloc[:2].tolist() == [0, 0]


def test_strictly_higher_is_up_even_by_a_tiny_amount() -> None:
    labels = make_labels(pd.Series([100.0, 100.0 + 1e-9]))
    assert labels.iloc[0] == 1


def test_only_the_final_row_is_unlabeled() -> None:
    labels = make_labels(pd.Series(range(1, 50), dtype="float64"))
    assert labels.isna().sum() == 1
    assert labels.iloc[-1] is pd.NA


def test_single_row_has_no_label() -> None:
    assert make_labels(pd.Series([1.0])).isna().all()


def test_index_is_preserved() -> None:
    close = pd.Series([1.0, 2.0, 1.5], index=[10, 11, 12])
    assert make_labels(close).index.tolist() == [10, 11, 12]


def test_label_date_is_the_next_session() -> None:
    dates = pd.Series(["2025-03-07", "2025-03-10", "2025-03-11"])
    got = label_dates(dates)
    assert got.iloc[:2].tolist() == ["2025-03-10", "2025-03-11"]
    assert pd.isna(got.iloc[2])


def test_label_counts_match_a_direct_comparison(make_bars) -> None:
    bars = make_bars(400, seed=3)
    labels = make_labels(bars["close"])
    c = bars["close"].to_numpy()
    expected = (c[1:] > c[:-1]).astype(int)
    assert labels.iloc[:-1].astype(int).tolist() == expected.tolist()
    ties = int((c[1:] == c[:-1]).sum())
    assert ties > 0, "fixture should contain planted ties"
