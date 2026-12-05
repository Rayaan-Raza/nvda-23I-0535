"""Validation of market bars against the assignment's data contract.

`validate_bars` is a pure function. It never modifies, drops, reorders or
"repairs" input. It only reports what is wrong. The caller decides what to do:
the offline pipeline aborts, and the replay agent (Gate 6) abstains with
`INVALID_DATA` and keeps the raw snapshot.

Rules, from the README's validation table:

* date   : valid ISO `YYYY-MM-DD`, unique, strictly ascending. Weekend and
           holiday gaps are normal and are NOT reported.
* open   : finite, positive, within [low, high]
* high   : >= open, close and low
* low    : <= open, close and high; positive
* close  : finite, positive, within [low, high]
* volume : nonnegative integer. Zero is allowed. Negative or fractional
           values are invalid.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Any

import pandas as pd

from nvda_market_intelligence.data.schema import CONTRACT_COLUMNS, PRICE_COLUMNS

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class Rule(StrEnum):
    SCHEMA_COLUMNS = "SCHEMA_COLUMNS"
    EMPTY = "EMPTY"
    INVALID_DATE = "INVALID_DATE"
    DUPLICATE_DATE = "DUPLICATE_DATE"
    NOT_ASCENDING = "NOT_ASCENDING"
    PRICE_NOT_NUMERIC = "PRICE_NOT_NUMERIC"
    PRICE_NOT_FINITE = "PRICE_NOT_FINITE"
    PRICE_NOT_POSITIVE = "PRICE_NOT_POSITIVE"
    OHLC_INCONSISTENT = "OHLC_INCONSISTENT"
    VOLUME_INVALID = "VOLUME_INVALID"


@dataclass(frozen=True, slots=True)
class Issue:
    rule: Rule
    row: int | None  # 0-based position in the validated frame; None for frame-level issues
    date: str | None
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {"rule": self.rule.value, "row": self.row, "date": self.date, "detail": self.detail}


@dataclass(frozen=True, slots=True)
class ValidationReport:
    n_rows: int
    issues: tuple[Issue, ...] = field(default_factory=tuple)

    @property
    def ok(self) -> bool:
        return not self.issues

    @property
    def invalid_rows(self) -> tuple[int, ...]:
        return tuple(sorted({i.row for i in self.issues if i.row is not None}))

    def counts_by_rule(self) -> dict[str, int]:
        return dict(sorted(Counter(i.rule.value for i in self.issues).items()))

    def to_dict(self, max_issues: int = 200) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "n_rows": self.n_rows,
            "n_issues": len(self.issues),
            "n_invalid_rows": len(self.invalid_rows),
            "counts_by_rule": self.counts_by_rule(),
            "issues": [i.to_dict() for i in self.issues[:max_issues]],
            "issues_truncated": len(self.issues) > max_issues,
        }


def _iso_date(value: Any) -> str | None:
    """Return the canonical ISO string for a strict date value, or None if invalid."""
    if isinstance(value, datetime | pd.Timestamp):
        return None  # Timestamps carry a time part; the contract wants plain dates.
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str) or not _ISO_DATE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def _is_real_number(value: Any) -> bool:
    # bool is a subclass of int but is never a valid price or volume.
    return isinstance(value, int | float) and not isinstance(value, bool)


def _python_scalar(value: Any) -> Any:
    """Convert numpy scalars to Python scalars. Leave everything else untouched."""
    item = getattr(value, "item", None)
    if callable(item) and type(value).__module__ == "numpy":
        return item()
    return value


def validate_bars(frame: pd.DataFrame) -> ValidationReport:
    """Validate bars in their given order. Returns every rule violation found."""
    columns = tuple(str(c) for c in frame.columns)
    if columns != CONTRACT_COLUMNS:
        return ValidationReport(
            n_rows=len(frame),
            issues=(
                Issue(
                    Rule.SCHEMA_COLUMNS,
                    None,
                    None,
                    f"expected columns {list(CONTRACT_COLUMNS)}, got {list(columns)}",
                ),
            ),
        )
    if frame.empty:
        return ValidationReport(n_rows=0, issues=(Issue(Rule.EMPTY, None, None, "no rows"),))

    issues: list[Issue] = []
    seen_dates: set[str] = set()
    previous: str | None = None

    records = frame.to_dict(orient="records")
    for row, raw in enumerate(records):
        rec = {k: _python_scalar(v) for k, v in raw.items()}

        # ---- date --------------------------------------------------------------
        iso = _iso_date(rec["date"])
        if iso is None:
            issues.append(Issue(Rule.INVALID_DATE, row, None, f"invalid date {rec['date']!r}"))
        else:
            if iso in seen_dates:
                issues.append(Issue(Rule.DUPLICATE_DATE, row, iso, "date already present"))
            elif previous is not None and iso < previous:
                issues.append(Issue(Rule.NOT_ASCENDING, row, iso, f"follows {previous}"))
            seen_dates.add(iso)
            previous = iso if previous is None or iso > previous else previous

        # ---- prices ------------------------------------------------------------
        prices_ok = True
        for col in PRICE_COLUMNS:
            value = rec[col]
            if not _is_real_number(value):
                issues.append(Issue(Rule.PRICE_NOT_NUMERIC, row, iso, f"{col}={value!r}"))
                prices_ok = False
            elif not math.isfinite(value):
                issues.append(Issue(Rule.PRICE_NOT_FINITE, row, iso, f"{col}={value!r}"))
                prices_ok = False
            elif value <= 0:
                issues.append(Issue(Rule.PRICE_NOT_POSITIVE, row, iso, f"{col}={value!r}"))
                prices_ok = False

        if prices_ok:
            o, h, lo, c = rec["open"], rec["high"], rec["low"], rec["close"]
            problems = [
                msg
                for bad, msg in (
                    (lo > h, "low > high"),
                    (not lo <= o <= h, "open outside [low, high]"),
                    (not lo <= c <= h, "close outside [low, high]"),
                )
                if bad
            ]
            if problems:
                detail = f"{'; '.join(problems)} (o={o}, h={h}, l={lo}, c={c})"
                issues.append(Issue(Rule.OHLC_INCONSISTENT, row, iso, detail))

        # ---- volume ------------------------------------------------------------
        vol = rec["volume"]
        if not (
            _is_real_number(vol) and math.isfinite(vol) and vol >= 0 and float(vol).is_integer()
        ):
            issues.append(Issue(Rule.VOLUME_INVALID, row, iso, f"volume={vol!r}"))

    return ValidationReport(n_rows=len(frame), issues=tuple(issues))
