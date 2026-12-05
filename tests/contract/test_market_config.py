"""Instructor API URL window (owner plan 8.5, Gate 9)."""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from nvda_market_intelligence.agent.ledger import Ledger
from nvda_market_intelligence.api import app as app_module
from nvda_market_intelligence.api import market_config as mc
from nvda_market_intelligence.config import Settings

pytestmark = pytest.mark.contract

ADMIN = "admin-sentinel-xyz"
TOKEN = "market-sentinel-xyz"  # noqa: S105 - test sentinel


def _settings(tmp_path, **extra):
    env = {
        "ROLL_NO": "23I-0535",
        "DATA_MODE": "replay",
        "MARKET_API_TOKEN": TOKEN,
        "SESSION_ID": "s",
        "EVIDENCE_PATH": str(tmp_path / "evidence"),
        "CONFIG_ADMIN_TOKEN": ADMIN,
        **extra,
    }
    return Settings.from_env(env)


@pytest.fixture
def client(tmp_path, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        if request.url.host == "good.example":
            return httpx.Response(200, json={"phase": "WAITING"})
        return httpx.Response(404)

    real_build = mc.build_router
    monkeypatch.setattr(
        app_module,
        "build_router",
        lambda s, lp, er: real_build(s, lp, er, transport=httpx.MockTransport(handler)),
    )
    app = app_module.create_app(
        _settings(tmp_path), state_dir=tmp_path / "state", model_dir=tmp_path / "models"
    )
    return TestClient(app), tmp_path


def _put(c, url, token=ADMIN):
    return c.put(
        "/config/market-api",
        json={"market_api_url": url},
        headers={"Authorization": f"Bearer {token}"},
    )


def test_page_loads_and_unset_url_is_not_ready(client) -> None:
    c, _ = client
    page = c.get("/")
    assert page.status_code == 200 and "Instructor API URL" in page.text
    cfg = c.get("/config/market-api").json()
    assert cfg["market_api_url"] is None and cfg["source"] == "unset"
    ready = c.get("/ready")
    assert ready.status_code == 503 and ready.json()["reason"] == "market API URL not configured"


def test_put_requires_admin_token(client) -> None:
    c, _ = client
    assert _put(c, "https://good.example", token="wrong").status_code == 401  # noqa: S106
    assert c.put("/config/market-api", json={"market_api_url": "x"}).status_code == 401


@pytest.mark.parametrize(
    "url",
    [
        "https://good.example/v1",
        "http://good.example",
        "https://user:pw@good.example",
        "https://good.example/?q=1",
        "ftp://good.example",
        "https://bad.example",  # probe returns 404
    ],
)
def test_invalid_or_unreachable_urls_are_rejected_and_old_url_kept(client, url) -> None:
    c, _ = client
    assert _put(c, "https://good.example").status_code == 200
    resp = _put(c, url)
    assert resp.status_code == 422
    assert c.get("/config/market-api").json()["market_api_url"] == "https://good.example"


def test_valid_url_persists_is_logged_and_counted(client) -> None:
    c, tmp = client
    resp = _put(c, "https://good.example/")
    assert resp.status_code == 200
    assert resp.json()["market_api_url"] == "https://good.example"
    led = Ledger(tmp / "state" / "agent_ledger.sqlite3")
    assert led.get_config("market_api_url") == "https://good.example"
    led.close()
    lines = (tmp / "evidence" / "agent_events.jsonl").read_text(encoding="utf-8").splitlines()
    ev = json.loads(lines[-1])
    assert ev["action"] == "CONFIG_CHANGE" and ev["outcome"] == "APPLIED"
    assert "nvda_market_api_config_changes_total 1.0" in c.get("/metrics").text
    body = c.get("/config/market-api").text
    assert TOKEN not in body and ADMIN not in body
    for path in (tmp / "evidence").rglob("*"):
        assert TOKEN not in path.read_text(encoding="utf-8")


def test_rate_limit_and_disable_switch(client, tmp_path) -> None:
    c, _ = client
    codes = [_put(c, "https://good.example").status_code for _ in range(6)]
    assert codes[:5] == [200] * 5 and codes[5] == 429
    off = app_module.create_app(
        _settings(tmp_path, ALLOW_RUNTIME_API_URL="false"),
        state_dir=tmp_path / "s2",
        model_dir=tmp_path / "m2",
    )
    assert _put(TestClient(off), "https://good.example").status_code == 403


def test_localhost_http_is_allowed_for_mock_testing() -> None:
    assert mc.normalise_url("http://127.0.0.1:8100/") == "http://127.0.0.1:8100"
    assert mc.normalise_url("http://mock-market:8100") == "http://mock-market:8100"
