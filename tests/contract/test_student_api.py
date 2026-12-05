"""The five student endpoints (Gate 5), exercised through FastAPI's TestClient."""

from __future__ import annotations

import json
import logging

import numpy as np
import pytest
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families
from sklearn.linear_model import LogisticRegression

from nvda_market_intelligence.api.app import create_app
from nvda_market_intelligence.config import Settings
from nvda_market_intelligence.lifecycle.registry import ModelRegistry, sha256_bytes
from nvda_market_intelligence.lifecycle.train import serialize
from nvda_market_intelligence.persistence.state import FileStateStore

pytestmark = pytest.mark.contract

TOKEN = "sentinel-market-token-7f3a9c"  # noqa: S105 - test sentinel, not a credential
WEBHOOK = "https://hooks.slack.invalid/services/SENTINEL/WEBHOOK/9b2e"
REQUIRED_METRICS = {
    "nvda_predictions": "counter",
    "nvda_data_validation_failures": "counter",
    "nvda_drift_detected": "gauge",
    "nvda_model_retrains": "counter",
    "nvda_prediction_latency_seconds": "histogram",
    "nvda_submission_failures": "counter",
}
ENVELOPE = {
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
    "model_version": "nvda-v1",
    "model_sha256": "0" * 64,
    "trained_through": "2025-03-06",
    "data_sha256": "a" * 64,
    "drift_detected": False,
    "reason_code": "OK",
}


@pytest.fixture
def env(tmp_path):
    settings = Settings.from_env(
        {
            "ROLL_NO": "01I-0007",  # leading zero must survive
            "DATA_MODE": "replay",
            "MARKET_API_URL": "https://market.invalid",
            "MARKET_API_TOKEN": TOKEN,
            "SESSION_ID": "demo-01",
            "SLACK_WEBHOOK_URL": WEBHOOK,
        }
    )
    state = tmp_path / "state"
    state.mkdir()
    models = tmp_path / "models"
    app = create_app(settings, state_dir=state, model_dir=models)
    return TestClient(app), FileStateStore(state), ModelRegistry(models)


def _add_model(reg: ModelRegistry, seed: int = 0) -> str:
    rng = np.random.default_rng(seed)
    art = serialize(LogisticRegression().fit(rng.normal(size=(30, 2)), np.tile([0, 1], 15)))
    version = reg.next_version()
    reg.register(version, art, {"model_version": version, "model_sha256": sha256_bytes(art)})
    return version


def _metrics(client) -> dict:
    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/plain")
    return {f.name: f for f in text_string_to_metric_families(resp.text)}


def _value(family, sample_name: str, **labels) -> float:
    for s in family.samples:
        if s.name == sample_name and all(s.labels.get(k) == v for k, v in labels.items()):
            return s.value
    raise AssertionError(f"{sample_name} {labels} not found")


def test_health(env) -> None:
    client, *_ = env
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "roll_no": "01I-0007"}


def test_ready_lifecycle(env) -> None:
    client, _, reg = env
    resp = client.get("/ready")
    assert resp.status_code == 503
    assert resp.json() == {"ready": False, "model_version": None}

    v1 = _add_model(reg, 0)
    reg.activate(v1, reason="test")
    assert client.get("/ready").json() == {"ready": True, "model_version": "nvda-v1"}

    v2 = _add_model(reg, 1)
    reg.activate(v2, reason="promotion")  # picked up without restarting the API
    assert client.get("/ready").json() == {"ready": True, "model_version": "nvda-v2"}

    path = reg.version_dir(v2) / "model.joblib"
    path.write_bytes(path.read_bytes() + b"tamper")
    resp = client.get("/ready")
    assert resp.status_code == 503
    assert resp.json() == {"ready": False, "model_version": None}


def test_ready_needs_readable_state(tmp_path) -> None:
    settings = Settings.from_env({"ROLL_NO": "23I-0535"})
    reg = ModelRegistry(tmp_path / "models")
    reg.activate(_add_model(reg), reason="test")
    client = TestClient(
        create_app(settings, state_dir=tmp_path / "missing", model_dir=tmp_path / "models")
    )
    assert client.get("/ready").status_code == 503


def test_prediction_latest(env) -> None:
    client, store, _ = env
    resp = client.get("/prediction/latest")
    assert resp.status_code == 404
    assert resp.json()["error_code"] == "NOT_FOUND"
    store.record_prediction_attempt(ENVELOPE)
    resp = client.get("/prediction/latest")
    assert resp.status_code == 200
    assert resp.json() == ENVELOPE


def test_store_refuses_an_invalid_envelope(env) -> None:
    _, store, _ = env
    with pytest.raises(ValueError):
        store.record_prediction_attempt({**ENVELOPE, "probability_up": 1.5})
    assert store.latest_prediction() is None


def test_agent_status_before_and_after(env) -> None:
    client, store, _ = env
    body = client.get("/agent/status").json()
    assert body == {
        "roll_no": "01I-0007",
        "last_event_id": None,
        "state": None,
        "last_action": None,
        "model_version": None,
        "drift_detected": None,
        "last_receipt_id": None,
    }
    store.update_agent_status(
        last_event_id="evt-0007",
        state="WAITING",
        last_action="SUBMIT",
        model_version="nvda-v2",
        drift_detected=False,
        last_receipt_id="r-1",
    )
    body = client.get("/agent/status").json()
    assert body["state"] == "WAITING" and body["last_action"] == "SUBMIT"
    assert body["roll_no"] == "01I-0007"  # always the configured identity
    with pytest.raises(ValueError):
        store.update_agent_status(state="DANCING")


def test_metrics_exist_with_zero_before_first_event(env) -> None:
    client, *_ = env
    families = _metrics(client)
    for name, kind in REQUIRED_METRICS.items():
        assert families[name].type == kind, name
    p = families["nvda_predictions"]
    assert _value(p, "nvda_predictions_total", status="PREDICTED") == 0
    assert _value(p, "nvda_predictions_total", status="ABSTAINED") == 0
    r = families["nvda_model_retrains"]
    for outcome in ("promoted", "rejected", "failed"):
        assert _value(r, "nvda_model_retrains_total", outcome=outcome) == 0
    assert _value(families["nvda_drift_detected"], "nvda_drift_detected") == 0
    assert (
        _value(families["nvda_prediction_latency_seconds"], "nvda_prediction_latency_seconds_count")
        == 0
    )
    assert _value(families["nvda_api_ready"], "nvda_api_ready") == 0


def test_metrics_reflect_agent_state(env) -> None:
    client, store, reg = env
    reg.activate(_add_model(reg), reason="test")
    store.count_prediction("PREDICTED")
    store.count_prediction("PREDICTED")
    store.count_prediction("ABSTAINED")
    store.count_validation_failure()
    store.count_submission_failure()
    store.count_retrain("rejected")
    store.set_drift(True)
    store.observe_latency(0.3)
    store.observe_latency(12.0)
    f = _metrics(client)
    assert _value(f["nvda_predictions"], "nvda_predictions_total", status="PREDICTED") == 2
    assert _value(f["nvda_predictions"], "nvda_predictions_total", status="ABSTAINED") == 1
    assert _value(f["nvda_data_validation_failures"], "nvda_data_validation_failures_total") == 1
    assert _value(f["nvda_submission_failures"], "nvda_submission_failures_total") == 1
    assert _value(f["nvda_model_retrains"], "nvda_model_retrains_total", outcome="rejected") == 1
    assert _value(f["nvda_drift_detected"], "nvda_drift_detected") == 1
    h = f["nvda_prediction_latency_seconds"]
    assert _value(h, "nvda_prediction_latency_seconds_bucket", le="0.5") == 1
    assert _value(h, "nvda_prediction_latency_seconds_bucket", le="30.0") == 2
    assert _value(h, "nvda_prediction_latency_seconds_count") == 2
    assert _value(h, "nvda_prediction_latency_seconds_sum") == pytest.approx(12.3)
    assert _value(f["nvda_model_info"], "nvda_model_info", model_version="nvda-v1") == 1
    assert _value(f["nvda_api_ready"], "nvda_api_ready") == 1


def test_store_rejects_unknown_labels(env) -> None:
    _, store, _ = env
    with pytest.raises(ValueError):
        store.count_prediction("MISSED")
    with pytest.raises(ValueError):
        store.count_retrain("maybe")
    with pytest.raises(ValueError):
        store.observe_latency(-1)


def test_no_secret_in_any_response_or_log(env, caplog) -> None:
    client, store, reg = env
    caplog.set_level(logging.DEBUG)
    reg.activate(_add_model(reg), reason="test")
    store.record_prediction_attempt(ENVELOPE)
    bodies = [
        client.get(p).text
        for p in ("/health", "/ready", "/prediction/latest", "/agent/status", "/metrics")
    ]
    bodies.append(client.get("/does-not-exist").text)
    blob = "\n".join(bodies) + caplog.text
    for secret in (TOKEN, WEBHOOK, "SENTINEL"):
        assert secret not in blob


def test_no_interactive_docs_are_exposed(env) -> None:
    client, *_ = env
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_state_files_are_written_atomically(env) -> None:
    _, store, _ = env
    store.record_prediction_attempt(ENVELOPE)
    store.count_prediction("PREDICTED")
    assert json.loads(store.prediction_path.read_text())["event_id"] == "evt-0007"
    assert not list(store.root.glob(".*.json.*"))
