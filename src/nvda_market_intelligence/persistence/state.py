"""Shared agent state for the API (DECISIONS.md D-015).

The agent is the only writer; the API reads (its Compose mount is read-only).
Each file is replaced atomically, so a reader sees the old or new version,
never a partial write. Metrics are stored here, not in process memory, so the
API's /metrics reflects the agent's work and survives restarts of either
process.

    STATE_DIR/latest_prediction.json   last attempted envelope (validated)
    STATE_DIR/agent_status.json        /agent/status fields
    STATE_DIR/metrics.json             counters, drift gauge, latency histogram
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Protocol

from nvda_market_intelligence.contracts import AgentStatus, PredictionEnvelope

LATENCY_BUCKETS: Final = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0)
PREDICTION_STATUSES: Final = ("PREDICTED", "ABSTAINED")
RETRAIN_OUTCOMES: Final = ("promoted", "rejected", "failed")


@dataclass
class MetricsState:
    predictions_total: dict[str, int] = field(
        default_factory=lambda: dict.fromkeys(PREDICTION_STATUSES, 0)
    )
    data_validation_failures_total: int = 0
    drift_detected: int = 0
    model_retrains_total: dict[str, int] = field(
        default_factory=lambda: dict.fromkeys(RETRAIN_OUTCOMES, 0)
    )
    submission_failures_total: int = 0
    latency_bucket_counts: list[int] = field(default_factory=lambda: [0] * len(LATENCY_BUCKETS))
    latency_sum: float = 0.0
    latency_count: int = 0

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> MetricsState:
        state = cls()
        for key, value in raw.items():
            if hasattr(state, key):
                setattr(state, key, value)
        state.predictions_total = {
            **dict.fromkeys(PREDICTION_STATUSES, 0),
            **state.predictions_total,
        }
        state.model_retrains_total = {
            **dict.fromkeys(RETRAIN_OUTCOMES, 0),
            **state.model_retrains_total,
        }
        return state


class StateReader(Protocol):
    def latest_prediction(self) -> dict[str, Any] | None: ...
    def agent_status(self, roll_no: str) -> AgentStatus: ...
    def metrics(self) -> MetricsState: ...


def _atomic_write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(obj, fh, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class FileStateStore:
    """JSON-file implementation of the shared state. One writer process at a time."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.prediction_path = self.root / "latest_prediction.json"
        self.status_path = self.root / "agent_status.json"
        self.metrics_path = self.root / "metrics.json"

    @staticmethod
    def _read(path: Path) -> Any:
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    # ---- reader side (API) ------------------------------------------------------
    def latest_prediction(self) -> dict[str, Any] | None:
        return self._read(self.prediction_path)

    def agent_status(self, roll_no: str) -> AgentStatus:
        raw = self._read(self.status_path) or {}
        return AgentStatus(**{**raw, "roll_no": roll_no})

    def metrics(self) -> MetricsState:
        raw = self._read(self.metrics_path)
        return MetricsState() if raw is None else MetricsState.from_dict(raw)

    def is_readable(self) -> bool:
        return self.root.is_dir() and os.access(self.root, os.R_OK)

    # ---- writer side (agent) -------------------------------------------------------
    def record_prediction_attempt(
        self, envelope: PredictionEnvelope | dict[str, Any]
    ) -> dict[str, Any]:
        model = (
            envelope if isinstance(envelope, PredictionEnvelope) else PredictionEnvelope(**envelope)
        )
        payload = model.model_dump(mode="json")
        _atomic_write_json(self.prediction_path, payload)
        return payload

    def update_agent_status(self, **fields: Any) -> AgentStatus:
        current = self._read(self.status_path) or {}
        merged = {**current, **fields}
        status = AgentStatus(**{"roll_no": merged.pop("roll_no", ""), **merged})
        _atomic_write_json(self.status_path, status.model_dump(mode="json"))
        return status

    def _update_metrics(self, change: Any) -> MetricsState:
        state = self.metrics()
        change(state)
        _atomic_write_json(self.metrics_path, state.__dict__)
        return state

    def count_prediction(self, status: str) -> MetricsState:
        if status not in PREDICTION_STATUSES:
            raise ValueError(f"unknown prediction status {status}")
        return self._update_metrics(
            lambda s: s.predictions_total.__setitem__(status, s.predictions_total[status] + 1)
        )

    def count_validation_failure(self) -> MetricsState:
        return self._update_metrics(
            lambda s: setattr(
                s, "data_validation_failures_total", s.data_validation_failures_total + 1
            )
        )

    def count_submission_failure(self) -> MetricsState:
        return self._update_metrics(
            lambda s: setattr(s, "submission_failures_total", s.submission_failures_total + 1)
        )

    def count_retrain(self, outcome: str) -> MetricsState:
        if outcome not in RETRAIN_OUTCOMES:
            raise ValueError(f"unknown retrain outcome {outcome}")
        return self._update_metrics(
            lambda s: s.model_retrains_total.__setitem__(
                outcome, s.model_retrains_total[outcome] + 1
            )
        )

    def set_drift(self, detected: bool) -> MetricsState:
        return self._update_metrics(lambda s: setattr(s, "drift_detected", int(bool(detected))))

    def observe_latency(self, seconds: float) -> MetricsState:
        if not seconds >= 0:
            raise ValueError("latency must be a non-negative number")

        def change(s: MetricsState) -> None:
            for i, upper in enumerate(LATENCY_BUCKETS):
                if seconds <= upper:
                    s.latency_bucket_counts[i] += 1
            s.latency_sum += seconds
            s.latency_count += 1

        return self._update_metrics(change)
