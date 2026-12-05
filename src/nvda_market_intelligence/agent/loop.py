"""The autonomous replay agent: a state machine over the README session phases (D-017).

WAITING   no prediction; keep polling.
OPEN      verify identity, decide once, persist exact bytes, submit with retries.
CLOSED    no new decision; a PENDING row may still recover its receipt.
FINISHED  stop prediction polling; deliver queued evidence until the evidence cutoff.

Prediction always comes first; central evidence is delivered afterwards and never
delays a submission. Offline mode never constructs a market client.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

import httpx
import pandas as pd

from nvda_market_intelligence.agent.decide import Decision, _frame, decide
from nvda_market_intelligence.agent.evidence import EvidenceLog
from nvda_market_intelligence.agent.ledger import Ledger, OutboxRow
from nvda_market_intelligence.config import Settings
from nvda_market_intelligence.contracts import AgentAction, AgentState, ReasonCode
from nvda_market_intelligence.lifecycle import retrain as R
from nvda_market_intelligence.lifecycle.drift import (
    DriftReport,
    EpisodeState,
    advance_episode,
    check_drift,
)
from nvda_market_intelligence.lifecycle.registry import LoadedModel, ModelRegistry, RegistryError
from nvda_market_intelligence.market.client import (
    Attempt,
    MarketClient,
    MarketError,
    Outcome,
    encode_payload,
    utc_deadline_to_monotonic,
)
from nvda_market_intelligence.persistence.state import FileStateStore

log = logging.getLogger(__name__)

RUNTIME_URL_KEY: Final = "market_api_url"
LEDGER_FILENAME: Final = "agent_ledger.sqlite3"
EPISODE_KEY: Final = "drift_episode"
MAX_EVIDENCE_BYTES: Final = 64 * 1024
RECOVERY_SECONDS: Final = 30.0  # bound on one recovery pass for a PENDING row
EVENT_FALLBACK_SECONDS: Final = 60.0  # when the session gives no usable deadline

ClientFactory = Callable[[str], MarketClient]


class Agent:
    def __init__(
        self,
        settings: Settings,
        *,
        state_dir: Path,
        model_dir: Path,
        client_factory: ClientFactory | None = None,
        http_timeout: float = 10.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self.roll_no = settings.roll_no
        self.ledger = Ledger(Path(state_dir) / LEDGER_FILENAME)
        self.store = FileStateStore(state_dir)
        token = settings.market_api_token.get_secret_value() if settings.market_api_token else ""
        self._token = token
        self.evidence = EvidenceLog(
            settings.evidence_path, roll_no=self.roll_no, forbidden=(token,)
        )
        self.registry = ModelRegistry(model_dir)
        self._http_timeout = http_timeout
        self._client_factory = client_factory or self._default_client
        self._clients: dict[str, MarketClient] = {}
        self._sleep = sleep
        self._clock = clock
        self._model_version: str | None = None
        self._drift = False
        self.stop_event = threading.Event()
        self._retrain_lock = threading.Lock()
        self.retrain_thread: threading.Thread | None = None

    # ------------------------------------------------------------------ plumbing
    def _default_client(self, base_url: str) -> MarketClient:
        return MarketClient(base_url, self._token, timeout=self._http_timeout, clock=self._clock)

    def client(self, base_url: str) -> MarketClient:
        if base_url not in self._clients:
            self._clients[base_url] = self._client_factory(base_url)
        return self._clients[base_url]

    def close(self) -> None:
        for c in self._clients.values():
            c.close()
        self.ledger.close()

    def base_url(self) -> str | None:
        """Runtime URL (plan 8.5) wins over MARKET_API_URL; None means NOT_CONFIGURED."""
        return self.ledger.get_config(RUNTIME_URL_KEY) or self.settings.market_api_url

    def _status(self, state: AgentState, action: AgentAction | None = None, **extra: Any) -> None:
        fields: dict[str, Any] = {
            "roll_no": self.roll_no,
            "state": state,
            "model_version": self._model_version,
            "drift_detected": self._drift,
            **extra,
        }
        if action is not None:
            fields["last_action"] = action
        self.store.update_agent_status(**fields)

    def _model(self) -> LoadedModel | None:
        try:
            model = self.registry.load_active()
        except (RegistryError, OSError) as exc:  # ModelIntegrityError is a RegistryError
            log.error("no verified model: %s", exc)
            self._model_version = None
            return None
        self._model_version = model.version
        return model

    def _event(
        self,
        action: AgentAction,
        outcome: str,
        *,
        session_id: str | None,
        event_id: str | None,
        details: dict[str, Any],
        base_url: str | None,
    ) -> None:
        """Log locally and, in replay, queue the README evidence event for delivery."""
        record = self.evidence.agent_event(
            session_id=session_id,
            event_id=event_id,
            action=action.value,
            outcome=outcome,
            model_version=self._model_version,
            details=details,
        )
        if base_url is None or session_id is None:
            return
        body: dict[str, Any] = {
            "schema_version": "1.0",
            "roll_no": self.roll_no,
            "session_id": session_id,
            "event_id": event_id,
            "timestamp_utc": record["timestamp_utc"],
            "action": action.value,
            "outcome": outcome,
            "model_version": self._model_version,
            "details": details,
        }
        body["evidence_id"] = hashlib.sha256(encode_payload(body)).hexdigest()[:32]
        raw = encode_payload(body)
        if len(raw) > MAX_EVIDENCE_BYTES:
            body["details"] = {"truncated": True, "original_bytes": len(raw)}
            raw = encode_payload(body)
        self.ledger.add_evidence(session_id, body["evidence_id"], raw, base_url)

    # ------------------------------------------------------------------- offline
    def run_offline(self) -> Decision:
        """Decide once on DATASET_PATH. No network client is ever constructed."""
        self._status(AgentState.PROCESSING, AgentAction.FETCH)
        frame = pd.read_csv(self.settings.dataset_path, dtype={"date": str})
        bars = frame.to_dict(orient="records")
        model = self._model()
        as_of = str(bars[-1]["date"]) if bars else "1970-01-01"
        decision = decide(
            bars,
            roll_no=self.roll_no,
            session_id=None,
            event_id=None,
            as_of=as_of,
            target_date=None,
            model=model,
        )
        self._record_decision(decision, session_id=None, event_id=None, base_url=None)
        self._status(AgentState.FINISHED, AgentAction.PREDICT)
        return decision

    # -------------------------------------------------------------------- replay
    def _record_decision(
        self,
        decision: Decision,
        *,
        session_id: str | None,
        event_id: str | None,
        base_url: str | None,
    ) -> None:
        env = decision.envelope
        self.store.record_prediction_attempt(env)
        self.store.count_prediction(env.status.value)
        ids = {"session_id": session_id, "event_id": event_id, "base_url": base_url}
        valid = env.reason_code is not ReasonCode.INVALID_DATA
        if not valid:
            self.store.count_validation_failure()
        self._event(
            AgentAction.VALIDATE,
            "PASS" if valid else "FAIL",
            details={k: v for k, v in decision.details.items() if k == "validation"},
            **ids,
        )
        self._event(
            AgentAction.PREDICT,
            env.status.value,
            details={
                "reason_code": env.reason_code.value,
                "probability_up": env.probability_up,
                "data_sha256": env.data_sha256,
            },
            **ids,
        )

    def _submit(self, row: OutboxRow, deadline: float) -> Outcome:
        """Send the stored bytes (never re-encoded) and settle the outbox row."""
        payload = json.loads(row.payload)
        attempts = row.attempts

        def on_attempt(a: Attempt) -> None:
            nonlocal attempts
            attempts = a.attempt_no
            receipt = a.body if a.http_status in (200, 201) else None
            self.evidence.prediction_attempt(
                session_id=row.session_id,
                event_id=row.event_id,
                attempt_no=a.attempt_no,
                payload=payload,
                http_status=a.http_status,
                receipt=receipt if isinstance(receipt, dict) else None,
                error=a.error or (None if a.http_status in (200, 201) else json.dumps(a.body)),
            )

        result = self.client(row.base_url).post(
            "/v1/predictions",
            row.payload,
            deadline,
            on_attempt=on_attempt,
            first_attempt_no=row.attempts + 1,
        )
        state = {
            Outcome.ACCEPTED: "ACCEPTED",
            Outcome.CONFLICT: "CLOSED_UNSENT",
            Outcome.PERMANENT_ERROR: "FAILED",
            Outcome.DEADLINE: "PENDING",
        }[result.outcome]
        last = result.attempts[-1] if result.attempts else None
        self.ledger.update_prediction(
            row,
            state=state,
            attempts=attempts,
            receipt=result.receipt,
            error=None if last is None else last.error or str(last.http_status),
        )
        ids = {"session_id": row.session_id, "event_id": row.event_id, "base_url": row.base_url}
        if result.outcome is Outcome.ACCEPTED and result.receipt is not None:
            self._status(
                AgentState.PROCESSING,
                AgentAction.SUBMIT,
                last_event_id=row.event_id,
                last_receipt_id=result.receipt["receipt_id"],
            )
            self._event(
                AgentAction.SUBMIT,
                "ACCEPTED",
                details={"receipt_id": result.receipt["receipt_id"], "attempts": attempts},
                **ids,
            )
        else:
            self.store.count_submission_failure()
            self._event(
                AgentAction.SUBMIT,
                state,
                details={"http_status": result.http_status, "attempts": attempts},
                **ids,
            )
        return result.outcome

    def _drift_check(self, bars: list[dict[str, Any]]) -> DriftReport:
        try:
            report = check_drift(_frame(bars))
        except Exception as exc:  # monitoring must never block a prediction
            log.error("drift check failed: %s", exc)
            report = DriftReport("ERROR")
        if report.status in ("OK", "DRIFT"):
            self._drift = report.drift
            self.store.set_drift(report.drift)
        return report

    def _episode(
        self,
        report: DriftReport,
        bars: list[dict[str, Any]],
        as_of: str,
        model: LoadedModel | None,
        ids: dict[str, Any],
    ) -> None:
        raw = self.ledger.get_config(EPISODE_KEY)
        ep = EpisodeState.from_dict(json.loads(raw) if raw else None)
        new, should_retrain = advance_episode(ep, report, str(ids["event_id"]))
        self.ledger.set_config(EPISODE_KEY, json.dumps(ep.to_dict()), set_by="agent")
        if new:
            self._event(
                AgentAction.RETRAIN_REQUESTED,
                "REQUESTED",
                details={"episode_id": ep.episode_id, "drifted": list(report.drifted_features)},
                **ids,
            )
        if should_retrain:
            self.start_retrain(_frame(bars), as_of, model, ids, ep)

    def start_retrain(
        self,
        frame: pd.DataFrame,
        as_of: str,
        model: LoadedModel | None,
        ids: dict[str, Any],
        ep: EpisodeState,
    ) -> bool:
        """Train in a background thread so polling and submission never wait."""
        if not self._retrain_lock.acquire(blocking=False):
            return False  # one retrain at a time

        def work() -> None:
            try:
                self._event(AgentAction.TRAIN, "STARTED", details={"as_of": as_of}, **ids)
                try:
                    result = R.retrain(frame, self.registry, model, as_of=as_of)
                except Exception as exc:
                    log.exception("retraining failed")
                    result = R.RetrainResult(R.FAILED, [f"{type(exc).__name__}: {exc}"])
                details = result.to_dict()
                if result.outcome == R.BLOCKED:
                    self._event(AgentAction.TRAIN, R.BLOCKED, details=details, **ids)
                else:
                    self._event(AgentAction.QUALITY_CHECK, result.outcome, details=details, **ids)
                    action = (
                        AgentAction.PROMOTE if result.outcome == R.PROMOTED else AgentAction.REJECT
                    )
                    self._event(action, result.outcome, details=details, **ids)
                    self.store.count_retrain(
                        {"PROMOTED": "promoted", "REJECTED": "rejected"}.get(
                            result.outcome, "failed"
                        )
                    )
                ep.state = (
                    result.outcome if result.outcome != R.FAILED else "BLOCKED_INSUFFICIENT_LABELS"
                )
                self.ledger.set_config(EPISODE_KEY, json.dumps(ep.to_dict()), set_by="agent")
                if result.outcome == R.PROMOTED:
                    self._model()
            finally:
                self._retrain_lock.release()

        self.retrain_thread = threading.Thread(target=work, name="retrain", daemon=True)
        self.retrain_thread.start()
        return True

    def recover_pending(self) -> None:
        """Restart recovery: resend PENDING rows byte-for-byte to the URL they were sent to."""
        for row in self.ledger.pending_predictions():
            log.info("recovering pending prediction for %s", row.event_id)
            self._submit(row, self._clock() + RECOVERY_SECONDS)

    def deliver_evidence(self, deadline: float) -> int:
        """Deliver queued evidence until the deadline. Returns how many are still pending."""
        for r in self.ledger.pending_evidence():
            if self._clock() >= deadline or self.stop_event.is_set():
                break
            client = self.client(r["base_url"])
            result = client.post("/v1/agent-events", bytes(r["payload"]), deadline)
            state = {Outcome.ACCEPTED: "ACCEPTED", Outcome.DEADLINE: "PENDING"}.get(
                result.outcome, "FAILED"
            )
            last = result.attempts[-1] if result.attempts else None
            error = None if last is None or state == "ACCEPTED" else (last.error or str(last.body))
            self.ledger.update_evidence(
                r["session_id"],
                r["evidence_id"],
                state=state,
                attempts=r["attempts"] + len(result.attempts),
                receipt=result.receipt,
                error=error,
            )
            self.evidence.evidence_receipt(
                payload=json.loads(r["payload"]),
                http_status=result.http_status,
                receipt=result.receipt,
                error=error,
            )
        return len(self.ledger.pending_evidence())

    def _handle_open(self, client: MarketClient, base_url: str, session: dict[str, Any]) -> None:
        session_id, event_id = session.get("session_id"), session.get("event_id")
        if not event_id or session_id != self.settings.session_id:
            log.error("session identity mismatch; not predicting")
            self._status(AgentState.ERROR)
            return
        if self.ledger.get_prediction(session_id, self.roll_no, event_id) is not None:
            return  # already decided: a repeated OPEN poll adds nothing
        started = self._clock()
        deadline = utc_deadline_to_monotonic(
            session.get("deadline_utc"), self._clock, EVENT_FALLBACK_SECONDS
        )
        self._status(AgentState.PROCESSING, AgentAction.FETCH, last_event_id=event_id)
        bars_resp = client.bars(self.settings.bars_limit, deadline)
        if (
            bars_resp.get("session_id") != session_id
            or bars_resp.get("event_id") != event_id
            or bars_resp.get("as_of") != session.get("as_of")
        ):
            log.warning("bars identity does not match the session; discarding and re-polling")
            self._event(
                AgentAction.FETCH,
                "DISCARDED_MISMATCH",
                session_id=session_id,
                event_id=event_id,
                details={"bars_event_id": bars_resp.get("event_id")},
                base_url=base_url,
            )
            return
        raw = encode_payload(bars_resp)
        snap = self.evidence.snapshot(session_id, f"{event_id}_bars", raw)
        bars = bars_resp.get("bars") if isinstance(bars_resp.get("bars"), list) else []
        self._event(
            AgentAction.FETCH,
            "OK",
            session_id=session_id,
            event_id=event_id,
            details={"n_bars": len(bars), "snapshot": snap.name},
            base_url=base_url,
        )
        report = self._drift_check(bars)
        model = self._model()
        decision = decide(
            bars,
            roll_no=self.roll_no,
            session_id=session_id,
            event_id=event_id,
            as_of=str(session["as_of"]),
            target_date=session.get("next_session"),
            model=model,
            drift_detected=report.drift,
        )
        payload = encode_payload(decision.payload)
        try:
            row = self.ledger.add_prediction(session_id, self.roll_no, event_id, payload, base_url)
        except sqlite3.IntegrityError:
            return  # another decision already exists for this event
        self._record_decision(decision, session_id=session_id, event_id=event_id, base_url=base_url)
        outcome = self._submit(row, deadline)
        if outcome is Outcome.ACCEPTED:
            self.store.observe_latency(max(0.0, self._clock() - started))
        # Monitoring and retraining only after the prediction is on its way.
        ids = {"session_id": session_id, "event_id": event_id, "base_url": base_url}
        self._event(AgentAction.DRIFT_CHECK, report.status, details=report.to_dict(), **ids)
        self._episode(report, bars, str(session["as_of"]), model, ids)

    def step(self) -> float | None:
        """One poll cycle. Returns seconds to wait, or None when the session is over."""
        base_url = self.base_url()
        if base_url is None:
            self._status(AgentState.NOT_CONFIGURED)
            return self.settings.poll_seconds
        client = self.client(base_url)
        self.recover_pending()
        session = client.session(self._clock() + max(self.settings.poll_seconds, 5.0))
        poll = float(session.get("poll_seconds") or self.settings.poll_seconds)
        phase = session.get("phase")
        if phase == "WAITING":
            self._status(AgentState.WAITING)
        elif phase == "OPEN":
            self._handle_open(client, base_url, session)
            decided = self.ledger.get_prediction(
                str(session.get("session_id")), self.roll_no, str(session.get("event_id"))
            )
            if decided is None:  # discarded mismatch or identity error: re-poll soon
                poll = min(poll, 1.0)
        elif phase == "CLOSED":
            self._status(AgentState.CLOSED)
        elif phase == "FINISHED":
            self._status(AgentState.FINISHED)
            cutoff = utc_deadline_to_monotonic(
                session.get("evidence_deadline_utc"), self._clock, 0.0
            )
            pending = self.deliver_evidence(cutoff)
            if pending == 0 or self._clock() >= cutoff:
                return None
            return poll
        else:
            log.warning("unknown session phase %r", phase)
        # Evidence after the prediction, bounded so it never eats the next poll.
        self.deliver_evidence(self._clock() + poll)
        return poll

    def run_replay(self, max_steps: int | None = None) -> None:
        self._status(AgentState.STARTING)
        steps = 0
        while not self.stop_event.is_set():
            try:
                wait = self.step()
            except (MarketError, httpx.HTTPError) as exc:
                log.error("poll failed: %s", exc)
                self._status(AgentState.ERROR)
                wait = self.settings.poll_seconds
            if wait is None:
                log.info("session finished and evidence delivered (or cutoff reached)")
                return
            steps += 1
            if max_steps is not None and steps >= max_steps:
                return
            self._sleep(wait)
