"""Validator rules from the assignment README (Gate 2)."""

from __future__ import annotations

import math
from typing import Any

import pandas as pd
import pytest

from nvda_market_intelligence.data.schema import CONTRACT_COLUMNS
from nvda_market_intelligence.data.validate import Rule, validate_bars

pytestmark = pytest.mark.unit


def bar(d: str, o: Any = 10.0, h: Any = 11.0, lo: Any = 9.0, c: Any = 10.5, v: Any = 1000) -> dict:
    return {"date": d, "open": o, "high": h, "low": lo, "close": c, "volume": v}


def frame(*rows: dict) -> pd.DataFrame:
    # dtype=object keeps raw types (None, str, bool) exactly as a JSON snapshot would deliver them.
    return pd.DataFrame(list(rows), columns=list(CONTRACT_COLUMNS), dtype=object)


def rules(df: pd.DataFrame) -> set[str]:
    return set(validate_bars(df).counts_by_rule())


def test_clean_bars_with_weekend_and_holiday_gaps_pass() -> None:
    # Fri -> Mon (weekend) and Wed -> Fri (holiday) gaps are normal, not missing data.
    df = frame(bar("2025-03-07"), bar("2025-03-10"), bar("2025-03-12"), bar("2025-03-14"))
    report = validate_bars(df)
    assert report.ok, report.to_dict()
    assert report.n_rows == 4


def test_zero_volume_is_accepted() -> None:
    assert validate_bars(frame(bar("2025-03-07", v=0))).ok


def test_numpy_integer_volume_and_float_integral_volume_are_accepted() -> None:
    df = frame(bar("2025-03-07", v=1000.0), bar("2025-03-10", v=2000))
    assert validate_bars(df).ok


def test_ohlc_boundaries_equal_values_are_valid() -> None:
    # open == high, close == low, high == low (flat bar) are all permitted.
    df = frame(bar("2025-03-07", o=11.0, h=11.0, lo=9.0, c=9.0), bar("2025-03-10", 5, 5, 5, 5))
    assert validate_bars(df).ok


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        (bar("2025-03-07", c=None), Rule.PRICE_NOT_NUMERIC),
        (bar("2025-03-07", o="10.0"), Rule.PRICE_NOT_NUMERIC),
        (bar("2025-03-07", h=True), Rule.PRICE_NOT_NUMERIC),
        (bar("2025-03-07", c=math.nan), Rule.PRICE_NOT_FINITE),
        (bar("2025-03-07", h=math.inf), Rule.PRICE_NOT_FINITE),
        (bar("2025-03-07", lo=0.0), Rule.PRICE_NOT_POSITIVE),
        (bar("2025-03-07", o=-1.0, lo=-2.0), Rule.PRICE_NOT_POSITIVE),
        (bar("2025-03-07", h=10.2), Rule.OHLC_INCONSISTENT),  # high < close
        (bar("2025-03-07", o=12.0), Rule.OHLC_INCONSISTENT),  # open > high
        (bar("2025-03-07", lo=10.2), Rule.OHLC_INCONSISTENT),  # low > open
        (bar("2025-03-07", c=8.0), Rule.OHLC_INCONSISTENT),  # close < low
        (bar("2025-03-07", h=8.0, o=8.5, c=8.5), Rule.OHLC_INCONSISTENT),  # low > high
        (bar("2025-03-07", v=-1), Rule.VOLUME_INVALID),
        (bar("2025-03-07", v=10.5), Rule.VOLUME_INVALID),
        (bar("2025-03-07", v=None), Rule.VOLUME_INVALID),
        (bar("2025-03-07", v="1000"), Rule.VOLUME_INVALID),
        (bar("2025-03-07", v=math.nan), Rule.VOLUME_INVALID),
        (bar("2025-13-01"), Rule.INVALID_DATE),
        (bar("2025-02-30"), Rule.INVALID_DATE),
        (bar("07/03/2025"), Rule.INVALID_DATE),
        (bar("2025-03-07T00:00:00"), Rule.INVALID_DATE),
        (bar(None), Rule.INVALID_DATE),  # type: ignore[arg-type]
    ],
)
def test_each_invalid_bar_is_reported_with_its_rule(row: dict, expected: Rule) -> None:
    df = frame(bar("2025-03-06"), row)
    report = validate_bars(df)
    assert not report.ok
    assert expected.value in report.counts_by_rule(), report.to_dict()
    assert report.invalid_rows == (1,)


def test_duplicate_date_is_reported() -> None:
    df = frame(bar("2025-03-06"), bar("2025-03-07"), bar("2025-03-07", c=10.8))
    report = validate_bars(df)
    assert report.counts_by_rule() == {"DUPLICATE_DATE": 1}
    assert report.invalid_rows == (2,)


def test_unsorted_dates_are_reported() -> None:
    df = frame(bar("2025-03-07"), bar("2025-03-06"), bar("2025-03-10"))
    assert rules(df) == {"NOT_ASCENDING"}


@pytest.mark.parametrize(
    "columns",
    [
        ["date", "open", "high", "low", "close"],  # missing volume
        [*CONTRACT_COLUMNS, "Name"],  # extra column
        ["date", "high", "open", "low", "close", "volume"],  # wrong order
    ],
)
def test_wrong_schema_is_rejected_before_row_checks(columns: list[str]) -> None:
    df = pd.DataFrame([[None] * len(columns)], columns=columns)
    report = validate_bars(df)
    assert report.counts_by_rule() == {"SCHEMA_COLUMNS": 1}


def test_empty_frame_is_rejected() -> None:
    assert rules(frame()) == {"EMPTY"}


def test_validator_never_mutates_its_input() -> None:
    df = frame(bar("2025-03-07"), bar("2025-03-06", v=-5), bar("2025-03-06"))
    before = df.copy(deep=True)
    validate_bars(df)
    pd.testing.assert_frame_equal(df, before)


def test_multiple_issues_on_one_row_are_all_reported() -> None:
    report = validate_bars(frame(bar("2025-03-07", c=math.nan, v=-3)))
    assert report.counts_by_rule() == {"PRICE_NOT_FINITE": 1, "VOLUME_INVALID": 1}


def test_report_serializes_and_truncates() -> None:
    rows = [bar(f"2025-03-{d:02d}", v=-1) for d in range(1, 29)]
    report = validate_bars(frame(*rows))
    payload = report.to_dict(max_issues=5)
    assert payload["n_issues"] == 28
    assert len(payload["issues"]) == 5
    assert payload["issues_truncated"] is True
    assert payload["issues"][0]["rule"] == "VOLUME_INVALID"
