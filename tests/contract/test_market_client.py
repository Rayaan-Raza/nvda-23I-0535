"""Market client retry contract and the README data_sha256 algorithm (Gate 6)."""

from __future__ import annotations

import hashlib
import json

import httpx
import pytest

from nvda_market_intelligence.market.canonical import canonical_bytes, data_sha256
from nvda_market_intelligence.market.client import (
    MarketClient,
    MarketError,
    Outcome,
    encode_payload,
)

pytestmark = pytest.mark.contract

TOKEN = "sentinel-token-never-logged"  # noqa: S105 - test sentinel
RECEIPT = {"receipt_id": "r-1", "accepted_at": "2026-01-01T00:00:00Z", "status": "ACCEPTED"}


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.t += s


def scripted(responses: list[httpx.Response | Exception]):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        item = responses.pop(0) if len(responses) > 1 else responses[0]
        if isinstance(item, Exception):
            raise item
        return item

    return handler, seen


def make(responses: list[httpx.Response | Exception]):
    handler, seen = scripted(responses)
    clock = FakeClock()
    client = MarketClient(
        "http://mock",
        TOKEN,
        transport=httpx.MockTransport(handler),
        sleep=clock.sleep,
        clock=clock,
    )
    return client, seen, clock


PAYLOAD = encode_payload({"b": 1, "a": "x"})


@pytest.mark.parametrize(
    "first",
    [
        httpx.Response(503),
        httpx.Response(500),
        httpx.Response(502),
        httpx.Response(504),
        httpx.Response(429),
        httpx.ReadTimeout("slow"),
        httpx.ConnectError("down"),
    ],
)
def test_transient_failures_retry_identical_bytes(first) -> None:
    client, seen, _ = make([first, first, httpx.Response(201, json=RECEIPT)])
    result = client.post("/v1/predictions", PAYLOAD, deadline=60)
    assert result.outcome is Outcome.ACCEPTED
    assert result.receipt == RECEIPT
    assert len(seen) == 3
    assert {r.content for r in seen} == {PAYLOAD}
    assert all(r.headers["authorization"] == f"Bearer {TOKEN}" for r in seen)


def test_identical_retry_200_returns_original_receipt() -> None:
    client, _, _ = make([httpx.Response(200, json=RECEIPT)])
    result = client.post("/v1/predictions", PAYLOAD, deadline=60)
    assert result.outcome is Outcome.ACCEPTED
    assert result.receipt["receipt_id"] == "r-1"


@pytest.mark.parametrize("status", [400, 401, 403, 404, 413, 422])
def test_permanent_errors_are_never_blindly_retried(status: int) -> None:
    client, seen, _ = make([httpx.Response(status, json={"error_code": "X"})])
    result = client.post("/v1/predictions", PAYLOAD, deadline=60)
    assert result.outcome is Outcome.PERMANENT_ERROR
    assert len(seen) == 1


def test_409_is_conflict_or_closed_without_retry() -> None:
    client, seen, _ = make([httpx.Response(409, json={"error_code": "CONFLICT"})])
    assert client.post("/v1/predictions", PAYLOAD, deadline=60).outcome is Outcome.CONFLICT
    assert len(seen) == 1


def test_success_without_receipt_is_not_accepted() -> None:
    client, _, _ = make([httpx.Response(201, json={"status": "ACCEPTED"})])
    result = client.post("/v1/predictions", PAYLOAD, deadline=60)
    assert result.outcome is Outcome.PERMANENT_ERROR
    assert result.receipt is None


def test_retry_after_is_honoured() -> None:
    client, _, clock = make(
        [httpx.Response(429, headers={"Retry-After": "3"}), httpx.Response(201, json=RECEIPT)]
    )
    assert client.post("/v1/predictions", PAYLOAD, deadline=60).outcome is Outcome.ACCEPTED
    assert clock.sleeps == [3.0]


def test_backoff_doubles_and_is_capped() -> None:
    client, _, clock = make([httpx.Response(503)])
    result = client.post("/v1/predictions", PAYLOAD, deadline=30)
    assert result.outcome is Outcome.DEADLINE
    assert clock.sleeps[:5] == [0.5, 1.0, 2.0, 4.0, 5.0]
    assert max(clock.sleeps) == 5.0
    assert clock.t <= 30


def test_retrying_stops_at_the_deadline() -> None:
    client, seen, clock = make([httpx.Response(503)])
    result = client.post("/v1/predictions", PAYLOAD, deadline=2.0)
    assert result.outcome is Outcome.DEADLINE
    assert clock.t <= 2.0
    assert len(seen) == len(result.attempts) >= 2


def test_attempt_callback_numbers_attempts() -> None:
    client, _, _ = make([httpx.Response(503), httpx.Response(201, json=RECEIPT)])
    seen: list[int] = []
    client.post(
        "/v1/predictions", PAYLOAD, 60, on_attempt=lambda a: seen.append(a.attempt_no),
        first_attempt_no=4,
    )  # fmt: skip
    assert seen == [4, 5]


def test_get_retries_transient_then_raises_on_permanent() -> None:
    client, seen, _ = make([httpx.Response(503), httpx.Response(200, json={"phase": "WAITING"})])
    assert client.session(deadline=60) == {"phase": "WAITING"}
    assert len(seen) == 2
    bad, _, _ = make([httpx.Response(401)])
    with pytest.raises(MarketError) as err:
        bad.bars(750, deadline=60)
    assert err.value.status == 401


def test_get_gives_up_at_deadline() -> None:
    client, _, _ = make([httpx.Response(503)])
    with pytest.raises(MarketError, match="deadline"):
        client.session(deadline=1.0)


def test_bars_sends_limit() -> None:
    client, seen, _ = make([httpx.Response(200, json={"bars": []})])
    client.bars(123, deadline=10)
    assert seen[0].url.params["limit"] == "123"


def test_token_is_not_in_repr() -> None:
    client, _, _ = make([httpx.Response(200)])
    assert TOKEN not in repr(client)


def test_encode_payload_is_stable() -> None:
    assert encode_payload({"b": 1, "a": [1.5, None]}) == b'{"a":[1.5,null],"b":1}'


# ---- README reference data_sha256 ------------------------------------------------------
def _reference(bars):  # verbatim shape of the README algorithm
    ordered = sorted(bars, key=lambda b: b["date"])
    return hashlib.sha256(
        json.dumps(
            ordered, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode("utf-8")
    ).hexdigest()


BARS = [
    {"date": "2018-01-03", "open": 2.0, "high": 3.0, "low": 1.0, "close": 2.5, "volume": 10},
    {"date": "2018-01-02", "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 20},
]


def test_data_sha256_matches_reference_and_is_order_independent() -> None:
    assert data_sha256(BARS) == _reference(BARS)
    assert data_sha256(list(reversed(BARS))) == data_sha256(BARS)


def test_duplicate_dates_keep_stable_input_order() -> None:
    a = dict(BARS[0], close=2.6)
    dup = [BARS[0], a]
    assert data_sha256(dup) == _reference(dup)
    assert data_sha256(dup) != data_sha256([a, BARS[0]])


def test_unknown_keys_are_hashed_as_received_and_nan_is_none() -> None:
    extra = [dict(BARS[0], vendor="x")]
    assert data_sha256(extra) == _reference(extra)
    assert data_sha256([dict(BARS[0], close=float("nan"))]) is None
    assert canonical_bytes(BARS).startswith(b'[{"close":1.5')
