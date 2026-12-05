"""Drift-triggered retraining with the frozen candidate quality gate (D-018, plan 5.4-5.5).

Candidate and incumbent are scored on the SAME last EVAL_WINDOW matured rows; the
candidate never trains on them. Every candidate is registered immutably and
reloaded through the hash check; only a passing one becomes active.
"""

from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from sklearn.metrics import balanced_accuracy_score

from nvda_market_intelligence.features.build import (
    FEATURE_COLUMNS,
    FEATURE_SCHEMA_VERSION,
    feature_schema_hash,
)
from nvda_market_intelligence.lifecycle import policy as P
from nvda_market_intelligence.lifecycle.registry import LoadedModel, ModelRegistry, sha256_bytes
from nvda_market_intelligence.lifecycle.registry import utc_now as registry_now
from nvda_market_intelligence.lifecycle.train import serialize
from nvda_market_intelligence.models.candidates import LOGREG_DEFAULT_C, make_logreg
from nvda_market_intelligence.models.evaluate import make_dataset
from nvda_market_intelligence.models.metrics import brier

log = logging.getLogger(__name__)

PROMOTED, REJECTED, BLOCKED, FAILED = (
    "PROMOTED",
    "REJECTED",
    "BLOCKED_INSUFFICIENT_LABELS",
    "FAILED",
)


@dataclass
class RetrainResult:
    outcome: str
    reasons: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    candidate_version: str | None = None
    incumbent_version: str | None = None
    mlflow_run_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome,
            "reasons": self.reasons,
            "metrics": self.metrics,
            "candidate_version": self.candidate_version,
            "incumbent_version": self.incumbent_version,
            "mlflow_run_id": self.mlflow_run_id,
            "policy_sha256": P.policy_sha256(),
        }


def _bal_acc(y: np.ndarray, p: np.ndarray) -> float | None:
    if len(np.unique(y)) < 2:
        return None
    return float(balanced_accuracy_score(y, (p > 0.5).astype(int)))


def quality_gate(
    y: np.ndarray, p_cand: np.ndarray, p_inc: np.ndarray | None
) -> tuple[bool, list[str], dict[str, Any]]:
    reasons: list[str] = []
    metrics: dict[str, Any] = {"n_eval": len(y)}
    if not (np.isfinite(p_cand).all() and ((p_cand >= 0) & (p_cand <= 1)).all()):
        return False, ["candidate probabilities not finite in [0,1]"], metrics
    metrics["candidate_brier"] = brier(y, p_cand)
    metrics["candidate_balanced_accuracy"] = _bal_acc(y, p_cand)
    if p_inc is None:
        return True, ["no usable incumbent"], metrics
    metrics["incumbent_brier"] = brier(y, p_inc)
    metrics["incumbent_balanced_accuracy"] = _bal_acc(y, p_inc)
    if metrics["candidate_brier"] > metrics["incumbent_brier"] - P.MIN_BRIER_IMPROVEMENT:
        reasons.append(
            f"Brier {metrics['candidate_brier']:.5f} does not beat incumbent "
            f"{metrics['incumbent_brier']:.5f} by {P.MIN_BRIER_IMPROVEMENT}"
        )
    cb, ib = metrics["candidate_balanced_accuracy"], metrics["incumbent_balanced_accuracy"]
    if cb is not None and ib is not None and cb < ib - P.MAX_BALANCED_ACC_DROP:
        reasons.append(
            f"balanced accuracy {cb:.3f} more than {P.MAX_BALANCED_ACC_DROP} below {ib:.3f}"
        )
    return not reasons, reasons, metrics


def _log_mlflow(manifest: dict[str, Any], result: RetrainResult) -> str | None:
    uri = os.environ.get("MLFLOW_TRACKING_URI")
    if not uri:
        return None
    try:
        import mlflow

        mlflow.set_tracking_uri(uri)
        mlflow.set_experiment("nvda-next-session-direction")
        with mlflow.start_run(run_name=f"{manifest['model_version']}-retrain") as run:
            mlflow.log_params({"C": manifest["model"]["C"], "trigger": "drift"})
            mlflow.log_metrics({k: v for k, v in result.metrics.items() if isinstance(v, float)})
            mlflow.set_tags(
                {
                    "model_version": manifest["model_version"],
                    "outcome": result.outcome,
                    "policy_sha256": P.policy_sha256(),
                    "trained_through": manifest["trained_through"],
                }
            )
            return run.info.run_id
    except Exception as exc:  # lineage failure is reported, never fatal to serving
        log.error("MLflow logging failed: %s", type(exc).__name__)
        return None


def retrain(
    bars: pd.DataFrame, registry: ModelRegistry, incumbent: LoadedModel | None, *, as_of: str
) -> RetrainResult:
    data = make_dataset(bars.reset_index(drop=True))
    data = data.loc[data["label_date"].astype(str) <= as_of].reset_index(drop=True)
    inc_version = None if incumbent is None else incumbent.version
    if len(data) < P.MIN_TRAIN_ROWS + P.EVAL_WINDOW:
        return RetrainResult(
            BLOCKED,
            [f"{len(data)} matured rows < {P.MIN_TRAIN_ROWS + P.EVAL_WINDOW}"],
            incumbent_version=inc_version,
        )
    train, ev = data.iloc[: -P.EVAL_WINDOW], data.iloc[-P.EVAL_WINDOW :]
    X_tr, y_tr = train[list(FEATURE_COLUMNS)].to_numpy(), train["y"].to_numpy()
    X_ev, y_ev = ev[list(FEATURE_COLUMNS)].to_numpy(), ev["y"].to_numpy()
    c = LOGREG_DEFAULT_C
    if incumbent is not None:
        c = float(incumbent.manifest.get("model", {}).get("C", c))
    model = make_logreg(c).fit(X_tr, y_tr)

    p_inc = None
    if (
        incumbent is not None
        and tuple(incumbent.manifest.get("feature_columns", ())) == FEATURE_COLUMNS
    ):
        p_inc = incumbent.model.predict_proba(X_ev)[:, 1]

    # Register the candidate immutably, then reload it through the hash check (smoke test).
    art = serialize(model)
    version = registry.next_version()
    trained_through = str(train["label_date"].max())
    manifest = {
        "model_version": version,
        "model_sha256": sha256_bytes(art),
        "model_bytes": len(art),
        "created_at_utc": registry_now(),
        "trained_through": trained_through,
        "feature_columns": list(FEATURE_COLUMNS),
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "feature_schema_sha256": feature_schema_hash(),
        "model": {"model_family": "logreg", "C": c},
        "training": {
            "trigger": "drift",
            "rows": len(train),
            "train_start_date": str(train["date"].iloc[0]),
            "trained_through": trained_through,
            "eval_window": [str(ev["date"].iloc[0]), str(ev["date"].iloc[-1])],
            "as_of": as_of,
        },
        "policy_sha256": P.policy_sha256(),
        "incumbent_version": inc_version,
    }
    registry.register(version, art, manifest)
    reloaded = registry.load(version)
    p_cand = reloaded.model.predict_proba(X_ev)[:, 1]

    passed, reasons, metrics = quality_gate(y_ev, p_cand, p_inc)
    result = RetrainResult(
        PROMOTED if passed else REJECTED,
        reasons,
        metrics,
        candidate_version=version,
        incumbent_version=inc_version,
    )
    result.mlflow_run_id = _log_mlflow(manifest, result)
    if passed:
        registry.activate(
            version, reason="; ".join(reasons) or "quality gate passed", action="PROMOTE"
        )
    if not all(math.isfinite(v) for v in metrics.values() if isinstance(v, float)):
        log.warning("non-finite gate metric")
    return result
