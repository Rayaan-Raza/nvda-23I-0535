"""Export MLflow run metadata as committed evidence (no binaries, no credentials).

For every run in the experiment, record its ID, status, times, params, final
metrics, tags and artifact listing, plus the SHA-256 of the model artifact as
downloaded back from the tracking server. This is how a reviewer without access
to the MLflow volume can still check run lineage against the model manifest.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

import mlflow
from mlflow.tracking import MlflowClient

from nvda_market_intelligence.lifecycle.registry import sha256_bytes
from nvda_market_intelligence.lifecycle.train import EXPERIMENT_NAME, redact_uri


def _artifacts(client: MlflowClient, run_id: str, path: str | None = None) -> list[dict[str, Any]]:
    out = []
    for item in client.list_artifacts(run_id, path):
        if item.is_dir:
            out.extend(_artifacts(client, run_id, item.path))
        else:
            out.append({"path": item.path, "bytes": item.file_size})
    return out


def export_runs(tracking_uri: str) -> dict[str, Any]:
    mlflow.set_tracking_uri(tracking_uri)
    client = MlflowClient(tracking_uri=tracking_uri)
    exp = client.get_experiment_by_name(EXPERIMENT_NAME)
    if exp is None:
        raise SystemExit(f"experiment {EXPERIMENT_NAME!r} not found")
    runs = client.search_runs([exp.experiment_id], order_by=["attributes.start_time ASC"])
    exported = []
    for run in runs:
        with tempfile.TemporaryDirectory() as tmp:
            model_path = mlflow.artifacts.download_artifacts(
                run_id=run.info.run_id, artifact_path="model/model.joblib", dst_path=tmp
            )
            downloaded_sha = sha256_bytes(Path(model_path).read_bytes())
        exported.append(
            {
                "run_id": run.info.run_id,
                "run_name": run.info.run_name,
                "status": run.info.status,
                "start_time_ms": run.info.start_time,
                "end_time_ms": run.info.end_time,
                "artifact_uri": run.info.artifact_uri,
                "params": dict(sorted(run.data.params.items())),
                "metrics": dict(sorted(run.data.metrics.items())),
                "tags": {
                    k: v for k, v in sorted(run.data.tags.items()) if not k.startswith("mlflow.")
                },
                "artifacts": _artifacts(client, run.info.run_id),
                "model_artifact_sha256_downloaded": downloaded_sha,
            }
        )
    return {
        "tracking_uri": redact_uri(tracking_uri),
        "experiment": {"name": exp.name, "id": exp.experiment_id},
        "runs": exported,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tracking-uri", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    data = export_runs(args.tracking_uri)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    sys.stdout.write(f"exported {len(data['runs'])} runs to {args.out}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
