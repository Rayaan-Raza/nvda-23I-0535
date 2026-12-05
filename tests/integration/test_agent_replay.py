"""End-to-end replay agent against the local mock market, served by uvicorn (Gate 6)."""

from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

import httpx
import joblib  # noqa: F401 - registry dependency
import pytest
import uvicorn
from sklearn.linear_model import LogisticRegression

from nvda_market_intelligence.agent.ledger import Ledger
from nvda_market_intelligence.agent.loop import RUNTIME_URL_KEY, Agent
from nvda_market_intelligence.config import Settings
from nvda_market_intelligence.features.build import FEATURE_COLUMNS
from nvda_market_intelligence.lifecycle.registry import ModelRegistry, sha256_bytes
from nvda_market_intelligence.lifecycle.train import serialize
from nvda_market_intelligence.market.client import Outcome
from nvda_market_intelligence.mock_market.server import MockConfig, create_mock_app
from nvda_market_intelligence.models.evaluate import make_dataset

pytestmark = pytest.mark.integration

TOKEN = "sentinel-replay-token-xyz"  # noqa: S105 - test sentinel
ROLL = "23I-0535"
SESSION = "mock-session"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def world(tmp_path: Path, make_bars):
    bars = make_bars(400, seed=3)
    csv = tmp_path / "nvda.csv"
    bars.to_csv(csv, index=False)
    # A small verified model trained only on the warm-up rows (trained_through <= as_of).
    data = make_dataset(bars.iloc[:200].reset_index(drop=True))
    model = LogisticRegression(C=0.1).fit(data[list(FEATURE_COLUMNS)].to_numpy(), data["y"])
    art = serialize(model)
    reg = ModelRegistry(tmp_path / "models")
    reg.register(
        "nvda-v1",
        art,
        {
            "model_version": "nvda-v1",
            "model_sha256": sha256_bytes(art),
            "trained_through": str(data["label_date"].max()),
            "feature_columns": list(FEATURE_COLUMNS),
        },
    )
    reg.activate("nvda-v1", reason="test")

    app = create_mock_app(
        MockConfig(data_path=csv, token=TOKEN, roll_no=ROLL, warmup_rows=300, event_seconds=60)
    )
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    url = f"http://127.0.0.1:{port}"
    env = {
        "ROLL_NO": ROLL,
        "DATA_MODE": "replay",
        "MARKET_API_URL": url,
        "MARKET_API_TOKEN": TOKEN,
        "SESSION_ID": SESSION,
        "EVIDENCE_PATH": str(tmp_path / "evidence"),
        "DATASET_PATH": str(csv),
        "POLL_SECONDS": "1",
    }

    made: list = []

    def agent() -> Agent:
        made.append(
            Agent(
                Settings.from_env(env),
                state_dir=tmp_path / "state",
                model_dir=tmp_path / "models",
                sleep=lambda s: time.sleep(min(s, 0.05)),
            )
        )
        return made[-1]

    w = {"market": app.state.market, "url": url, "agent": agent, "tmp": tmp_path, "env": env}
    yield w
    for a in made:
        a.close()  # idempotent: httpx and sqlite tolerate a second close
    server.should_exit = True
    thread.join(timeout=5)


def _lines(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def _posts(market, path="/v1/predictions"):
    return [r for r in market.state()["request_log"] if r["path"] == path]


def test_waiting_makes_no_submission(world) -> None:
    a = world["agent"]()
    a.step()
    assert _posts(world["market"]) == []
    status = json.loads((world["tmp"] / "state" / "agent_status.json").read_text())
    assert status["state"] == "WAITING"


def test_open_submits_exactly_once_and_repeat_poll_adds_nothing(world) -> None:
    m, a = world["market"], world["agent"]()
    m.open_event()
    a.step()
    a.step()
    a.step()
    accepted = m.state()["accepted_predictions"]
    assert len(accepted) == 1
    assert len(_posts(m)) == 1
    (rec,) = accepted.values()
    assert rec["payload"]["status"] == "PREDICTED"
    ev = world["tmp"] / "evidence"
    preds = _lines(ev / "predictions.jsonl")
    assert len(preds) == 1 and preds[0]["http_status"] == 201
    assert preds[0]["receipt"]["receipt_id"] == rec["receipt"]["receipt_id"]
    assert set(preds[0]) == {
        "timestamp_utc", "roll_no", "session_id", "event_id", "attempt_no", "payload",
        "http_status", "receipt", "error",
    }  # fmt: skip
    status = json.loads((world["tmp"] / "state" / "agent_status.json").read_text())
    assert status["last_receipt_id"] == rec["receipt"]["receipt_id"]
    assert status["model_version"] == "nvda-v1"
    assert list((ev / "snapshots").rglob("*.json"))


def test_closed_makes_no_new_payload(world) -> None:
    m, a = world["market"], world["agent"]()
    m.open_event()
    m.close_event()
    a.step()
    assert _posts(m) == []
    status = json.loads((world["tmp"] / "state" / "agent_status.json").read_text())
    assert status["state"] == "CLOSED"


def test_transient_faults_retry_identical_bytes(world) -> None:
    m, a = world["market"], world["agent"]()
    m.add_faults({"predictions": [503, 429, "accept_then_503"]})
    m.open_event()
    a.step()
    preds = _lines(world["tmp"] / "evidence" / "predictions.jsonl")
    assert [p["http_status"] for p in preds] == [503, 429, 503, 200]
    assert len({json.dumps(p["payload"], sort_keys=True) for p in preds}) == 1
    assert len(m.state()["accepted_predictions"]) == 1
    assert a.ledger.pending_predictions() == []


def test_permanent_error_is_not_retried(world) -> None:
    m, a = world["market"], world["agent"]()
    m.add_faults({"predictions": [422]})
    m.open_event()
    a.step()
    a.step()
    assert len(_posts(m)) == 1
    metrics = json.loads((world["tmp"] / "state" / "metrics.json").read_text())
    assert metrics["submission_failures_total"] == 1


def test_mismatch_is_discarded_then_repolled(world) -> None:
    m, a = world["market"], world["agent"]()
    m.add_faults({"bars": ["mismatch"]})
    m.open_event()
    a.step()
    assert _posts(m) == []
    a.step()
    assert len(m.state()["accepted_predictions"]) == 1


def test_malformed_bars_abstain_invalid_data_and_keep_snapshot(world) -> None:
    m, a = world["market"], world["agent"]()
    m.add_faults({"bars": ["malformed"]})
    m.open_event()
    a.step()
    (rec,) = m.state()["accepted_predictions"].values()
    assert rec["payload"]["status"] == "ABSTAINED"
    assert rec["payload"]["reason_code"] == "INVALID_DATA"
    (snap,) = (world["tmp"] / "evidence" / "snapshots").rglob("*.json")
    assert json.loads(snap.read_bytes())["bars"][-1]["close"] is None


def test_restart_resends_the_same_pending_bytes(world, monkeypatch) -> None:
    m = world["market"]
    m.open_event()
    first = world["agent"]()
    monkeypatch.setattr(Agent, "_submit", lambda self, row, deadline: Outcome.DEADLINE)
    first.step()  # decision persisted, "crash" before sending
    first.close()
    monkeypatch.undo()
    second = world["agent"]()
    ledger = second.ledger
    (pending,) = ledger.pending_predictions()
    second.step()
    (rec,) = m.state()["accepted_predictions"].values()
    assert json.loads(pending.payload) == rec["payload"]
    assert ledger.pending_predictions() == []
    assert len(_posts(m)) == 1  # no second decision


def test_finished_delivers_evidence_and_stops(world) -> None:
    m, a = world["market"], world["agent"]()
    m.open_event()
    a.step()
    m.finish()
    assert a.step() is None
    assert m.state()["accepted_evidence"] >= 3
    receipts = _lines(world["tmp"] / "evidence" / "agent_receipts.jsonl")
    assert receipts and all(r["receipt"] for r in receipts)
    events = _lines(world["tmp"] / "evidence" / "agent_events.jsonl")
    assert {"FETCH", "VALIDATE", "PREDICT", "SUBMIT"} <= {e["action"] for e in events}
    for p in (world["tmp"] / "evidence").rglob("*"):
        if p.is_file():
            assert TOKEN not in p.read_text(encoding="utf-8")


def test_runtime_url_precedence(world, tmp_path) -> None:
    a = world["agent"]()
    assert a.base_url() == world["url"]
    a.ledger.set_config(RUNTIME_URL_KEY, "http://127.0.0.1:1", set_by="test")
    assert a.base_url() == "http://127.0.0.1:1"
    assert a.ledger.set_config(RUNTIME_URL_KEY, None, set_by="test") == "http://127.0.0.1:1"
    assert a.base_url() == world["url"]


def test_ledger_unique_event_constraint(tmp_path) -> None:
    import sqlite3

    led = Ledger(tmp_path / "l.sqlite3")
    led.add_prediction("s", "r", "e", b"{}", "http://x")
    with pytest.raises(sqlite3.IntegrityError):
        led.add_prediction("s", "r", "e", b"{}", "http://x")
    led.close()


def test_offline_mode_never_touches_the_network(world, monkeypatch) -> None:
    def no_network(*_a, **_k):
        raise AssertionError("offline mode opened a network connection")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(httpx.Client, "send", no_network)
    env = {**world["env"], "DATA_MODE": "offline"}
    agent = Agent(
        Settings.from_env(env),
        state_dir=world["tmp"] / "offline-state",
        model_dir=world["tmp"] / "models",
        client_factory=no_network,
    )
    decision = agent.run_offline()
    assert decision.envelope.session_id is None
    assert decision.envelope.status.value in ("PREDICTED", "ABSTAINED")
    assert agent.ledger.pending_predictions() == []
    agent.close()


def test_confirmed_drift_requests_one_retrain_without_blocking_prediction(
    world, monkeypatch
) -> None:
    from nvda_market_intelligence.agent import loop
    from nvda_market_intelligence.lifecycle.drift import DriftReport

    monkeypatch.setattr(loop, "check_drift", lambda _frame: DriftReport("DRIFT", {}, ("ret_1",)))
    m, a = world["market"], world["agent"]()
    for _ in range(3):
        m.open_event()
        a.step()
        if a.retrain_thread is not None:
            a.retrain_thread.join(timeout=30)
    accepted = list(m.state()["accepted_predictions"].values())
    assert len(accepted) == 3
    assert all(r["payload"]["drift_detected"] is True for r in accepted)
    events = _lines(world["tmp"] / "evidence" / "agent_events.jsonl")
    actions = [e["action"] for e in events]
    assert actions.count("DRIFT_CHECK") == 3
    assert actions.count("RETRAIN_REQUESTED") == 1
    train = [e for e in events if e["action"] == "TRAIN" and e["outcome"] != "STARTED"]
    # 300-301 visible bars cannot supply 250 training + 60 evaluation rows: blocked, retried.
    assert train and all(e["outcome"] == "BLOCKED_INSUFFICIENT_LABELS" for e in train)
    status = json.loads((world["tmp"] / "state" / "agent_status.json").read_text())
    assert status["drift_detected"] is True
