"""HTTP client for the instructor market API with deadline-bounded retries (D-017).

Retry policy:
* transport errors / timeouts, 503 and 429 -> retry the IDENTICAL bytes with
  exponential backoff (0.5 s doubling, max 5 s; Retry-After wins when given)
  until the deadline;
* 401, 403, 422 -> never blind-retried (configuration or contract error);
* 409 -> closed, stale or conflicting: stop;
* 200 / 201 -> success; a POST is accepted only with a receipt.
The bearer token is attached per request and never logged or returned.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Final

import httpx

log = logging.getLogger("nvda.market.client")

RETRYABLE_STATUS: Final = frozenset({429, 500, 502, 503, 504})
PERMANENT_STATUS: Final = frozenset({400, 401, 403, 404, 413, 422})
BACKOFF_START: Final = 0.5
BACKOFF_MAX: Final = 5.0


class Outcome(StrEnum):
    ACCEPTED = "ACCEPTED"  # 201 new receipt or 200 identical retry
    CONFLICT = "CONFLICT"  # 409
    PERMANENT_ERROR = "PERMANENT_ERROR"  # 401/403/422/...
    DEADLINE = "DEADLINE"  # transient failures until the deadline


@dataclass
class Attempt:
    attempt_no: int
    http_status: int | None
    body: Any
    error: str | None


@dataclass
class PostResult:
    outcome: Outcome
    receipt: dict[str, Any] | None
    http_status: int | None
    attempts: list[Attempt] = field(default_factory=list)


class MarketError(RuntimeError):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def _retry_after(resp: httpx.Response) -> float | None:
    value = resp.headers.get("Retry-After")
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


def _body(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except ValueError:
        return {"raw": resp.text[:500]}


class MarketClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = 10.0,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._token = token
        self._sleep = sleep
        self._clock = clock
        self._http = httpx.Client(base_url=self.base_url, timeout=timeout, transport=transport)

    def close(self) -> None:
        self._http.close()

    def __repr__(self) -> str:
        return f"MarketClient(base_url={self.base_url!r})"

    def _headers(self, json_body: bool = False) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        if json_body:
            headers["Content-Type"] = "application/json"
        return headers

    # ---- GETs: retried for transient failures until `deadline` (monotonic seconds) ----
    def _get(self, path: str, params: dict[str, Any] | None, deadline: float) -> dict[str, Any]:
        delay = BACKOFF_START
        while True:
            try:
                resp = self._http.get(path, params=params, headers=self._headers())
            except httpx.HTTPError as exc:
                error, wait = type(exc).__name__, delay
            else:
                if resp.status_code == 200:
                    return resp.json()
                if resp.status_code not in RETRYABLE_STATUS:
                    raise MarketError(f"GET {path} -> {resp.status_code}", resp.status_code)
                error, wait = f"HTTP {resp.status_code}", _retry_after(resp) or delay
            if self._clock() + wait > deadline:
                raise MarketError(f"GET {path} failed until deadline: {error}")
            log.warning("GET %s transient failure (%s); retrying in %.1fs", path, error, wait)
            self._sleep(wait)
            delay = min(delay * 2, BACKOFF_MAX)

    def session(self, deadline: float) -> dict[str, Any]:
        return self._get("/v1/session", None, deadline)

    def bars(self, limit: int, deadline: float) -> dict[str, Any]:
        return self._get("/v1/bars", {"limit": limit}, deadline)

    # ---- POSTs: identical bytes on every attempt ---------------------------------------
    def post(
        self,
        path: str,
        payload_bytes: bytes,
        deadline: float,
        on_attempt: Callable[[Attempt], None] | None = None,
        first_attempt_no: int = 1,
    ) -> PostResult:
        result = PostResult(Outcome.DEADLINE, None, None)
        delay = BACKOFF_START
        attempt_no = first_attempt_no
        while True:
            try:
                resp = self._http.post(
                    path, content=payload_bytes, headers=self._headers(json_body=True)
                )
            except httpx.HTTPError as exc:
                attempt = Attempt(attempt_no, None, None, type(exc).__name__)
                wait = delay
            else:
                body = _body(resp)
                attempt = Attempt(attempt_no, resp.status_code, body, None)
                wait = _retry_after(resp) or delay
            result.attempts.append(attempt)
            result.http_status = attempt.http_status
            if on_attempt is not None:
                on_attempt(attempt)
            status = attempt.http_status
            if status in (200, 201):
                if isinstance(attempt.body, dict) and attempt.body.get("receipt_id"):
                    result.outcome, result.receipt = Outcome.ACCEPTED, attempt.body
                    return result
                attempt.error = "success status without a receipt"
                result.outcome = Outcome.PERMANENT_ERROR
                return result
            if status == 409:
                result.outcome = Outcome.CONFLICT
                return result
            if status is not None and status not in RETRYABLE_STATUS:
                result.outcome = Outcome.PERMANENT_ERROR
                return result
            if self._clock() + wait > deadline:
                result.outcome = Outcome.DEADLINE
                return result
            self._sleep(wait)
            delay = min(delay * 2, BACKOFF_MAX)
            attempt_no += 1


def encode_payload(payload: dict[str, Any]) -> bytes:
    """Stable bytes for a payload; stored once and resent verbatim on every retry."""
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


def utc_deadline_to_monotonic(
    deadline_utc: str | None, clock: Callable[[], float], fallback: float
) -> float:
    """Convert the server's RFC3339 deadline to this process's monotonic clock."""
    if not deadline_utc:
        return clock() + fallback
    try:
        when = datetime.fromisoformat(deadline_utc.replace("Z", "+00:00"))
    except ValueError:
        return clock() + fallback
    return clock() + (when - datetime.now(UTC)).total_seconds()
