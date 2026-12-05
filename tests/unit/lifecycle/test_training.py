"""Training provenance, MLflow logging and reload (Gate 4).

MLflow runs against a throwaway SQLite store in tmp_path, so these tests need
no server. The Compose MLflow server is exercised by the recorded Gate 4 runs.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import mlflow
import numpy as np
import pytest
from mlflow.tracking import MlflowClient

from nvda_market_intelligence.features.build import FEATURE_COLUMNS
from nvda_market_intelligence.lifecycle import train as train_mod
from nvda_market_intelligence.lifecycle.registry import ModelRegistry, sha256_bytes
from nvda_market_intelligence.lifecycle.train import (
    EXPERIMENT_NAME,
    fit_final_model,
    redact_uri,
    serialize,
    train_and_register,
)
from nvda_market_intelligence.models.evaluate import make_dataset

pytestmark = [pytest.mark.unit, pytest.mark.slow]

REQUIRED_MANIFEST_KEYS = {
    "model_version",
    "model_path",
    "model_sha256",
    "trained_through",
    "data",
    "validation",
    "mlflow",
    "feature_schema_sha256",
    "code",
    "environment",
}


@pytest.fixture(scope="module")
def lifecycle(tmp_path_factory, make_bars):
    """Initial run on a prefix snapshot, subsequent run on the full snapshot."""
    root = tmp_path_factory.mktemp("lifecycle")
    full = make_bars(460, seed=8)
    v1 = full.iloc[:380].reset_index(drop=True)
    paths = {}
    for name, frame in (("data-v1", v1), ("data-v2", full)):
        paths[name] = root / f"{name}.csv"
        frame.to_csv(paths[name], index=False, lineterminator="\n")
    uri = f"sqlite:///{(root / 'mlflow.db').as_posix()}"
    reg = ModelRegistry(root / "models")
    mp = pytest.MonkeyPatch()
    mp.chdir(root)  # the SQLite store's default artifact root is ./mlruns
    try:
        manifests = [
            train_and_register(
                frame,
                data_path=paths[name],
                data_version=name,
                dvc_rev=f"rev-{name}",
                registry=reg,
                tracking_uri=uri,
            )
            for name, frame in (("data-v1", v1), ("data-v2", full))
        ]
    finally:
        mp.undo()
    return {"root": root, "uri": uri, "reg": reg, "manifests": manifests, "bars": full}


def test_two_genuine_runs_with_distinct_data(lifecycle) -> None:
    m1, m2 = lifecycle["manifests"]
    assert (m1["model_version"], m2["model_version"]) == ("nvda-v1", "nvda-v2")
    assert m1["data"]["sha256"] != m2["data"]["sha256"]
    assert m1["mlflow"]["run_id"] != m2["mlflow"]["run_id"]
    client = MlflowClient(tracking_uri=lifecycle["uri"])
    exp = client.get_experiment_by_name(EXPERIMENT_NAME)
    runs = client.search_runs([exp.experiment_id], order_by=["attributes.start_time ASC"])
    assert [r.info.run_id for r in runs] == [m1["mlflow"]["run_id"], m2["mlflow"]["run_id"]]
    for run, m in zip(runs, (m1, m2), strict=True):
        assert run.info.status == "FINISHED"
        assert run.data.tags["data_sha256"] == m["data"]["sha256"]
        assert run.data.tags["model_sha256"] == m["model_sha256"]
        assert run.data.tags["dvc_rev"] == m["data"]["dvc_rev"]
        assert run.data.tags["git_sha"]
        assert run.data.params["trained_through"] == m["trained_through"]
        assert run.data.params["data_version"] == m["data"]["data_version"]
        assert "cv_mean_brier.logreg" in run.data.metrics
        expected = "active" if m is m2 else "superseded by nvda-v2"
        assert run.data.tags["serving"] == expected
        assert "holdout_brier.instructor_rolling_baseline" in run.data.metrics
        history = client.get_metric_history(run.info.run_id, "fold_brier.logreg")
        assert sorted(h.step for h in history) == [0, 1, 2, 3, 4]
        names = {a.path for a in client.list_artifacts(run.info.run_id, "provenance")}
        assert {"provenance/manifest.json", "provenance/evaluation_report.json"} <= names


def test_manifest_fields_and_hash(lifecycle) -> None:
    reg = lifecycle["reg"]
    for m in lifecycle["manifests"]:
        assert set(m) >= REQUIRED_MANIFEST_KEYS
        on_disk = reg.version_dir(m["model_version"]) / "model.joblib"
        assert sha256_bytes(on_disk.read_bytes()) == m["model_sha256"]
        assert m["trained_through"] <= m["training"]["as_of"]
        assert m["data"]["sha256"] and m["data"]["dvc_rev"]


def test_mlflow_artifact_is_byte_identical_to_the_served_one(lifecycle, tmp_path) -> None:
    m2 = lifecycle["manifests"][1]
    mlflow.set_tracking_uri(lifecycle["uri"])
    got = mlflow.artifacts.download_artifacts(
        run_id=m2["mlflow"]["run_id"], artifact_path="model/model.joblib", dst_path=str(tmp_path)
    )
    assert sha256_bytes(Path(got).read_bytes()) == m2["model_sha256"]


def test_subsequent_run_is_active_and_initial_is_kept(lifecycle) -> None:
    reg = lifecycle["reg"]
    pointer = reg.active()
    assert pointer["model_version"] == "nvda-v2"
    assert pointer["previous_model_version"] == "nvda-v1"
    assert reg.list_versions() == ["nvda-v1", "nvda-v2"]
    reg.verify("nvda-v1")


def test_trained_through_is_the_last_label_observation(lifecycle) -> None:
    m2 = lifecycle["manifests"][1]
    bars = lifecycle["bars"]
    t = m2["training"]
    assert t["max_feature_date"] == bars["date"].iloc[-2]
    assert t["max_label_observation_date"] == bars["date"].iloc[-1]
    assert m2["trained_through"] == t["as_of"] == bars["date"].iloc[-1]


def test_reload_in_a_fresh_process_gives_identical_predictions(lifecycle) -> None:
    reg = lifecycle["reg"]
    data = make_dataset(lifecycle["bars"])
    X = data[list(FEATURE_COLUMNS)].to_numpy()[-25:]
    expected = reg.load_active().model.predict_proba(X)[:, 1]
    code = (
        "import json,sys,numpy as np;"
        "from nvda_market_intelligence.lifecycle.registry import ModelRegistry;"
        "m=ModelRegistry(sys.argv[1]).load_active();"
        "X=np.array(json.loads(sys.stdin.read()));"
        "print(json.dumps({'v':m.version,'p':m.model.predict_proba(X)[:,1].tolist()}))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code, str(reg.root)],
        input=json.dumps(X.tolist()),
        capture_output=True,
        text=True,
        check=True,
    )
    result = json.loads(out.stdout)
    assert result["v"] == "nvda-v2"
    np.testing.assert_array_equal(np.array(result["p"]), expected)


def test_training_is_deterministic(make_bars) -> None:
    bars = make_bars(400, seed=9)
    a, *_ = fit_final_model(bars)
    b, *_ = fit_final_model(bars)
    assert sha256_bytes(serialize(a)) == sha256_bytes(serialize(b))


def test_trained_through_never_exceeds_as_of(make_bars, monkeypatch) -> None:
    bars = make_bars(400, seed=10)
    data = make_dataset(bars)
    window = train_mod.training_window(bars, data)
    assert window["trained_through"] <= window["as_of"]
    forged = data.copy()
    forged.loc[forged.index[-1], "label_date"] = "2099-01-01"
    with pytest.raises(train_mod.TrainingError):
        train_mod.training_window(bars, forged)


def test_tracking_uri_credentials_are_redacted() -> None:
    assert redact_uri("http://user:s3cret@mlflow:5000/x") == "http://mlflow:5000/x"
    assert redact_uri("http://127.0.0.1:5000") == "http://127.0.0.1:5000"
    assert "s3cret" not in redact_uri("postgresql://u:s3cret@db/mlflow")
