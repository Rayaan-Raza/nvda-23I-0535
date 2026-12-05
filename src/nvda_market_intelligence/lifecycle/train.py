"""Train the production model, record provenance in MLflow and register it (D-009, D-014).

One call = one genuine MLflow run:

1. Run the Gate 3 evaluation protocol (walk-forward CV, C tuning, one holdout look).
2. Refit the selected model on every usable labelled row.
3. Serialize it, hash it, and build the model manifest.
4. Log params, per-fold and aggregate metrics, tags (data hash, DVC revision,
   Git SHA, training cutoff) and artifacts (model, manifest, evaluation report,
   environment) to MLflow.
5. Register the artifact as an immutable version in the model store and, by
   default, make it the active (serving) model.

`trained_through` follows the README prose (D-009): the latest date of any
observation used in fitting, including labels. The last training row's label
needs the next session's close, so trained_through is that next session's date.
It never exceeds `as_of`, the date of the newest bar supplied.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from functools import partial
from importlib import metadata
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit, urlunsplit

import joblib
import mlflow
import pandas as pd
from mlflow.tracking import MlflowClient

from nvda_market_intelligence.features.build import (
    FEATURE_COLUMNS,
    FEATURE_SCHEMA_VERSION,
    feature_schema_hash,
)
from nvda_market_intelligence.lifecycle.registry import ModelRegistry, sha256_bytes, utc_now
from nvda_market_intelligence.models.candidates import make_hgb, make_logreg
from nvda_market_intelligence.models.evaluate import make_dataset, run_evaluation

log = logging.getLogger("nvda.lifecycle.train")

MANIFEST_SCHEMA: Final = "nvda-model-manifest/1.0"
EXPERIMENT_NAME: Final = "nvda-next-session-direction"
TRAINED_THROUGH_RULE: Final = "max_label_observation_date"  # D-009 (README prose)
PICKLE_PROTOCOL: Final = 5
_PACKAGES: Final = ("numpy", "pandas", "scikit-learn", "scipy", "joblib", "mlflow-skinny")
_REPO_ROOT: Final = Path(__file__).resolve().parents[3]


class TrainingError(RuntimeError):
    pass


# ---- provenance helpers ---------------------------------------------------------------


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git_state() -> dict[str, Any]:
    """Commit SHA and dirty flag, or the GIT_SHA env var inside an image without .git."""
    git = shutil.which("git")
    fallback = {"git_sha": os.environ.get("GIT_SHA", "unknown"), "git_dirty": None}
    if git is None:
        return fallback
    try:
        run = partial(subprocess.run, cwd=_REPO_ROOT, capture_output=True, text=True, check=True)
        sha = run([git, "rev-parse", "HEAD"]).stdout.strip()
        dirty = run([git, "status", "--porcelain", "--untracked-files=no"]).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return fallback
    return {"git_sha": sha, "git_dirty": bool(dirty)}


def environment() -> dict[str, str]:
    env = {"python": platform.python_version(), "platform": platform.platform()}
    for pkg in _PACKAGES:
        try:
            env[pkg] = metadata.version(pkg)
        except metadata.PackageNotFoundError:
            env[pkg] = "not-installed"
    return env


def redact_uri(uri: str) -> str:
    """Drop any user:password from a tracking URI before it is logged or stored."""
    parts = urlsplit(uri)
    if parts.username or parts.password:
        host = parts.hostname or ""
        netloc = f"{host}:{parts.port}" if parts.port else host
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    return uri


# ---- training ----------------------------------------------------------------------------


def training_window(bars: pd.DataFrame, data: pd.DataFrame) -> dict[str, Any]:
    as_of = str(bars["date"].iloc[-1])
    window = {
        "train_start_date": str(data["date"].iloc[0]),
        "max_feature_date": str(data["date"].iloc[-1]),
        "max_label_observation_date": str(data["label_date"].iloc[-1]),
        "as_of": as_of,
        "trained_through_rule": TRAINED_THROUGH_RULE,
        "rows": len(data),
        "up_labels": int(data["y"].sum()),
        "down_labels": int(len(data) - data["y"].sum()),
    }
    window["trained_through"] = window[TRAINED_THROUGH_RULE]
    if not window["trained_through"] <= as_of:
        raise TrainingError(f"trained_through {window['trained_through']} exceeds as_of {as_of}")
    return window


def fit_final_model(
    bars: pd.DataFrame,
) -> tuple[Any, dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Evaluate, then refit the selected model on every usable labelled row."""
    report = run_evaluation(bars)
    selected = report["selected_model"]
    c = report["protocol"]["logreg_selected_c"]
    factory = partial(make_logreg, C=c) if selected == "logreg" else make_hgb
    params = {"model_family": selected, **({"C": c} if selected == "logreg" else {})}
    data = make_dataset(bars)
    model = factory()
    model.fit(data[list(FEATURE_COLUMNS)].to_numpy(), data["y"].to_numpy())
    return model, report, params, training_window(bars, data)


def serialize(model: Any) -> bytes:
    buf = io.BytesIO()
    joblib.dump(model, buf, protocol=PICKLE_PROTOCOL)
    return buf.getvalue()


def validation_summary(report: dict[str, Any]) -> dict[str, Any]:
    sel = report["selected_model"]
    hold = report["holdout"]["metrics"]
    keep = ("n", "brier", "accuracy", "balanced_accuracy", "coverage", "log_loss")
    return {
        "protocol": "chronological 80/20; 5-fold expanding walk-forward CV on development rows",
        "selected_model": sel,
        "cv_mean_brier": {k: v["mean_brier"] for k, v in report["cv_summary"].items()},
        "holdout_dates": report["holdout"]["dates"],
        "holdout_selected": {k: hold[sel][k] for k in keep},
        "holdout_instructor_baseline": {k: hold["instructor_rolling_baseline"][k] for k in keep},
        "holdout_skill_vs_instructor_baseline": report["holdout"]["skill_vs_instructor_baseline"][
            sel
        ],
    }


def build_manifest(
    *,
    version: str,
    artifact: bytes,
    params: dict[str, Any],
    window: dict[str, Any],
    report: dict[str, Any],
    data_info: dict[str, Any],
    mlflow_info: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema": MANIFEST_SCHEMA,
        "model_version": version,
        "model_path": f"versions/{version}/model.joblib",
        "model_sha256": sha256_bytes(artifact),
        "model_bytes": len(artifact),
        "serialization": f"joblib (pickle protocol {PICKLE_PROTOCOL}); hash verified before load",
        "model": params,
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "feature_schema_sha256": feature_schema_hash(),
        "feature_columns": list(FEATURE_COLUMNS),
        "training": window,
        "trained_through": window["trained_through"],
        "data": data_info,
        "validation": validation_summary(report),
        "mlflow": mlflow_info,
        "code": git_state(),
        "environment": environment(),
        "created_at_utc": utc_now(),
    }


def _log_to_mlflow(
    report: dict[str, Any],
    params: dict[str, Any],
    window: dict[str, Any],
    data_info: dict[str, Any],
) -> None:
    p = report["protocol"]
    mlflow.log_params(
        {
            **params,
            "feature_schema_version": FEATURE_SCHEMA_VERSION,
            "n_features": len(FEATURE_COLUMNS),
            "holdout_frac": p["holdout_frac"],
            "n_folds": p["n_folds"],
            "min_train_rows": p["min_train_rows"],
            "logreg_c_grid": json.dumps(p["logreg_c_grid"]),
            "train_start_date": window["train_start_date"],
            "trained_through": window["trained_through"],
            "trained_through_rule": window["trained_through_rule"],
            "as_of": window["as_of"],
            "train_rows": window["rows"],
            "data_version": data_info["data_version"],
        }
    )
    metrics: dict[str, float] = {}
    for name, cv in report["cv_summary"].items():
        metrics[f"cv_mean_brier.{name}"] = cv["mean_brier"]
    for name, m in report["holdout"]["metrics"].items():
        for key in ("brier", "accuracy", "log_loss"):
            metrics[f"holdout_{key}.{name}"] = m[key]
        if m["balanced_accuracy"] is not None:
            metrics[f"holdout_balanced_accuracy.{name}"] = m["balanced_accuracy"]
    sel = report["selected_model"]
    metrics["holdout_brier_skill.selected"] = report["holdout"]["skill_vs_instructor_baseline"][
        sel
    ]["brier_skill"]
    for c, score in p["logreg_c_cv_mean_brier"].items():
        metrics[f"logreg_c_cv_brier.C_{c}"] = score
    mlflow.log_metrics(metrics)
    for fold in report["folds"]:
        for name, m in fold["metrics"].items():
            mlflow.log_metric(f"fold_brier.{name}", m["brier"], step=fold["fold"])


def mark_superseded(registry: ModelRegistry, version: str, *, by: str) -> None:
    """Flip the replaced model's MLflow run from serving=active to superseded."""
    run_id = registry.manifest(version)["mlflow"]["run_id"]
    MlflowClient().set_tag(run_id, "serving", f"superseded by {by}")


def train_and_register(
    bars: pd.DataFrame,
    *,
    data_path: Path,
    data_version: str,
    dvc_rev: str,
    registry: ModelRegistry,
    tracking_uri: str,
    activate: bool = True,
) -> dict[str, Any]:
    """Train, log one MLflow run, register the artifact and optionally activate it."""
    model, report, params, window = fit_final_model(bars)
    artifact = serialize(model)
    version = registry.next_version()
    data_info = {
        "path": data_path.as_posix(),
        "sha256": sha256_file(data_path),
        "data_version": data_version,
        "dvc_rev": dvc_rev,
        "bars": len(bars),
        "first_date": str(bars["date"].iloc[0]),
        "last_date": str(bars["date"].iloc[-1]),
    }

    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(EXPERIMENT_NAME)
    with mlflow.start_run(run_name=f"{version} ({data_version})") as run:
        mlflow_info = {
            "tracking_uri": redact_uri(tracking_uri),
            "experiment": EXPERIMENT_NAME,
            "run_id": run.info.run_id,
            "artifact_path": "model/model.joblib",
        }
        manifest = build_manifest(
            version=version,
            artifact=artifact,
            params=params,
            window=window,
            report=report,
            data_info=data_info,
            mlflow_info=mlflow_info,
        )
        mlflow.set_tags(
            {
                "model_version": version,
                "model_sha256": manifest["model_sha256"],
                "data_sha256": data_info["sha256"],
                "data_version": data_version,
                "dvc_rev": dvc_rev,
                "git_sha": manifest["code"]["git_sha"],
                "git_dirty": str(manifest["code"]["git_dirty"]),
                "feature_schema_sha256": manifest["feature_schema_sha256"],
                "trained_through": window["trained_through"],
            }
        )
        _log_to_mlflow(report, params, window, data_info)
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "model.joblib").write_bytes(artifact)
            files = {
                "manifest.json": manifest,
                "evaluation_report.json": report,
                "environment.json": manifest["environment"],
                "coefficients.json": report["logreg_coefficients_standardized"],
            }
            for name, obj in files.items():
                (t / name).write_text(
                    json.dumps(obj, indent=2) + "\n", encoding="utf-8", newline="\n"
                )
            mlflow.log_artifact(str(t / "model.joblib"), artifact_path="model")
            for name in files:
                mlflow.log_artifact(str(t / name), artifact_path="provenance")

        registry.register(version, artifact, manifest)
        if activate:
            previous = registry.active_version()
            pointer = registry.activate(
                version,
                reason=f"trained on {data_version}; replaces {previous or 'nothing (initial)'}",
            )
            mlflow.set_tags({"serving": "active", "previous_model_version": str(previous)})
            if previous is not None:
                mark_superseded(registry, previous, by=version)
            mlflow.log_dict(pointer, "provenance/activation.json")
    log.info("registered %s run=%s sha256=%s", version, run.info.run_id, manifest["model_sha256"])
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Train, track in MLflow and register the NVDA model"
    )
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--data-version", required=True, help="e.g. data-v1 / data-v2")
    parser.add_argument("--dvc-rev", required=True, help="Git commit of the DVC data version")
    parser.add_argument(
        "--model-dir", type=Path, default=Path(os.environ.get("MODEL_DIR", "models"))
    )
    parser.add_argument("--tracking-uri", default=os.environ.get("MLFLOW_TRACKING_URI"))
    parser.add_argument("--manifest-out", type=Path, help="also copy the manifest here (evidence)")
    parser.add_argument("--no-activate", action="store_true")
    args = parser.parse_args(argv)
    # MLflow prints a non-ASCII run summary; a legacy Windows console code page
    # would turn that into a crash after training. Force UTF-8 output.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if not args.tracking_uri:
        parser.error("MLflow tracking URI required (--tracking-uri or MLFLOW_TRACKING_URI)")

    bars = pd.read_csv(args.data, dtype={"date": str})
    manifest = train_and_register(
        bars,
        data_path=args.data,
        data_version=args.data_version,
        dvc_rev=args.dvc_rev,
        registry=ModelRegistry(args.model_dir),
        tracking_uri=args.tracking_uri,
        activate=not args.no_activate,
    )
    if args.manifest_out:
        args.manifest_out.parent.mkdir(parents=True, exist_ok=True)
        args.manifest_out.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
    summary = {"model_version": manifest["model_version"], "run_id": manifest["mlflow"]["run_id"]}
    sys.stdout.write(json.dumps(summary) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
