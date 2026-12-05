"""Build the normalized six-column NVDA dataset from the multi-ticker source CSV.

Order of operations (DECISIONS.md D-001 and D-011):

1. Hash the immutable source file (SHA-256) before reading it.
2. Read the file, with every column type stated explicitly.
3. Filter `Name == "NVDA"` before anything else. No shift, rolling window or
   label is ever computed on the mixed-ticker frame.
4. Sort by date (stable), drop the ticker column, keep the six contract columns.
5. Validate. Any violation aborts the build. Nothing is silently repaired.
6. Optionally cut the series at an inclusive `through` date (snapshot versioning).
7. Write the CSV deterministically (LF, fixed column order, no index).
8. Re-hash the source to prove it was not modified, then emit a manifest.

No price adjustment is applied: the supplied OHLC basis is used as delivered.
"""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from nvda_market_intelligence.data import schema
from nvda_market_intelligence.data.validate import ValidationReport, validate_bars

_CHUNK = 1 << 20
_CODE_FILES = ("schema.py", "validate.py", "ingest.py")


class DataPipelineError(RuntimeError):
    """Raised when the source data cannot be turned into a valid dataset."""


class DataValidationError(DataPipelineError):
    def __init__(self, report: ValidationReport) -> None:
        self.report = report
        super().__init__(f"validation failed: {report.counts_by_rule()}")


@dataclass(frozen=True, slots=True)
class BuildResult:
    frame: pd.DataFrame
    report: ValidationReport
    manifest: dict[str, Any]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def transform_code_sha256() -> str:
    """Hash of the transformation source code. Recorded so a manifest identifies the logic."""
    digest = hashlib.sha256()
    here = Path(__file__).resolve().parent
    for name in _CODE_FILES:
        digest.update(name.encode())
        digest.update((here / name).read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def read_source(path: Path) -> pd.DataFrame:
    """Read the supplied multi-ticker CSV with every column type stated explicitly."""
    frame = pd.read_csv(
        path,
        dtype={
            "date": "string",
            "open": "float64",
            "high": "float64",
            "low": "float64",
            "close": "float64",
            "volume": "float64",  # float to tolerate gaps in other tickers; checked later
            schema.TICKER_COLUMN: "string",
        },
        keep_default_na=True,
    )
    columns = tuple(frame.columns)
    if columns != schema.SOURCE_COLUMNS:
        raise DataPipelineError(
            f"source columns {list(columns)} != expected {list(schema.SOURCE_COLUMNS)}"
        )
    return frame


def profile_source(frame: pd.DataFrame) -> dict[str, Any]:
    """Describe the full multi-ticker file. Informational only; other tickers are never fixed."""
    prices = frame[list(schema.PRICE_COLUMNS)]
    complete = prices.notna().all(axis=1)
    c = frame.loc[complete]
    ohlc_bad = ~(
        (c["low"] <= c["open"])
        & (c["open"] <= c["high"])
        & (c["low"] <= c["close"])
        & (c["close"] <= c["high"])
        & (c["low"] > 0)
    )
    return {
        "rows": len(frame),
        "tickers": int(frame[schema.TICKER_COLUMN].nunique()),
        "null_counts": {k: int(v) for k, v in frame.isna().sum().items()},
        "rows_with_incomplete_ohlc": int((~complete).sum()),
        "complete_rows_violating_ohlc": int(ohlc_bad.sum()),
        "note": "anomalies in other tickers are reported, not repaired, and never used",
    }


def extract_ticker(frame: pd.DataFrame, ticker: str = schema.TARGET_TICKER) -> pd.DataFrame:
    """Filter to one ticker, then sort by date (stable) and keep the six contract columns.

    This is the only function that touches the mixed-ticker frame. It does not
    shift, roll or label anything.
    """
    subset = frame.loc[frame[schema.TICKER_COLUMN] == ticker]
    if subset.empty:
        raise DataPipelineError(f"ticker {ticker!r} not present in source")
    subset = subset.sort_values("date", kind="stable")
    out = subset.loc[:, list(schema.CONTRACT_COLUMNS)].reset_index(drop=True)
    out["date"] = out["date"].astype(object)
    # Volume is integral in a valid file. Keep the floats until validation has proved that.
    return out


def _finalize_types(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    out["volume"] = out["volume"].astype(np.int64)
    return out


def to_csv_bytes(frame: pd.DataFrame) -> bytes:
    """Deterministic CSV encoding: fixed column order, LF endings, shortest float repr."""
    buffer = io.StringIO()
    frame.to_csv(buffer, index=False, lineterminator="\n", columns=list(schema.CONTRACT_COLUMNS))
    return buffer.getvalue().encode("utf-8")


def build_nvda_dataset(
    source: Path,
    output: Path,
    *,
    through: date | None = None,
    snapshot_label: str | None = None,
    path_root: Path | None = None,
) -> BuildResult:
    """Run the pipeline and write `output`. Raises DataValidationError on invalid NVDA bars."""
    source_sha_before = sha256_file(source)
    raw = read_source(source)
    profile = profile_source(raw)

    nvda = extract_ticker(raw)
    report = validate_bars(nvda)
    if not report.ok:
        raise DataValidationError(report)
    nvda = _finalize_types(nvda)

    full_first, full_last = str(nvda["date"].iloc[0]), str(nvda["date"].iloc[-1])
    if through is not None:
        cutoff = through.isoformat()
        if not full_first <= cutoff <= full_last:
            raise DataPipelineError(
                f"through={cutoff} outside data range {full_first}..{full_last}"
            )
        nvda = nvda.loc[nvda["date"] <= cutoff].reset_index(drop=True)

    payload = to_csv_bytes(nvda)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(payload)

    if sha256_file(source) != source_sha_before:
        raise DataPipelineError("source file changed during processing")

    def rel(p: Path) -> str:
        resolved = p.resolve()
        if path_root is not None and resolved.is_relative_to(path_root.resolve()):
            return resolved.relative_to(path_root.resolve()).as_posix()
        return p.as_posix()

    manifest: dict[str, Any] = {
        "dataset_schema_version": schema.DATASET_SCHEMA_VERSION,
        "snapshot": {
            "label": snapshot_label,
            "through": through.isoformat() if through else None,
            "full_source_range": [full_first, full_last],
        },
        "source": {
            "path": rel(source),
            "sha256": source_sha_before,
            "bytes": source.stat().st_size,
            "columns": list(schema.SOURCE_COLUMNS),
            "profile": profile,
        },
        "transformation": {
            "code_sha256": transform_code_sha256(),
            "steps": [
                "sha256 source",
                f"filter {schema.TICKER_COLUMN} == {schema.TARGET_TICKER!r} before any shift",
                "stable sort by date",
                "drop ticker column; keep six contract columns",
                "validate (abort on any violation; no repair)",
                "cast volume to int64",
                "inclusive date cutoff" if through else "no cutoff",
                "deterministic CSV (LF, no index)",
            ],
            "price_adjustment_applied": False,
            "rows_excluded_from_target_ticker": 0,
        },
        "output": {
            "path": rel(output),
            "sha256": sha256_bytes(payload),
            "bytes": len(payload),
            "rows": len(nvda),
            "columns": list(schema.CONTRACT_COLUMNS),
            "first_date": str(nvda["date"].iloc[0]),
            "last_date": str(nvda["date"].iloc[-1]),
            "next_session_transitions": max(len(nvda) - 1, 0),
            "final_row_unlabeled": True,
        },
        "validation": report.to_dict(),
    }
    return BuildResult(frame=nvda, report=report, manifest=manifest)
