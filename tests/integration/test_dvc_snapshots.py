"""Real-dataset and DVC retrieval checks (Gate 2).

These tests need the real source CSV. In CI it comes from `dvc pull`, which is
itself part of what is being proven. They are marked `integration`, and the CI
`data-dvc` job runs them after the pull. They are never skipped: a missing file
is a failure.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

from nvda_market_intelligence.data.ingest import build_nvda_dataset, read_source, sha256_file

pytestmark = [pytest.mark.integration, pytest.mark.slow]

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw" / "all_stocks_5yr.csv"
PROCESSED = ROOT / "data" / "processed" / "nvda.csv"
MANIFEST = ROOT / "data" / "manifests" / "nvda_dataset_manifest.json"

SOURCE_SHA256 = "6aea253cd19de60b568143991aaf1fa482456565c389205658d236e595e716cf"
EXPECTED = {
    "data-v1": {"rows": 1007, "first": "2013-02-08", "last": "2017-02-07"},
    "data-v2": {"rows": 1259, "first": "2013-02-08", "last": "2018-02-07"},
}


def run(*args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(args), cwd=cwd, capture_output=True, text=True, check=False)


def git(*args: str) -> str:
    git_exe = shutil.which("git")
    assert git_exe is not None, "git is required"
    result = run(git_exe, *args)
    assert result.returncode == 0, result.stderr
    return result.stdout


def manifest_at(rev: str) -> dict:
    return json.loads(git("show", f"{rev}:data/manifests/nvda_dataset_manifest.json"))


@pytest.fixture(scope="module")
def raw_present() -> Path:
    assert RAW.is_file(), "raw CSV missing: run `dvc pull` first"
    return RAW


def test_raw_source_is_the_verified_instructor_file(raw_present: Path) -> None:
    assert sha256_file(raw_present) == SOURCE_SHA256


def test_real_source_profile_matches_gate0_inspection(raw_present: Path) -> None:
    m = manifest_at("HEAD")
    profile = m["source"]["profile"]
    assert profile["rows"] == 619_040
    assert profile["tickers"] == 505
    assert profile["rows_with_incomplete_ohlc"] == 11
    assert profile["complete_rows_violating_ohlc"] == 12
    assert m["source"]["sha256"] == SOURCE_SHA256


def test_full_build_matches_expected_counts_and_has_no_violations(
    raw_present: Path, tmp_path: Path
) -> None:
    result = build_nvda_dataset(raw_present, tmp_path / "nvda.csv")
    assert result.report.ok
    assert len(result.frame) == 1259
    assert result.frame["date"].iloc[0] == "2013-02-08"
    assert result.frame["date"].iloc[-1] == "2018-02-07"
    assert result.frame["date"].is_unique
    assert result.frame["date"].is_monotonic_increasing


def test_normalized_values_equal_the_source_nvda_rows_exactly(
    raw_present: Path, tmp_path: Path
) -> None:
    # Round-trip check: the normalized file must contain the source NVDA values
    # unchanged. No adjustment, rounding or repair.
    built = pd.read_csv(
        build_nvda_dataset(raw_present, tmp_path / "n.csv").manifest["output"]["path"]
    )
    src = read_source(raw_present)
    src = src.loc[src["Name"] == "NVDA"].sort_values("date", kind="stable").reset_index(drop=True)
    for col in ("open", "high", "low", "close", "volume"):
        assert (built[col].to_numpy() == src[col].to_numpy()).all(), col
    assert built["date"].tolist() == src["date"].astype(str).tolist()


def test_committed_snapshot_is_reproducible_from_source(raw_present: Path, tmp_path: Path) -> None:
    # Rebuild the current (v2) snapshot and compare it byte-for-byte with the committed hash.
    committed = manifest_at("HEAD")
    rebuilt = build_nvda_dataset(raw_present, tmp_path / "nvda.csv")
    assert rebuilt.manifest["output"]["sha256"] == committed["output"]["sha256"]
    assert (
        rebuilt.manifest["transformation"]["code_sha256"]
        == (committed["transformation"]["code_sha256"])
    )


def test_workspace_matches_dvc_lock() -> None:
    result = run(sys.executable, "-m", "dvc", "status", "--quiet")
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("tag", sorted(EXPECTED))
def test_each_snapshot_is_retrievable_from_the_in_repo_remote(tag: str, tmp_path: Path) -> None:
    # `dvc get` clones the repository at the tag and pulls from that revision's
    # configured remote. This is exactly what an evaluator would do.
    out = tmp_path / f"{tag}.csv"
    result = run(
        sys.executable,
        "-m",
        "dvc",
        "get",
        str(ROOT),
        "data/processed/nvda.csv",
        "--rev",
        tag,
        "-o",
        str(out),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    m = manifest_at(tag)
    assert sha256_file(out) == m["output"]["sha256"]
    frame = pd.read_csv(out)
    assert list(frame.columns) == ["date", "open", "high", "low", "close", "volume"]
    exp = EXPECTED[tag]
    assert (len(frame), frame["date"].iloc[0], frame["date"].iloc[-1]) == (
        exp["rows"],
        exp["first"],
        exp["last"],
    )
    assert m["snapshot"]["label"] == tag.removeprefix("data-")


def test_v2_only_appends_sessions_to_v1() -> None:
    v1, v2 = manifest_at("data-v1"), manifest_at("data-v2")
    assert v1["source"]["sha256"] == v2["source"]["sha256"]  # same immutable source
    assert v1["output"]["sha256"] != v2["output"]["sha256"]  # a real version change
    assert v2["output"]["rows"] - v1["output"]["rows"] == 252
    assert v1["snapshot"]["through"] == "2017-02-07"
    assert v2["snapshot"]["through"] is None
