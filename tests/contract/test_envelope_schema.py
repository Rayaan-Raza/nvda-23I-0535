"""Prediction envelope contract (Gate 5): README rules enforced by PredictionEnvelope."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from nvda_market_intelligence.contracts import PredictionEnvelope

pytestmark = pytest.mark.contract

H64 = "0123456789abcdef" * 4
PREDICTED = {  # the README example, with our roll number
    "schema_version": "1.0",
    "roll_no": "23I-0535",
    "session_id": "demo-01",
    "event_id": "evt-0007",
    "symbol": "NVDA",
    "as_of": "2025-03-06",
    "target_date": "2025-03-07",
    "status": "PREDICTED",
    "direction": "UP",
    "probability_up": 0.63,
    "model_version": "nvda-v2",
    "model_sha256": H64,
    "trained_through": "2025-03-05",
    "data_sha256": "abcdef0123456789" * 4,
    "drift_detected": False,
    "reason_code": "OK",
}
ABSTAINED = {
    **PREDICTED,
    "status": "ABSTAINED",
    "direction": None,
    "probability_up": None,
    "reason_code": "DRIFT_UNSAFE",
}


@pytest.mark.parametrize(
    "payload",
    [
        PREDICTED,
        {**PREDICTED, "probability_up": 0.5, "direction": "DOWN"},  # exactly 0.5 is DOWN
        {**PREDICTED, "probability_up": 0.0, "direction": "DOWN"},
        {**PREDICTED, "probability_up": 1.0},
        {**PREDICTED, "trained_through": "2025-03-06"},  # equal to as_of is allowed
        ABSTAINED,
        {**ABSTAINED, "reason_code": "INVALID_DATA", "data_sha256": None},
        {
            **ABSTAINED,
            "reason_code": "MODEL_UNAVAILABLE",
            "model_version": None,
            "model_sha256": None,
            "trained_through": None,
        },
        {**PREDICTED, "event_id": None, "session_id": None},  # offline mode
    ],
)
def test_valid_envelopes(payload) -> None:
    assert PredictionEnvelope(**payload).model_dump(mode="json") == payload


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"extra": 1}, "unknown field"),
        ({"probability_up": 1.2}, "probability > 1"),
        ({"probability_up": -0.1, "direction": "DOWN"}, "probability < 0"),
        ({"probability_up": float("nan")}, "NaN"),
        ({"probability_up": float("inf")}, "inf"),
        ({"direction": "DOWN"}, "direction mismatch"),
        ({"probability_up": 0.5}, "0.5 must be DOWN"),
        ({"direction": None}, "PREDICTED without direction"),
        ({"reason_code": "DRIFT_UNSAFE"}, "PREDICTED with abstain code"),
        ({"model_sha256": H64.upper()}, "uppercase hash"),
        ({"model_sha256": "abc"}, "short hash"),
        ({"trained_through": "2025-03-07"}, "trained_through after as_of"),
        ({"as_of": "2025-02-30"}, "impossible date"),
        ({"target_date": "2025-03-06"}, "target not after as_of"),
        ({"drift_detected": "false"}, "string bool"),
        ({"drift_detected": 0}, "int bool"),
        ({"schema_version": "2.0"}, "schema version"),
        ({"symbol": "AAPL"}, "symbol"),
        ({"status": "MISSED"}, "students must not send MISSED"),
        ({"model_version": None}, "PREDICTED without model"),
        ({"data_sha256": None}, "PREDICTED without data hash"),
        ({"roll_no": ""}, "empty roll"),
    ],
)
def test_invalid_predicted_envelopes(change, why) -> None:
    with pytest.raises(ValidationError):
        PredictionEnvelope(**{**PREDICTED, **change})


@pytest.mark.parametrize(
    "change",
    [
        {"probability_up": 0.4},
        {"direction": "UP"},
        {"reason_code": "OK"},
        {"reason_code": "UNKNOWN"},
        {"data_sha256": None},  # only INVALID_DATA may omit the data hash
    ],
)
def test_invalid_abstained_envelopes(change) -> None:
    with pytest.raises(ValidationError):
        PredictionEnvelope(**{**ABSTAINED, **change})


def test_missing_key_is_rejected() -> None:
    payload = dict(PREDICTED)
    del payload["drift_detected"]
    with pytest.raises(ValidationError):
        PredictionEnvelope(**payload)
