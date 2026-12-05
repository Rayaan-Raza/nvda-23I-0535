"""One decision per event: validate, build features, predict or abstain (D-017).

Pure function of (bars, identity, model). It never raises for bad market data:
every failure maps to a contract-valid ABSTAINED envelope with a reason code.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from nvda_market_intelligence.contracts import (
    Direction,
    PredictionEnvelope,
    ReasonCode,
    Status,
)
from nvda_market_intelligence.data.schema import CONTRACT_COLUMNS
from nvda_market_intelligence.data.validate import validate_bars
from nvda_market_intelligence.features.build import FEATURE_COLUMNS, build_features
from nvda_market_intelligence.lifecycle.registry import LoadedModel
from nvda_market_intelligence.market.canonical import data_sha256


@dataclass(frozen=True)
class Decision:
    envelope: PredictionEnvelope
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def payload(self) -> dict[str, Any]:
        return self.envelope.model_dump(mode="json")


def _frame(bars: list[dict[str, Any]]) -> pd.DataFrame:
    """Contract columns only (unknown extra keys are ignored); missing ones fail validation."""
    frame = pd.DataFrame.from_records(bars) if bars else pd.DataFrame(columns=CONTRACT_COLUMNS)
    present = [c for c in CONTRACT_COLUMNS if c in frame.columns]
    return frame.loc[:, present]


def decide(
    bars: list[dict[str, Any]],
    *,
    roll_no: str,
    session_id: str | None,
    event_id: str | None,
    as_of: str,
    target_date: str | None,
    model: LoadedModel | None,
    drift_detected: bool = False,
) -> Decision:
    base: dict[str, Any] = {
        "schema_version": "1.0",
        "roll_no": roll_no,
        "session_id": session_id,
        "event_id": event_id,
        "symbol": "NVDA",
        "as_of": as_of,
        "target_date": target_date,
        "drift_detected": drift_detected,
        "model_version": None,
        "model_sha256": None,
        "trained_through": None,
    }
    digest = data_sha256(bars)

    def abstain(reason: ReasonCode, **details: Any) -> Decision:
        env = PredictionEnvelope(
            **base,
            status=Status.ABSTAINED,
            direction=None,
            probability_up=None,
            data_sha256=digest,
            reason_code=reason,
        )
        return Decision(env, {"reason": reason.value, **details})

    # 1. Data validity (Gate 2 validator on the contract columns).
    frame = _frame(bars)
    report = validate_bars(frame)
    if digest is None or not report.ok:
        return abstain(ReasonCode.INVALID_DATA, validation=report.to_dict(max_issues=20))
    if str(frame["date"].iloc[-1]) != as_of:
        return abstain(
            ReasonCode.INVALID_DATA, error=f"last bar {frame['date'].iloc[-1]} != as_of {as_of}"
        )

    # 2. Enough history for every feature of the decision row.
    feats = build_features(frame.reset_index(drop=True))
    row = feats.iloc[[-1]][list(FEATURE_COLUMNS)]
    if row.isna().any(axis=None):
        return abstain(ReasonCode.INSUFFICIENT_DATA, n_bars=len(frame))

    # 3. A verified model that is causally usable at as_of.
    if model is None:
        return abstain(ReasonCode.MODEL_UNAVAILABLE, error="no verified active model")
    manifest = model.manifest
    trained_through = str(manifest["trained_through"])
    if trained_through > as_of:
        return abstain(
            ReasonCode.MODEL_UNAVAILABLE,
            error=f"trained_through {trained_through} is after as_of {as_of}",
            model_version=model.version,
        )
    if tuple(manifest.get("feature_columns", ())) != FEATURE_COLUMNS:
        return abstain(ReasonCode.MODEL_UNAVAILABLE, error="model feature columns differ")
    base.update(
        model_version=model.version,
        model_sha256=manifest["model_sha256"],
        trained_through=trained_through,
    )
    try:
        p = float(model.model.predict_proba(row.to_numpy(dtype=np.float64))[0, 1])
    except Exception as exc:  # a model that cannot score must not crash the agent
        return abstain(ReasonCode.MODEL_UNAVAILABLE, error=f"{type(exc).__name__}: {exc}")
    if not math.isfinite(p) or not 0.0 <= p <= 1.0:
        return abstain(ReasonCode.MODEL_UNAVAILABLE, error=f"non-finite probability {p!r}")

    env = PredictionEnvelope(
        **base,
        status=Status.PREDICTED,
        direction=Direction.UP if p > 0.5 else Direction.DOWN,
        probability_up=p,
        data_sha256=digest,
        reason_code=ReasonCode.OK,
    )
    return Decision(env, {"n_bars": len(frame), "features": row.iloc[0].to_dict()})
