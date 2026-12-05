"""Instructor API URL window (owner plan 8.5, D-020).

GET /                    one static page with the URL modal
GET /config/market-api   active URL and its source; never the token
PUT /config/market-api   admin-token protected, rate limited, validated and probed
"""

from __future__ import annotations

import contextlib
import ipaddress
import secrets
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Header, Request
from fastapi.responses import HTMLResponse, JSONResponse

from nvda_market_intelligence.agent.evidence import EvidenceLog
from nvda_market_intelligence.agent.ledger import Ledger
from nvda_market_intelligence.config import Settings

RUNTIME_URL_KEY = "market_api_url"
LOCAL_HTTP_HOSTS = {"localhost", "mock-market"}
PROBE_TIMEOUT = 5.0
RATE_LIMIT = (5, 60.0)  # PUTs per window seconds


class UrlError(ValueError):
    pass


def normalise_url(raw: str) -> str:
    url = (raw or "").strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise UrlError("URL must be an absolute https:// URL")
    if parts.username or parts.password:
        raise UrlError("URL must not contain credentials")
    if parts.query or parts.fragment:
        raise UrlError("URL must not contain a query string or fragment")
    if url.endswith("/v1"):
        raise UrlError("use the base URL without the /v1 suffix")
    if parts.scheme == "http":
        host = parts.hostname
        local = host in LOCAL_HTTP_HOSTS
        with contextlib.suppress(ValueError):
            local = local or ipaddress.ip_address(host).is_loopback
        if not local:
            raise UrlError("http is allowed only for localhost or the local mock; use https")
    return url


def probe(url: str, token: str, transport: httpx.BaseTransport | None = None) -> str | None:
    """None when GET <url>/v1/session returns 200 with a JSON object, else the reason."""
    try:
        with httpx.Client(timeout=PROBE_TIMEOUT, transport=transport) as client:
            resp = client.get(f"{url}/v1/session", headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError:
        return "unreachable"
    if resp.status_code != 200:
        return f"HTTP {resp.status_code}"
    try:
        body = resp.json()
    except ValueError:
        return "session response is not JSON"
    return None if isinstance(body, dict) else "session response is not an object"


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>NVDA agent: instructor API URL</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
body{font-family:system-ui,sans-serif;margin:2rem;color:#1f2328}
#modal{display:none;position:fixed;inset:0;background:rgba(0,0,0,.4)}
#box{background:#fff;max-width:28rem;margin:10vh auto;padding:1.5rem;border-radius:8px}
input{width:100%;padding:.5rem;margin:.25rem 0 .75rem;box-sizing:border-box}
button{padding:.4rem 1rem;margin-right:.5rem}#msg{min-height:1.2rem}
</style></head><body>
<h1>NVDA Market Intelligence agent</h1>
<p>Active instructor API URL: <code id="active">loading...</code> <small id="src"></small>
<button id="change">Change</button></p>
<div id="modal" role="dialog" aria-modal="true" aria-labelledby="t"><div id="box">
<h2 id="t">Instructor API URL</h2>
<label for="url">Instructor API URL</label>
<input id="url" type="url" placeholder="https://&lt;instructor-host&gt;" autocomplete="off">
<label for="admin">Admin token</label>
<input id="admin" type="password" autocomplete="off">
<p id="msg" role="status"></p>
<button id="save">Save</button><button id="cancel">Cancel</button></div></div>
<script>
const $=id=>document.getElementById(id);
async function load(){const r=await fetch('/config/market-api');const c=await r.json();
$('active').textContent=c.market_api_url||'not configured';$('src').textContent='('+c.source+')';
if(!c.market_api_url&&c.allow_runtime){open_()}}
function open_(){$('msg').textContent='';$('modal').style.display='block';$('url').focus()}
$('change').onclick=open_;$('cancel').onclick=()=>{$('modal').style.display='none'};
$('save').onclick=async()=>{$('msg').textContent='Checking...';
const r=await fetch('/config/market-api',{method:'PUT',headers:{'Content-Type':'application/json',
'Authorization':'Bearer '+$('admin').value},body:JSON.stringify({market_api_url:$('url').value})});
const b=await r.json();if(r.ok){
$('msg').textContent='Saved \\u2014 agent will use this URL from the next poll.';
$('admin').value='';setTimeout(()=>{$('modal').style.display='none';load()},1200)}
else{$('msg').textContent='Not saved: '+(b.message||r.status)}};
load();
</script></body></html>
"""


def build_router(
    settings: Settings,
    ledger_path: Path,
    evidence_root: Path,
    transport: httpx.BaseTransport | None = None,
) -> APIRouter:
    router = APIRouter()
    lock = threading.Lock()
    recent: deque[float] = deque()

    def ledger() -> Ledger:
        return Ledger(ledger_path)

    def current() -> dict[str, Any]:
        led = ledger()
        try:
            row = led.config_row(RUNTIME_URL_KEY)
        finally:
            led.close()
        if row and row["value"]:
            return {"market_api_url": row["value"], "source": "runtime",
                    "set_at_utc": row["set_at_utc"], "set_by": row["set_by"]}  # fmt: skip
        if settings.market_api_url:
            return {"market_api_url": settings.market_api_url, "source": "env",
                    "set_at_utc": None, "set_by": None}  # fmt: skip
        return {"market_api_url": None, "source": "unset", "set_at_utc": None, "set_by": None}

    def error(status: int, code: str, message: str) -> JSONResponse:
        return JSONResponse({"error_code": code, "message": message}, status_code=status)

    @router.get("/", response_class=HTMLResponse)
    def page() -> HTMLResponse:
        return HTMLResponse(PAGE)

    @router.get("/config/market-api")
    def get_config() -> dict[str, Any]:
        return {**current(), "allow_runtime": settings.allow_runtime_api_url}

    @router.put("/config/market-api")
    async def put_config(
        request: Request, authorization: str | None = Header(default=None)
    ) -> JSONResponse:
        admin = settings.config_admin_token
        if not settings.allow_runtime_api_url or admin is None:
            return error(403, "DISABLED", "runtime URL changes are disabled")
        scheme, _, given = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not secrets.compare_digest(
            given.strip().encode(), admin.get_secret_value().encode()
        ):
            return error(401, "UNAUTHORIZED", "admin token required")
        now = time.monotonic()
        with lock:
            while recent and now - recent[0] > RATE_LIMIT[1]:
                recent.popleft()
            if len(recent) >= RATE_LIMIT[0]:
                return error(429, "RATE_LIMITED", "too many changes; try again in a minute")
            recent.append(now)
        try:
            body = await request.json()
            url = normalise_url(str(body.get("market_api_url", "")))
        except UrlError as exc:
            return error(422, "INVALID_URL", str(exc))
        except (ValueError, AttributeError):
            return error(422, "INVALID_BODY", 'expected {"market_api_url": "..."}')
        token = settings.market_api_token.get_secret_value() if settings.market_api_token else ""
        reason = probe(url, token, transport)
        old = current()["market_api_url"]
        log = EvidenceLog(evidence_root, roll_no=settings.roll_no, forbidden=(token,))
        details = {"old_url": old, "new_url": url, "probe": reason or "OK"}
        if reason is not None:
            log.agent_event(session_id=settings.session_id, event_id=None, action="CONFIG_CHANGE",
                            outcome="REJECTED", model_version=None, details=details)  # fmt: skip
            return error(422, "PROBE_FAILED", f"{url}/v1/session check failed: {reason}")
        led = ledger()
        try:
            led.set_config(RUNTIME_URL_KEY, url, set_by="url-window")
        finally:
            led.close()
        log.agent_event(session_id=settings.session_id, event_id=None, action="CONFIG_CHANGE",
                        outcome="APPLIED", model_version=None, details=details)  # fmt: skip
        return JSONResponse(
            {**current(), "message": "Saved; the agent uses it from the next poll."}
        )

    return router
