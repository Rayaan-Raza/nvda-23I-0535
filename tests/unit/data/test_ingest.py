"""Ingestion pipeline on synthetic multi-ticker sources (Gate 2)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from nvda_market_intelligence.data import build as build_cli
from nvda_market_intelligence.data.ingest import (
    DataPipelineError,
    DataValidationError,
    build_nvda_dataset,
    extract_ticker,
    read_source,
    sha256_file,
)
from nvda_market_intelligence.data.schema import CONTRACT_COLUMNS

pytestmark = pytest.mark.unit

HEADER = "date,open,high,low,close,volume,Name\n"

# Interleaved, deliberately unsorted multi-ticker source. AAA's last close (50.0)
# is higher than NVDA's first close, so any cross-ticker shift would show up.
MIXED = (
    HEADER
    + "2025-03-07,12.0,12.6,11.9,12.5,3000,NVDA\n"
    + "2025-03-06,49.0,51.0,48.0,50.0,100,AAA\n"
    + "2025-03-05,10.0,10.6,9.8,10.2,1000,NVDA\n"
    + "2025-03-06,10.2,12.1,10.1,12.0,0,NVDA\n"
    + "2025-03-07,50.0,52.0,49.0,51.0,200,AAA\n"
    + "2025-03-10,12.5,12.6,11.0,11.2,2500,NVDA\n"
    + "2025-03-05,,47.0,46.0,46.5,90,ZZZ\n"  # broken row in another ticker
)


def write_source(tmp_path: Path, text: str = MIXED) -> Path:
    path = tmp_path / "source.csv"
    path.write_bytes(text.encode("utf-8"))
    return path


def test_filter_happens_before_sort_and_keeps_only_nvda(tmp_path: Path) -> None:
    out = extract_ticker(read_source(write_source(tmp_path)))
    assert list(out.columns) == list(CONTRACT_COLUMNS)
    assert out["date"].tolist() == ["2025-03-05", "2025-03-06", "2025-03-07", "2025-03-10"]
    assert out["close"].tolist() == [10.2, 12.0, 12.5, 11.2]


def test_no_cross_ticker_contamination_in_next_session_alignment(tmp_path: Path) -> None:
    result = build_nvda_dataset(write_source(tmp_path), tmp_path / "nvda.csv")
    closes = result.frame["close"]
    nxt = closes.shift(-1)
    # Every "next close" must come from NVDA itself; the AAA/ZZZ closes never appear.
    assert set(nxt.dropna()) <= set(closes)
    assert not {46.5, 50.0, 51.0} & set(closes)
    assert pd.isna(nxt.iloc[-1])  # final NVDA row has no next session


def test_output_has_exact_contract_columns_and_types(tmp_path: Path) -> None:
    out_path = tmp_path / "nvda.csv"
    result = build_nvda_dataset(write_source(tmp_path), out_path)
    header = out_path.read_text(encoding="utf-8").splitlines()[0]
    assert header == "date,open,high,low,close,volume"
    assert "Name" not in result.frame.columns
    assert str(result.frame["volume"].dtype) == "int64"
    assert result.frame["volume"].tolist() == [1000, 0, 3000, 2500]  # zero volume kept


def test_output_is_byte_reproducible(tmp_path: Path) -> None:
    src = write_source(tmp_path)
    a = build_nvda_dataset(src, tmp_path / "a.csv")
    b = build_nvda_dataset(src, tmp_path / "b.csv")
    assert (tmp_path / "a.csv").read_bytes() == (tmp_path / "b.csv").read_bytes()
    assert a.manifest["output"]["sha256"] == b.manifest["output"]["sha256"]
    assert b"\r\n" not in (tmp_path / "a.csv").read_bytes()


def test_source_is_left_byte_identical(tmp_path: Path) -> None:
    src = write_source(tmp_path)
    before = (src.read_bytes(), sha256_file(src))
    build_nvda_dataset(src, tmp_path / "nvda.csv")
    assert (src.read_bytes(), sha256_file(src)) == before


def test_through_cutoff_is_inclusive(tmp_path: Path) -> None:
    result = build_nvda_dataset(
        write_source(tmp_path), tmp_path / "v1.csv", through=date(2025, 3, 6), snapshot_label="v1"
    )
    assert result.frame["date"].tolist() == ["2025-03-05", "2025-03-06"]
    assert result.manifest["snapshot"] == {
        "label": "v1",
        "through": "2025-03-06",
        "full_source_range": ["2025-03-05", "2025-03-10"],
    }


@pytest.mark.parametrize("cutoff", [date(2025, 3, 4), date(2025, 3, 11)])
def test_cutoff_outside_range_is_rejected(tmp_path: Path, cutoff: date) -> None:
    with pytest.raises(DataPipelineError, match="outside data range"):
        build_nvda_dataset(write_source(tmp_path), tmp_path / "x.csv", through=cutoff)


def test_invalid_nvda_row_aborts_without_writing_or_repairing(tmp_path: Path) -> None:
    bad = MIXED.replace(
        "2025-03-06,10.2,12.1,10.1,12.0,0,NVDA", "2025-03-06,10.2,12.1,10.1,,0,NVDA"
    )
    out_path = tmp_path / "nvda.csv"
    with pytest.raises(DataValidationError) as exc_info:
        build_nvda_dataset(write_source(tmp_path, bad), out_path)
    assert exc_info.value.report.counts_by_rule() == {"PRICE_NOT_FINITE": 1}
    assert not out_path.exists()


def test_duplicate_nvda_date_aborts(tmp_path: Path) -> None:
    dup = MIXED + "2025-03-07,12.1,12.6,11.9,12.4,3100,NVDA\n"
    with pytest.raises(DataValidationError) as exc_info:
        build_nvda_dataset(write_source(tmp_path, dup), tmp_path / "nvda.csv")
    assert exc_info.value.report.counts_by_rule() == {"DUPLICATE_DATE": 1}


def test_fractional_nvda_volume_aborts(tmp_path: Path) -> None:
    frac = MIXED.replace("3000,NVDA", "3000.5,NVDA")
    with pytest.raises(DataValidationError, match="VOLUME_INVALID"):
        build_nvda_dataset(write_source(tmp_path, frac), tmp_path / "nvda.csv")


def test_missing_ticker_is_an_error(tmp_path: Path) -> None:
    other = HEADER + "2025-03-06,49.0,51.0,48.0,50.0,100,AAA\n"
    with pytest.raises(DataPipelineError, match="not present"):
        build_nvda_dataset(write_source(tmp_path, other), tmp_path / "nvda.csv")


def test_wrong_source_schema_is_rejected(tmp_path: Path) -> None:
    six_cols = "date,open,high,low,close,volume\n2025-03-06,1,2,0.5,1.5,10\n"
    with pytest.raises(DataPipelineError, match="source columns"):
        build_nvda_dataset(write_source(tmp_path, six_cols), tmp_path / "nvda.csv")


def test_manifest_records_hashes_profile_and_lineage(tmp_path: Path) -> None:
    src = write_source(tmp_path)
    out_path = tmp_path / "nvda.csv"
    m = build_nvda_dataset(src, out_path).manifest
    assert m["source"]["sha256"] == sha256_file(src)
    assert m["output"]["sha256"] == sha256_file(out_path)
    assert m["output"]["rows"] == 4
    assert m["output"]["next_session_transitions"] == 3
    assert m["source"]["profile"]["tickers"] == 3
    assert m["source"]["profile"]["rows_with_incomplete_ohlc"] == 1  # the ZZZ row, not fixed
    assert m["transformation"]["price_adjustment_applied"] is False
    assert len(m["transformation"]["code_sha256"]) == 64
    assert m["validation"]["ok"] is True


def test_cli_writes_manifest_and_reads_params(tmp_path: Path) -> None:
    src = write_source(tmp_path)
    params = tmp_path / "params.yaml"
    params.write_text("snapshot:\n  label: v1   # first release\n  through: 2025-03-07\n")
    manifest = tmp_path / "m" / "manifest.json"
    code = build_cli.main(
        [
            "--source",
            str(src),
            "--output",
            str(tmp_path / "nvda.csv"),
            "--manifest",
            str(manifest),
            "--params",
            str(params),
        ]
    )
    assert code == 0
    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["snapshot"]["label"] == "v1"
    assert data["output"]["last_date"] == "2025-03-07"
    # LF on every OS: the manifest's md5 in dvc.lock must survive a git checkout.
    assert b"\r\n" not in manifest.read_bytes()


def test_cli_returns_2_and_writes_report_on_validation_failure(tmp_path: Path) -> None:
    bad = MIXED.replace("3000,NVDA", "-3000,NVDA")
    manifest = tmp_path / "manifest.json"
    code = build_cli.main(
        [
            "--source",
            str(write_source(tmp_path, bad)),
            "--output",
            str(tmp_path / "nvda.csv"),
            "--manifest",
            str(manifest),
        ]
    )
    assert code == 2
    assert not manifest.exists()
    report = json.loads((tmp_path / "validation_failure_report.json").read_text(encoding="utf-8"))
    assert report["counts_by_rule"] == {"VOLUME_INVALID": 1}
