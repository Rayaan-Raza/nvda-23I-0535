"""Committed Gate 4 evidence is complete and internally consistent.

These read only files in the repository, so they run in every CI job. They
prove the model manifest, MLflow run export and promotion history agree, and
that the two runs trained on the two DVC data versions.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / "evidence"
DATA_SHA = {  # nvda.csv at the DVC data versions (DECISIONS.md D-011)
    "data-v1": "4f32dd795f7c8461dcae31b92011f9fd0009e8954c9dba4c927345a803221f11",
    "data-v2": "7d6111d0d9ec78b6b310038e1a65dd78ac76769dde5d3c96e46cdef531e17d48",
}


def _json(rel: str):
    return json.loads((EVIDENCE / rel).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def manifests() -> list[dict]:
    return [_json("manifests/runs/nvda-v1_manifest.json"), _json("manifests/model_manifest.json")]


@pytest.fixture(scope="module")
def export() -> dict:
    return _json("mlflow/runs_export.json")


def test_submission_points_at_the_model_manifest() -> None:
    sub = json.loads((ROOT / "submission.json").read_text(encoding="utf-8"))
    assert sub["model_manifest_path"] == "evidence/manifests/model_manifest.json"


def test_manifest_has_every_readme_field(manifests) -> None:
    for m in manifests:
        assert m["model_path"] and m["model_version"]
        assert re.fullmatch(r"[0-9a-f]{64}", m["model_sha256"])
        assert m["trained_through"] <= m["training"]["as_of"]
        assert m["data"]["sha256"] and m["data"]["dvc_rev"]
        assert m["mlflow"]["run_id"]
        assert m["validation"]["holdout_selected"]["brier"] > 0
        assert m["code"]["git_dirty"] is False


def test_runs_used_the_two_dvc_versions(manifests) -> None:
    for m in manifests:
        assert m["data"]["sha256"] == DATA_SHA[m["data"]["data_version"]]
    assert [m["data"]["data_version"] for m in manifests] == ["data-v1", "data-v2"]


def test_export_matches_manifests(manifests, export) -> None:
    runs = export["runs"]
    assert len(runs) >= 2
    by_id = {r["run_id"]: r for r in runs}
    for m in manifests:
        run = by_id[m["mlflow"]["run_id"]]
        assert run["status"] == "FINISHED"
        assert run["model_artifact_sha256_downloaded"] == m["model_sha256"]
        assert run["tags"]["data_sha256"] == m["data"]["sha256"]
        assert run["tags"]["dvc_rev"] == m["data"]["dvc_rev"]
        assert run["params"]["trained_through"] == m["trained_through"]
        assert {"model/model.joblib", "provenance/manifest.json"} <= {
            a["path"] for a in run["artifacts"]
        }


def test_active_pointer_and_history_identify_the_deployed_model(manifests, export) -> None:
    pointer = _json("manifests/active_model_pointer.json")
    active = manifests[-1]
    assert pointer["model_version"] == active["model_version"]
    assert pointer["model_sha256"] == active["model_sha256"]
    history = [
        json.loads(line)
        for line in (EVIDENCE / "manifests/promotion_history.jsonl").read_text().splitlines()
    ]
    assert history[-1]["model_version"] == pointer["model_version"]
    serving = {r["tags"]["model_version"]: r["tags"]["serving"] for r in export["runs"]}
    assert serving[active["model_version"]] == "active"
    assert all(
        v.startswith("superseded") for k, v in serving.items() if k != active["model_version"]
    )


def test_evidence_contains_no_credentials() -> None:
    for path in EVIDENCE.rglob("*.json*"):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"://[^/\s\"]*:[^/\s\"]*@", text), f"credential-like URI in {path}"
