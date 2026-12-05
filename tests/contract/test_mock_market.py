"""The local mock of the instructor market API follows the README contract."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from nvda_market_intelligence.mock_market import MockConfig, MockError, create_mock_app

pytestmark = pytest.mark.contract

TOKEN = "sentinel-mock-token-4d1e8b"  # noqa: S105 - test sentinel, not a credential
ROLL = "21F-9999"
SESSION = "mock-session"
ROWS = 40
WARMUP = 30
START = datetime(2026, 1, 5, 14, 30, 0, tzinfo=UTC)
AUTH = {"Authorization": f"Bearer {TOKEN}"}
RECEIPT_ID = re.compile(r"^[0-9a-f]{32}$")
STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


class Clock:
    def __init__(self) -> None:
        self.current = START

    def __call__(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current += timedelta(seconds=seconds)


@pytest.fixture
def csv_path(tmp_path: Path, make_bars: Callable[..., pd.DataFrame]) -> Path:
    path = tmp_path / "bars.csv"
    make_bars(ROWS).to_csv(path, index=False, lineterminator="\n")
    return path


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def make_client(csv_path: Path, clock: Clock) -> Callable[..., TestClient]:
    def _make(**overrides: Any) -> TestClient:
        options: dict[str, Any] = {"session_id": SESSION, "warmup_rows": WARMUP, "now": clock}
        options.update(overrides)
        config = MockConfig(data_path=csv_path, token=TOKEN, roll_no=ROLL, **options)
        return TestClient(create_mock_app(config))

    return _make


@pytest.fixture
def client(make_client: Callable[..., TestClient]) -> TestClient:
    return make_client()


@pytest.fixture
def dates(csv_path: Path) -> list[str]:
    return pd.read_csv(csv_path, dtype={"date": str})["date"].tolist()


def _session(client: TestClient) -> dict[str, Any]:
    response = client.get("/v1/session", headers=AUTH)
    assert response.status_code == 200
    return response.json()


def _prediction(session: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    payload = {
        "schema_version": "1.0",
        "roll_no": ROLL,
        "session_id": session["session_id"],
        "event_id": session["event_id"],
        "symbol": "NVDA",
        "as_of": session["as_of"],
        "target_date": session["next_session"],
        "status": "PREDICTED",
        "direction": "UP",
        "probability_up": 0.6,
        "model_version": "nvda-v1",
        "model_sha256": "0" * 64,
        "trained_through": session["as_of"],
        "data_sha256": "a" * 64,
        "drift_detected": False,
        "reason_code": "OK",
    }
    payload.update(overrides)
    return payload


def _evidence(**overrides: Any) -> dict[str, Any]:
    payload = {
        "schema_version": "1.0",
        "roll_no": ROLL,
        "session_id": SESSION,
        "event_id": "evt-0001",
        "evidence_id": "ev-0001",
        "timestamp_utc": "2026-01-05T14:30:05Z",
        "action": "PREDICT",
        "outcome": "ok",
        "model_version": "nvda-v1",
        "details": {"probability_up": 0.6},
    }
    payload.update(overrides)
    return payload


def _assert_error(response: Any, status: int) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error_code", "message"}
    assert body["error_code"]
    return body


def _open(client: TestClient) -> dict[str, Any]:
    response = client.post("/mock/open")
    assert response.status_code == 200, response.text
    return response.json()


# --------------------------------------------------------------------------- auth
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/v1/session"),
        ("GET", "/v1/bars"),
        ("POST", "/v1/predictions"),
        ("POST", "/v1/agent-events"),
    ],
)
@pytest.mark.parametrize(
    "headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN}]
)
def test_v1_requires_bearer_token(
    client: TestClient, method: str, path: str, headers: dict[str, str]
) -> None:
    response = client.request(method, path, headers=headers, json={})
    body = _assert_error(response, 401)
    assert TOKEN not in json.dumps(body)


# ------------------------------------------------------------------ session/bars
def test_waiting_session_has_null_event_fields_and_warmup_bars(
    client: TestClient, dates: list[str]
) -> None:
    session = _session(client)
    assert session == {
        "session_id": SESSION,
        "symbol": "NVDA",
        "mode": "REPLAY",
        "phase": "WAITING",
        "as_of": None,
        "next_session": None,
        "event_id": None,
        "deadline_utc": None,
        "poll_seconds": 5,
        "evidence_deadline_utc": None,
    }
    bars = client.get("/v1/bars", headers=AUTH).json()
    assert bars["session_id"] == SESSION
    assert bars["event_id"] is None
    assert bars["as_of"] is None
    assert [b["date"] for b in bars["bars"]] == dates[:WARMUP]
    first = bars["bars"][0]
    assert set(first) == {"date", "open", "high", "low", "close", "volume"}
    assert isinstance(first["volume"], int)
    assert isinstance(first["close"], float)


def test_open_releases_a_bar_and_sets_event_fields(client: TestClient, dates: list[str]) -> None:
    opened = _open(client)
    session = _session(client)
    assert session == opened
    assert session["phase"] == "OPEN"
    assert session["event_id"] == "evt-0001"
    assert session["as_of"] == dates[WARMUP]
    assert session["next_session"] == dates[WARMUP + 1]
    assert session["deadline_utc"] == "2026-01-05T14:31:30Z"
    assert session["evidence_deadline_utc"] is None

    bars = client.get("/v1/bars", params={"limit": 5}, headers=AUTH).json()
    assert bars["event_id"] == session["event_id"]
    assert bars["as_of"] == session["as_of"]
    assert [b["date"] for b in bars["bars"]] == dates[WARMUP - 4 : WARMUP + 1]

    assert _open(client)["event_id"] == "evt-0002"


@pytest.mark.parametrize("limit", ["0", "1501", "-3", "abc", "2.5"])
def test_bars_limit_out_of_range_is_422(client: TestClient, limit: str) -> None:
    _assert_error(client.get("/v1/bars", params={"limit": limit}, headers=AUTH), 422)


def test_bars_limit_bounds_and_default(client: TestClient) -> None:
    assert len(client.get("/v1/bars", params={"limit": 1}, headers=AUTH).json()["bars"]) == 1
    assert len(client.get("/v1/bars", params={"limit": 1500}, headers=AUTH).json()["bars"]) == (
        WARMUP
    )
    assert len(client.get("/v1/bars", headers=AUTH).json()["bars"]) == WARMUP


def test_open_without_a_following_row_is_409(make_client: Callable[..., TestClient]) -> None:
    client = make_client(warmup_rows=ROWS - 2)
    _open(client)
    before = _session(client)
    _assert_error(client.post("/mock/open"), 409)
    assert _session(client) == before


# ------------------------------------------------------------------- predictions
def test_prediction_accepted_then_idempotent_retry(client: TestClient) -> None:
    _open(client)
    payload = _prediction(_session(client))
    first = client.post("/v1/predictions", json=payload, headers=AUTH)
    assert first.status_code == 201, first.text
    receipt = first.json()
    assert set(receipt) == {"receipt_id", "accepted_at", "status"}
    assert RECEIPT_ID.match(receipt["receipt_id"])
    assert STAMP.match(receipt["accepted_at"])
    assert receipt["accepted_at"] == "2026-01-05T14:30:00Z"
    assert receipt["status"] == "ACCEPTED"

    retry = client.post("/v1/predictions", json=payload, headers=AUTH)
    assert retry.status_code == 200
    assert retry.json() == receipt

    changed = {**payload, "probability_up": 0.4, "direction": "DOWN"}
    _assert_error(client.post("/v1/predictions", json=changed, headers=AUTH), 409)


def test_prediction_identity_mismatch_is_403(client: TestClient) -> None:
    session = _open(client)
    _assert_error(
        client.post("/v1/predictions", json=_prediction(session, roll_no="other"), headers=AUTH),
        403,
    )
    _assert_error(
        client.post("/v1/predictions", json=_prediction(session, session_id="other"), headers=AUTH),
        403,
    )


def test_stale_event_is_409_but_accepted_retry_still_200(client: TestClient) -> None:
    first_event = _open(client)
    accepted = _prediction(first_event)
    receipt = client.post("/v1/predictions", json=accepted, headers=AUTH).json()
    client.post("/mock/close")
    assert _session(client)["phase"] == "CLOSED"

    retry = client.post("/v1/predictions", json=accepted, headers=AUTH)
    assert retry.status_code == 200
    assert retry.json() == receipt

    second_event = _open(client)
    client.post("/mock/close")
    _assert_error(client.post("/v1/predictions", json=_prediction(second_event), headers=AUTH), 409)
    third_event = _open(client)
    stale = _prediction(third_event, event_id=second_event["event_id"])
    _assert_error(client.post("/v1/predictions", json=stale, headers=AUTH), 409)


def test_deadline_passing_reports_closed(client: TestClient, clock: Clock) -> None:
    session = _open(client)
    clock.advance(90)
    assert _session(client)["phase"] == "OPEN"
    clock.advance(1)
    assert _session(client)["phase"] == "CLOSED"
    _assert_error(client.post("/v1/predictions", json=_prediction(session), headers=AUTH), 409)


def test_as_of_and_target_date_must_match_session(client: TestClient, dates: list[str]) -> None:
    session = _open(client)
    wrong_target = _prediction(session, target_date=dates[WARMUP + 2])
    _assert_error(client.post("/v1/predictions", json=wrong_target, headers=AUTH), 422)
    wrong_as_of = _prediction(session, as_of=dates[WARMUP - 1], trained_through=dates[WARMUP - 1])
    _assert_error(client.post("/v1/predictions", json=wrong_as_of, headers=AUTH), 422)


@pytest.mark.parametrize(
    "body",
    [b"not json", b"[1, 2]", b'{"schema_version": "1.0"}', b'{"probability_up": NaN}'],
)
def test_invalid_prediction_body_is_422(client: TestClient, body: bytes) -> None:
    _open(client)
    response = client.post(
        "/v1/predictions",
        content=body,
        headers={**AUTH, "Content-Type": "application/json"},
    )
    body_json = _assert_error(response, 422)
    assert TOKEN not in body_json["message"]


def test_envelope_rule_violation_is_422(client: TestClient) -> None:
    session = _open(client)
    bad = _prediction(session, direction="DOWN")  # p=0.6 requires UP
    _assert_error(client.post("/v1/predictions", json=bad, headers=AUTH), 422)


# ------------------------------------------------------------------ agent events
def test_agent_events_accept_retry_and_conflict(client: TestClient) -> None:
    payload = _evidence()
    first = client.post("/v1/agent-events", json=payload, headers=AUTH)
    assert first.status_code == 201, first.text
    receipt = first.json()
    assert RECEIPT_ID.match(receipt["receipt_id"])
    assert receipt["status"] == "ACCEPTED"

    retry = client.post("/v1/agent-events", json=payload, headers=AUTH)
    assert retry.status_code == 200
    assert retry.json() == receipt

    _assert_error(
        client.post("/v1/agent-events", json=_evidence(outcome="changed"), headers=AUTH), 409
    )
    nulls = _evidence(evidence_id="ev-0002", event_id=None, model_version=None)
    assert client.post("/v1/agent-events", json=nulls, headers=AUTH).status_code == 201


def test_agent_event_oversized_body_is_413(client: TestClient) -> None:
    payload = _evidence(details={"blob": "x" * (64 * 1024)})
    _assert_error(client.post("/v1/agent-events", json=payload, headers=AUTH), 413)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p.pop("details"),
        lambda p: p.update(extra=1),
        lambda p: p.update(schema_version="2.0"),
        lambda p: p.update(action="DANCE"),
        lambda p: p.update(timestamp_utc="2026-01-05T14:30:05+00:00"),
        lambda p: p.update(timestamp_utc="2026-13-45T99:30:05Z"),
        lambda p: p.update(evidence_id=""),
        lambda p: p.update(evidence_id="e" * 129),
        lambda p: p.update(outcome=""),
        lambda p: p.update(details=[1]),
        lambda p: p.update(event_id=7),
    ],
)
def test_invalid_agent_event_is_422(
    client: TestClient, mutate: Callable[[dict[str, Any]], Any]
) -> None:
    payload = _evidence()
    mutate(payload)
    _assert_error(client.post("/v1/agent-events", json=payload, headers=AUTH), 422)


def test_agent_event_identity_mismatch_is_403(client: TestClient) -> None:
    _assert_error(
        client.post("/v1/agent-events", json=_evidence(roll_no="other"), headers=AUTH), 403
    )
    _assert_error(
        client.post("/v1/agent-events", json=_evidence(session_id="other"), headers=AUTH), 403
    )


# ------------------------------------------------------------------------ finish
def test_finish_releases_final_bar_and_opens_evidence_window(
    make_client: Callable[..., TestClient], clock: Clock, dates: list[str]
) -> None:
    client = make_client(warmup_rows=ROWS - 2)
    _open(client)
    response = client.post("/mock/finish")
    assert response.status_code == 200
    session = _session(client)
    assert session == response.json()
    assert session["phase"] == "FINISHED"
    assert session["event_id"] is None
    assert session["next_session"] is None
    assert session["deadline_utc"] is None
    assert session["as_of"] == dates[-1]
    assert session["evidence_deadline_utc"] == "2026-01-05T14:40:00Z"

    bars = client.get("/v1/bars", params={"limit": 2}, headers=AUTH).json()
    assert bars["event_id"] is None
    assert bars["as_of"] == dates[-1]
    assert [b["date"] for b in bars["bars"]] == dates[-2:]
    _assert_error(client.post("/mock/open"), 409)

    clock.advance(600)
    assert client.post("/v1/agent-events", json=_evidence(), headers=AUTH).status_code == 201
    clock.advance(1)
    late = _evidence(evidence_id="ev-late")
    _assert_error(client.post("/v1/agent-events", json=late, headers=AUTH), 409)


# ------------------------------------------------------------------------ faults
@pytest.mark.parametrize("status", [503, 500])
def test_status_fault_is_returned_once(client: TestClient, status: int) -> None:
    assert client.post("/mock/faults", json={"session": [status]}).status_code == 200
    _assert_error(client.get("/v1/session", headers=AUTH), status)
    assert client.get("/v1/session", headers=AUTH).status_code == 200


def test_429_fault_has_retry_after(client: TestClient) -> None:
    client.post("/mock/faults", json={"bars": [429]})
    response = client.get("/v1/bars", headers=AUTH)
    _assert_error(response, 429)
    assert response.headers["Retry-After"] == "1"


def test_mismatch_and_malformed_bars_faults(client: TestClient) -> None:
    session = _open(client)
    client.post("/mock/faults", json={"bars": ["mismatch", "malformed"]})
    mismatch = client.get("/v1/bars", headers=AUTH).json()
    assert mismatch["event_id"] == "evt-9999"
    assert mismatch["bars"][-1]["close"] is not None
    malformed = client.get("/v1/bars", headers=AUTH).json()
    assert malformed["event_id"] == session["event_id"]
    assert malformed["bars"][-1]["close"] is None
    assert malformed["bars"][-2]["close"] is not None
    clean = client.get("/v1/bars", headers=AUTH).json()
    assert clean["bars"][-1]["close"] is not None


def test_accept_then_503_records_the_acceptance(client: TestClient) -> None:
    session = _open(client)
    client.post("/mock/faults", json={"predictions": ["accept_then_503"]})
    payload = _prediction(session)
    _assert_error(client.post("/v1/predictions", json=payload, headers=AUTH), 503)
    state = client.get("/mock/state").json()
    [record] = state["accepted_predictions"].values()
    retry = client.post("/v1/predictions", json=payload, headers=AUTH)
    assert retry.status_code == 200
    assert retry.json() == record["receipt"]


def test_timeout_fault_delays_then_handles(make_client: Callable[..., TestClient]) -> None:
    client = make_client(timeout_seconds=0.2)
    session = _open(client)
    client.post("/mock/faults", json={"session": ["timeout"], "predictions": ["timeout"]})
    assert client.get("/v1/session", headers=AUTH).status_code == 200
    response = client.post("/v1/predictions", json=_prediction(session), headers=AUTH)
    assert response.status_code == 201


@pytest.mark.parametrize(
    "faults",
    [{"bars": ["accept_then_503"]}, {"session": ["mismatch"]}, {"nope": [503]}, {"bars": 503}],
)
def test_invalid_fault_spec_is_422(client: TestClient, faults: dict[str, Any]) -> None:
    _assert_error(client.post("/mock/faults", json=faults), 422)


def test_market_methods_are_usable_directly(client: TestClient) -> None:
    market = client.app.state.market  # type: ignore[attr-defined]
    assert market.open_event()["event_id"] == "evt-0001"
    assert market.close_event()["phase"] == "CLOSED"
    assert market.add_faults({"session": [503]})["session"] == 1
    _assert_error(client.get("/v1/session", headers=AUTH), 503)
    assert market.finish()["phase"] == "FINISHED"
    with pytest.raises(MockError):
        market.open_event()


# ------------------------------------------------------------------------- state
def test_state_has_request_log_and_never_the_token(client: TestClient) -> None:
    session = _open(client)
    client.post("/v1/predictions", json=_prediction(session), headers=AUTH)
    client.post("/v1/agent-events", json=_evidence(), headers=AUTH)
    client.get("/v1/session", headers={"Authorization": "Bearer wrong"})
    response = client.get("/mock/state")
    assert response.status_code == 200
    assert TOKEN not in response.text
    assert "Bearer" not in response.text
    state = response.json()
    assert state["phase"] == "OPEN"
    assert state["visible"] == WARMUP + 1
    assert state["event_id"] == "evt-0001"
    assert state["accepted_evidence"] == 1
    assert len(state["accepted_predictions"]) == 1
    assert {"method": "POST", "path": "/v1/predictions", "status": 201} in state["request_log"]
    assert {"method": "GET", "path": "/v1/session", "status": 401} in state["request_log"]
    assert all(set(entry) == {"method", "path", "status"} for entry in state["request_log"])
    assert TOKEN not in repr(client.app.state.market.config)  # type: ignore[attr-defined]


def test_unknown_route_uses_error_shape(client: TestClient) -> None:
    _assert_error(client.get("/v1/nope", headers=AUTH), 404)
