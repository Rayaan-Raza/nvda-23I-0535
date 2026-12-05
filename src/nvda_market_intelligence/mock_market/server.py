"""A local mock of the instructor's REPLAY market API, for development and tests only.

The mock replays a ``date,open,high,low,close,volume`` CSV. ``warmup_rows`` bars are
visible at start (phase WAITING). Each event releases one more bar and asks for a
prediction of the following CSV row's date; ``finish`` releases the final bar.

Student-facing routes live under ``/v1`` and require ``Authorization: Bearer <token>``.
Admin routes under ``/mock`` (open, close, finish, faults, state) need NO auth: this
server is meant to bind to 127.0.0.1 only and must never be exposed. The admin state
view and the request log never contain headers or the token.

Fault injection: ``POST /mock/faults`` appends items to per-endpoint FIFO queues
(``session``, ``bars``, ``predictions``, ``agent_events``); each /v1 request to that
endpoint pops one item before normal handling. Items are an integer HTTP status,
``"timeout"``, ``"accept_then_503"`` (predictions only), ``"mismatch"`` or
``"malformed"`` (bars only).
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import threading
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nvda_market_intelligence.contracts import AgentAction, PredictionEnvelope

MAX_BODY_BYTES = 64 * 1024
DEFAULT_BARS_LIMIT = 750
MAX_BARS_LIMIT = 1500
MISMATCH_EVENT_ID = "evt-9999"
FAULT_ENDPOINTS = ("session", "bars", "predictions", "agent_events")
_STRING_FAULTS: dict[str, frozenset[str]] = {
    "session": frozenset({"timeout"}),
    "bars": frozenset({"timeout", "mismatch", "malformed"}),
    "predictions": frozenset({"timeout", "accept_then_503"}),
    "agent_events": frozenset({"timeout"}),
}
_AGENT_EVENT_KEYS = frozenset(
    {
        "schema_version",
        "roll_no",
        "session_id",
        "event_id",
        "evidence_id",
        "timestamp_utc",
        "action",
        "outcome",
        "model_version",
        "details",
    }
)
_RFC3339_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")
_ERROR_CODES = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    413: "PAYLOAD_TOO_LARGE",
    422: "INVALID_PAYLOAD",
    429: "RATE_LIMITED",
    500: "INTERNAL_ERROR",
    502: "BAD_GATEWAY",
    503: "SERVICE_UNAVAILABLE",
    504: "GATEWAY_TIMEOUT",
}

WAITING = "WAITING"
OPEN = "OPEN"
CLOSED = "CLOSED"
FINISHED = "FINISHED"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def rfc3339(moment: datetime) -> str:
    """RFC3339 UTC with a ``Z`` suffix, second precision."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class MockConfig:
    data_path: Path
    token: str
    roll_no: str
    session_id: str = "mock-session"
    warmup_rows: int = 300
    event_seconds: float = 90.0
    poll_seconds: int = 5
    evidence_window_seconds: float = 600.0
    timeout_seconds: float = 2.0
    now: Callable[[], datetime] = field(default=_utc_now)

    def __repr__(self) -> str:  # never leak the token through logs or tracebacks
        return (
            f"MockConfig(data_path={self.data_path!r}, roll_no={self.roll_no!r}, "
            f"session_id={self.session_id!r}, warmup_rows={self.warmup_rows})"
        )


class MockError(Exception):
    """An error response: ``{"error_code", "message"}`` with an HTTP status."""

    def __init__(
        self,
        status: int,
        message: str,
        error_code: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.error_code = error_code or _ERROR_CODES.get(status, "ERROR")
        self.headers = headers or {}

    def response(self) -> JSONResponse:
        return JSONResponse(
            {"error_code": self.error_code, "message": self.message},
            status_code=self.status,
            headers=self.headers,
        )


def fault_error(status: int) -> MockError:
    headers = {"Retry-After": "1"} if status == 429 else None
    return MockError(status, f"injected fault: HTTP {status}", headers=headers)


def _load_rows(path: Path) -> list[dict[str, Any]]:
    frame = pd.read_csv(path, dtype={"date": str})
    missing = {"date", "open", "high", "low", "close", "volume"} - set(frame.columns)
    if missing:
        raise ValueError(f"{path} is missing columns: {sorted(missing)}")
    return [
        {
            "date": str(row.date),
            "open": float(row.open),
            "high": float(row.high),
            "low": float(row.low),
            "close": float(row.close),
            "volume": int(row.volume),
        }
        for row in frame.itertuples(index=False)
    ]


def _is_str(value: object) -> bool:
    return isinstance(value, str)


def _validate_agent_event(obj: dict[str, Any]) -> None:
    keys = set(obj)
    if keys != _AGENT_EVENT_KEYS:
        problems = []
        if missing := sorted(_AGENT_EVENT_KEYS - keys):
            problems.append(f"missing keys: {missing}")
        if extra := sorted(keys - _AGENT_EVENT_KEYS):
            problems.append(f"unexpected keys: {extra}")
        raise MockError(422, "; ".join(problems))
    if obj["schema_version"] != "1.0":
        raise MockError(422, "schema_version must be '1.0'")
    for name in ("roll_no", "session_id"):
        if not _is_str(obj[name]) or not obj[name]:
            raise MockError(422, f"{name} must be a non-empty string")
    for name in ("event_id", "model_version"):
        if obj[name] is not None and not _is_str(obj[name]):
            raise MockError(422, f"{name} must be a string or null")
    evidence_id = obj["evidence_id"]
    if not _is_str(evidence_id) or not evidence_id or len(evidence_id) > 128:
        raise MockError(422, "evidence_id must be a non-empty string of at most 128 chars")
    stamp = obj["timestamp_utc"]
    if not _is_str(stamp) or not _RFC3339_Z.match(stamp):
        raise MockError(422, "timestamp_utc must be RFC3339 UTC ending in Z")
    try:
        datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError as exc:
        raise MockError(422, "timestamp_utc is not a valid timestamp") from exc
    if not _is_str(obj["action"]) or obj["action"] not in {a.value for a in AgentAction}:
        raise MockError(422, "action must be one of the AgentAction values")
    if not _is_str(obj["outcome"]) or not obj["outcome"]:
        raise MockError(422, "outcome must be a non-empty string")
    if not isinstance(obj["details"], dict):
        raise MockError(422, "details must be a JSON object")


def _validation_message(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors(include_url=False, include_input=False):
        loc = ".".join(str(p) for p in err["loc"]) or "payload"
        parts.append(f"{loc}: {err['msg']}")
    return "; ".join(parts) or "invalid payload"


def _reject_constant(name: str) -> None:
    raise ValueError(f"non-finite number {name} is not valid JSON")


def parse_json_object(raw: bytes) -> dict[str, Any]:
    try:
        obj = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, UnicodeDecodeError) as exc:
        raise MockError(422, "body is not valid JSON") from exc
    if not isinstance(obj, dict):
        raise MockError(422, "body must be a JSON object")
    return obj


class MockMarket:
    """All mutable mock state, guarded by one lock."""

    def __init__(self, config: MockConfig) -> None:
        self.config = config
        self._rows = _load_rows(Path(config.data_path))
        if not 1 <= config.warmup_rows <= len(self._rows):
            raise ValueError(f"warmup_rows must be within 1..{len(self._rows)}")
        self._lock = threading.Lock()
        self._visible = config.warmup_rows
        self._phase = WAITING
        self._event_count = 0
        self._event_id: str | None = None
        self._as_of: str | None = None
        self._next_session: str | None = None
        self._deadline: datetime | None = None
        self._finished_at: datetime | None = None
        self._predictions: dict[tuple[str, str, str | None], dict[str, Any]] = {}
        self._evidence: dict[tuple[str, str, str], dict[str, Any]] = {}
        self._faults: dict[str, deque[int | str]] = {name: deque() for name in FAULT_ENDPOINTS}
        self._request_log: list[dict[str, Any]] = []

    # ------------------------------------------------------------------ helpers
    @property
    def total_rows(self) -> int:
        return len(self._rows)

    def _now(self) -> datetime:
        return self.config.now()

    def _phase_locked(self, now: datetime) -> str:
        if self._phase == OPEN and self._deadline is not None and now > self._deadline:
            self._phase = CLOSED
        return self._phase

    def _session_locked(self, now: datetime) -> dict[str, Any]:
        phase = self._phase_locked(now)
        evidence_deadline = None
        if phase == FINISHED and self._finished_at is not None:
            evidence_deadline = rfc3339(
                self._finished_at + timedelta(seconds=self.config.evidence_window_seconds)
            )
        return {
            "session_id": self.config.session_id,
            "symbol": "NVDA",
            "mode": "REPLAY",
            "phase": phase,
            "as_of": self._as_of,
            "next_session": self._next_session,
            "event_id": self._event_id,
            "deadline_utc": rfc3339(self._deadline) if self._deadline else None,
            "poll_seconds": self.config.poll_seconds,
            "evidence_deadline_utc": evidence_deadline,
        }

    # ------------------------------------------------------------- admin actions
    def open_event(self) -> dict[str, Any]:
        """Release the next bar and open a prediction event for the row after it."""
        with self._lock:
            now = self._now()
            if self._phase_locked(now) == FINISHED:
                raise MockError(409, "session is finished")
            if self._visible + 1 >= len(self._rows):
                raise MockError(409, "no following row: cannot open another event")
            self._visible += 1
            self._event_count += 1
            self._event_id = f"evt-{self._event_count:04d}"
            self._as_of = self._rows[self._visible - 1]["date"]
            self._next_session = self._rows[self._visible]["date"]
            self._deadline = now + timedelta(seconds=self.config.event_seconds)
            self._phase = OPEN
            return self._session_locked(now)

    def close_event(self) -> dict[str, Any]:
        with self._lock:
            now = self._now()
            phase = self._phase_locked(now)
            if phase in (WAITING, FINISHED):
                raise MockError(409, f"no event to close in phase {phase}")
            self._phase = CLOSED
            return self._session_locked(now)

    def finish(self) -> dict[str, Any]:
        """Release the final bar (if any remains) and enter FINISHED. Idempotent."""
        with self._lock:
            now = self._now()
            if self._phase != FINISHED:
                if self._visible < len(self._rows):
                    self._visible += 1
                self._phase = FINISHED
                self._finished_at = now
                self._event_id = None
                self._next_session = None
                self._deadline = None
                self._as_of = self._rows[self._visible - 1]["date"]
            return self._session_locked(now)

    def can_open(self) -> bool:
        with self._lock:
            return self._phase != FINISHED and self._visible + 1 < len(self._rows)

    def add_faults(self, faults: dict[str, Any]) -> dict[str, int]:
        if not isinstance(faults, dict):
            raise MockError(422, "faults must be a JSON object")
        parsed: dict[str, list[int | str]] = {}
        for endpoint, items in faults.items():
            if endpoint not in FAULT_ENDPOINTS:
                raise MockError(422, f"unknown fault endpoint {endpoint!r}")
            if not isinstance(items, list):
                raise MockError(422, f"faults for {endpoint} must be a list")
            for item in items:
                if isinstance(item, bool) or not (
                    (isinstance(item, int) and 400 <= item <= 599)
                    or (isinstance(item, str) and item in _STRING_FAULTS[endpoint])
                ):
                    raise MockError(422, f"invalid fault {item!r} for {endpoint}")
            parsed[endpoint] = list(items)
        with self._lock:
            for endpoint, items in parsed.items():
                self._faults[endpoint].extend(items)
            return {name: len(queue) for name, queue in self._faults.items()}

    def pop_fault(self, endpoint: str) -> int | str | None:
        with self._lock:
            queue = self._faults[endpoint]
            return queue.popleft() if queue else None

    def record_request(self, method: str, path: str, status: int) -> None:
        with self._lock:
            self._request_log.append({"method": method, "path": path, "status": status})

    def state(self) -> dict[str, Any]:
        with self._lock:
            now = self._now()
            return {
                "phase": self._phase_locked(now),
                "visible": self._visible,
                "total_rows": len(self._rows),
                "event_id": self._event_id,
                "as_of": self._as_of,
                "next_session": self._next_session,
                "deadline_utc": rfc3339(self._deadline) if self._deadline else None,
                "accepted_predictions": {
                    "|".join(str(part) for part in key): record
                    for key, record in self._predictions.items()
                },
                "accepted_evidence": len(self._evidence),
                "pending_faults": {name: list(q) for name, q in self._faults.items()},
                "request_log": list(self._request_log),
            }

    # --------------------------------------------------------------- v1 handlers
    def session(self) -> dict[str, Any]:
        with self._lock:
            return self._session_locked(self._now())

    def bars(self, limit: int) -> dict[str, Any]:
        with self._lock:
            now = self._now()
            phase = self._phase_locked(now)
            start = max(0, self._visible - limit)
            return {
                "session_id": self.config.session_id,
                "event_id": self._event_id if phase != WAITING else None,
                "as_of": self._as_of if phase != WAITING else None,
                "bars": [dict(row) for row in self._rows[start : self._visible]],
            }

    def _check_identity(self, roll_no: object, session_id: object) -> None:
        if roll_no != self.config.roll_no:
            raise MockError(403, "roll_no does not match the authenticated identity")
        if session_id != self.config.session_id:
            raise MockError(403, "session_id does not match the current session")

    def submit_prediction(self, obj: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        try:
            envelope = PredictionEnvelope.model_validate(obj)
        except ValidationError as exc:
            raise MockError(422, _validation_message(exc)) from exc
        with self._lock:
            now = self._now()
            self._check_identity(envelope.roll_no, envelope.session_id)
            key = (envelope.session_id or "", envelope.roll_no, envelope.event_id)
            existing = self._predictions.get(key)
            if existing is not None:
                if existing["payload"] == obj:
                    return 200, dict(existing["receipt"])
                raise MockError(409, "a different prediction was already accepted for this event")
            phase = self._phase_locked(now)
            if (
                phase != OPEN
                or envelope.event_id != self._event_id
                or self._deadline is None
                or now > self._deadline
            ):
                raise MockError(409, "event is closed or stale")
            if envelope.as_of != self._as_of:
                raise MockError(422, f"as_of must equal the session as_of {self._as_of}")
            if envelope.target_date != self._next_session:
                raise MockError(
                    422, f"target_date must equal the session next_session {self._next_session}"
                )
            receipt = {
                "receipt_id": uuid.uuid4().hex,
                "accepted_at": rfc3339(now),
                "status": "ACCEPTED",
            }
            self._predictions[key] = {"payload": obj, "receipt": receipt}
            return 201, dict(receipt)

    def submit_agent_event(self, obj: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        _validate_agent_event(obj)
        with self._lock:
            now = self._now()
            self._check_identity(obj["roll_no"], obj["session_id"])
            key = (obj["session_id"], obj["roll_no"], obj["evidence_id"])
            existing = self._evidence.get(key)
            if existing is not None:
                if existing["payload"] == obj:
                    return 200, dict(existing["receipt"])
                raise MockError(409, "different evidence was already accepted for this evidence_id")
            if self._phase_locked(now) == FINISHED and self._finished_at is not None:
                cutoff = self._finished_at + timedelta(seconds=self.config.evidence_window_seconds)
                if now > cutoff:
                    raise MockError(409, "evidence window is closed")
            receipt = {
                "receipt_id": uuid.uuid4().hex,
                "accepted_at": rfc3339(now),
                "status": "ACCEPTED",
            }
            self._evidence[key] = {"payload": obj, "receipt": receipt}
            return 201, dict(receipt)


class _RequestLogMiddleware:
    """Pure ASGI middleware that records method, path and status (never headers)."""

    def __init__(self, app: ASGIApp, market: MockMarket) -> None:
        self.app = app
        self.market = market

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        status = 500

        async def _send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, _send)
        finally:
            self.market.record_request(scope["method"], scope["path"], status)


def _authorized(request: Request, token: str) -> bool:
    header = request.headers.get("authorization", "")
    scheme, _, credential = header.partition(" ")
    if scheme.lower() != "bearer" or not credential:
        return False
    return secrets.compare_digest(credential.strip().encode(), token.encode())


def create_mock_app(config: MockConfig) -> FastAPI:
    market = MockMarket(config)
    app = FastAPI(title="mock market API", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.market = market
    app.add_middleware(_RequestLogMiddleware, market=market)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return MockError(exc.status_code, str(exc.detail)).response()

    @app.exception_handler(MockError)
    async def _mock_error(_: Request, exc: MockError) -> JSONResponse:
        return exc.response()

    async def _pre(request: Request, endpoint: str) -> tuple[int | str | None, bytes]:
        """Pop a fault, read the body, apply status/timeout faults, then check auth."""
        fault = market.pop_fault(endpoint)
        raw = await request.body()
        if isinstance(fault, int):
            raise fault_error(fault)
        if fault == "timeout":
            await asyncio.sleep(config.timeout_seconds)
        if not _authorized(request, config.token):
            raise MockError(401, "missing or invalid bearer token")
        return fault, raw

    @app.get("/v1/session")
    async def get_session(request: Request) -> JSONResponse:
        await _pre(request, "session")
        return JSONResponse(market.session())

    @app.get("/v1/bars")
    async def get_bars(request: Request) -> JSONResponse:
        fault, _ = await _pre(request, "bars")
        raw_limit = request.query_params.get("limit")
        limit = DEFAULT_BARS_LIMIT
        if raw_limit is not None:
            try:
                limit = int(raw_limit)
            except ValueError as exc:
                raise MockError(422, "limit must be an integer") from exc
        if not 1 <= limit <= MAX_BARS_LIMIT:
            raise MockError(422, f"limit must be within 1..{MAX_BARS_LIMIT}")
        body = market.bars(limit)
        if fault == "mismatch":
            body["event_id"] = MISMATCH_EVENT_ID
        elif fault == "malformed" and body["bars"]:
            body["bars"][-1]["close"] = None
        return JSONResponse(body)

    @app.post("/v1/predictions")
    async def post_prediction(request: Request) -> JSONResponse:
        fault, raw = await _pre(request, "predictions")
        if len(raw) > MAX_BODY_BYTES:
            raise MockError(413, f"body exceeds {MAX_BODY_BYTES} bytes")
        status, receipt = market.submit_prediction(parse_json_object(raw))
        if fault == "accept_then_503":
            raise fault_error(503)
        return JSONResponse(receipt, status_code=status)

    @app.post("/v1/agent-events")
    async def post_agent_event(request: Request) -> JSONResponse:
        _, raw = await _pre(request, "agent_events")
        if len(raw) > MAX_BODY_BYTES:
            raise MockError(413, f"body exceeds {MAX_BODY_BYTES} bytes")
        status, receipt = market.submit_agent_event(parse_json_object(raw))
        return JSONResponse(receipt, status_code=status)

    @app.post("/mock/open")
    async def admin_open() -> JSONResponse:
        return JSONResponse(market.open_event())

    @app.post("/mock/close")
    async def admin_close() -> JSONResponse:
        return JSONResponse(market.close_event())

    @app.post("/mock/finish")
    async def admin_finish() -> JSONResponse:
        return JSONResponse(market.finish())

    @app.post("/mock/faults")
    async def admin_faults(request: Request) -> JSONResponse:
        return JSONResponse(market.add_faults(parse_json_object(await request.body())))

    @app.get("/mock/state")
    async def admin_state() -> JSONResponse:
        return JSONResponse(market.state())

    return app
