"""Local mock of the Meta endpoints NADIA calls (Graph API for Facebook Login / Pages, Marketing API, revocation).

Served on loopback under ``/__provider/<host>/<path>``; :mod:`e2e.isolation` rewrites the production clients' requests
here, so the real NADIA clients (URL building, ``appsecret_proof``, Authorization headers, error classification) run
unchanged. Response shapes follow the mocked contracts of the backend suite (``tests/test_facebook.py`` ``FakeGraph``,
``tests/test_ads_studio_rules.py`` ``FakeMeta``) and docs/ADS.md. Every value is synthetic. Nothing here is a claim
about live Meta behaviour (that is ADS-L1).

Scenario rules (``POST /__control/mock/scenario``) make a matching request time out (optionally after applying it),
fail with a provider error, or drop the connection; each rule fires ``times`` times (``null`` = always).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import threading
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

API_VERSION = "v26.0"
APP_ID = "5550001"
APP_SECRET = "e2e-synthetic-facebook-app-secret"
ADS_TOKEN = "e2e-synthetic-marketing-api-token"
LOGIN_USER_ID = "7700001"
USER_SHORT = "e2e-synthetic-user-short-token"
USER_LONG = "e2e-synthetic-user-long-token"
PAGES = [
    {"id": "1010", "name": "Alpha Synthetic Page", "category": "Financial service", "followers_count": 5100, "fan_count": 4900,
     "access_token": "e2e-synthetic-page-token-1010", "tasks": ["CREATE_CONTENT", "MODERATE", "ANALYZE"]},
    {"id": "2020", "name": "Alpha Second Synthetic Page", "category": "Community", "followers_count": 120, "fan_count": 110,
     "access_token": "e2e-synthetic-page-token-2020", "tasks": ["ANALYZE"]},
]
SECRET_PARAMS = {"access_token", "appsecret_proof", "client_secret", "fb_exchange_token", "code", "input_token"}


@dataclass
class Rule:
    method: str
    path: re.Pattern[str]
    mode: str  # timeout | timeout_after_apply | error | drop
    times: int | None = 1
    status: int = 400
    body: dict | None = None
    delay: float = 5.0


@dataclass
class MockState:
    requests: list[dict] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)
    statuses: dict[str, str] = field(default_factory=dict)
    budgets: dict[str, str] = field(default_factory=dict)
    names: dict[str, dict] = field(default_factory=dict)  # object id -> {"name", "edge", "account"}
    account: dict[str, Any] = field(default_factory=dict)
    token_valid: bool = True
    next_id: int = 120_000_000_000_001
    lock: threading.Lock = field(default_factory=threading.Lock)

    def reset(self) -> None:
        with self.lock:
            self.requests.clear()
            self.rules.clear()
            self.statuses.clear()
            self.budgets.clear()
            self.names.clear()
            self.account = {"account_status": 1, "disable_reason": 0, "currency": "INR", "spend_cap": "0", "amount_spent": "0",
                            "name": "Synthetic ad account"}
            self.token_valid = True
            self.next_id = 120_000_000_000_001

    def new_id(self) -> str:
        with self.lock:
            value, self.next_id = self.next_id, self.next_id + 1
            return str(value)

    def match(self, method: str, path: str) -> Rule | None:
        with self.lock:
            for rule in self.rules:
                if rule.method in (method, "*") and rule.path.search(path) and rule.times != 0:
                    if rule.times is not None:
                        rule.times -= 1
                    return rule
        return None


STATE = MockState()
STATE.reset()


def _redact(pairs: dict[str, str]) -> dict[str, str]:
    return {k: ("[redacted]" if k in SECRET_PARAMS else v) for k, v in pairs.items()}


def _error(code: int, status: int = 400, subcode: int | None = None, message: str = "Synthetic provider error") -> JSONResponse:
    err: dict[str, Any] = {"message": message, "type": "OAuthException", "code": code}
    if subcode:
        err["error_subcode"] = subcode
    return JSONResponse({"error": err}, status_code=status)


def _proof_ok(params: dict[str, str]) -> bool:
    token = params.get("access_token") or ""
    expected = hmac.new(APP_SECRET.encode(), token.encode(), hashlib.sha256).hexdigest()
    return params.get("appsecret_proof") == expected


async def provider(request: Request) -> Response:
    host = request.path_params["host"]
    raw_path = request.path_params["path"]
    path = raw_path.split("/", 1)[1] if raw_path.startswith(f"{API_VERSION}/") else raw_path
    params = dict(request.query_params)
    body_bytes = await request.body()
    body: Any = None
    ctype = request.headers.get("content-type", "")
    if body_bytes and ctype.startswith("application/json"):
        body = json.loads(body_bytes)
    elif body_bytes and ctype.startswith("application/x-www-form-urlencoded"):
        body = dict(parse_qsl(body_bytes.decode()))
    elif body_bytes:
        body = {"_bytes": len(body_bytes)}
    entry = {"method": request.method, "host": host, "path": path, "query": _redact(params),
             "body": _redact(body) if isinstance(body, dict) else body,
             "authorization": "bearer" if request.headers.get("authorization", "").lower().startswith("bearer ") else None}
    with STATE.lock:
        STATE.requests.append(entry)

    rule = STATE.match(request.method, path)
    if rule is not None:
        entry["scenario"] = rule.mode
        if rule.mode == "error":
            return JSONResponse(rule.body or {"error": {"message": "Synthetic provider rejection", "code": 100}}, status_code=rule.status)
        if rule.mode == "drop":
            raise ConnectionAbortedError("synthetic dropped connection")
        if rule.mode == "timeout_after_apply":
            _answer(host, path, request.method, params, body, request)
        await asyncio.sleep(rule.delay)  # longer than the client's timeout: the client sees no answer
        return _error(2, status=503, message="Synthetic late answer")
    return _answer(host, path, request.method, params, body, request)


def _answer(host: str, path: str, method: str, params: dict, body: Any, request: Request) -> Response:  # noqa: C901 - a router
    if host != "graph.facebook.com":
        return _error(100, subcode=33, message=f"Synthetic mock: {host} is not simulated")
    parts = path.split("/")
    if parts == ["oauth", "access_token"]:
        if params.get("client_id") != APP_ID or params.get("client_secret") != APP_SECRET:
            return _error(101, message="Synthetic: invalid client")
        if params.get("grant_type") == "fb_exchange_token":
            if params.get("fb_exchange_token") != USER_SHORT:
                return _error(190)
            return JSONResponse({"access_token": USER_LONG, "token_type": "bearer", "expires_in": 5_184_000})
        if params.get("code") != "e2e-synthetic-code":
            return _error(100, message="Synthetic: invalid verification code")
        return JSONResponse({"access_token": USER_SHORT, "token_type": "bearer"})

    header = request.headers.get("authorization", "")
    bearer = header.split(" ", 1)[1] if header.lower().startswith("bearer ") else None
    if len(parts) == 2 and parts[1] == "permissions" and parts[0] != "me":
        # Grant removal (Unit 6): DELETE /{app-scoped-user-id}/permissions with the app access token (Bearer).
        if bearer != f"{APP_ID}|{APP_SECRET}" or parts[0] != LOGIN_USER_ID:
            return _error(190)
        if method == "DELETE":
            return JSONResponse({"success": True})
        return JSONResponse({"data": []})
    if bearer is not None:
        return _marketing(path, parts, method, params, body, bearer)

    token = params.get("access_token")
    if parts == ["debug_token"]:  # inspected with the app token: Meta needs no appsecret_proof here
        if token != f"{APP_ID}|{APP_SECRET}":
            return _error(190)
        return JSONResponse({"data": {"app_id": APP_ID, "type": "PAGE", "is_valid": STATE.token_valid, "expires_at": 0,
                                      "data_access_expires_at": 0, "scopes": ["pages_show_list", "pages_read_engagement",
                                      "pages_manage_posts", "pages_manage_engagement", "read_insights", "pages_read_user_content"]}})
    if token and not _proof_ok(params):
        return _error(100, message="Synthetic: appsecret_proof missing or wrong")
    if parts[0] == "me":
        if token != USER_LONG:
            return _error(190)
        if parts == ["me", "permissions"]:
            granted = ["pages_show_list", "pages_read_engagement", "pages_manage_posts", "pages_manage_engagement", "read_insights",
                       "pages_read_user_content"]
            return JSONResponse({"data": [{"permission": p, "status": "granted"} for p in granted]})
        if parts == ["me", "accounts"]:
            return JSONResponse({"data": PAGES, "paging": {"cursors": {"before": "a"}}})
        if parts == ["me"]:
            return JSONResponse({"id": LOGIN_USER_ID})
    page_tokens = {p["access_token"]: p["id"] for p in PAGES}
    if token not in page_tokens:
        return _error(190)
    if method in ("POST", "DELETE"):
        return JSONResponse({"success": True})
    node = parts[0]
    page = next((p for p in PAGES if p["id"] == node), None)
    if len(parts) == 1:
        if page:
            return JSONResponse({k: v for k, v in page.items() if k not in ("access_token", "tasks")})
        return _error(100, subcode=33)
    edge = parts[1]
    if edge in ("posts", "scheduled_posts", "comments", "subscribed_apps", "published_posts"):
        return JSONResponse({"data": []})
    if edge == "insights":
        return JSONResponse({"data": []})
    return _error(100, subcode=33)


def _marketing(path: str, parts: list[str], method: str, params: dict, body: Any, token: str) -> Response:
    if token != ADS_TOKEN:
        return _error(190, message="Synthetic: invalid OAuth access token")
    if path == "search":
        return JSONResponse({"data": [{"key": "111", "name": "Testpur", "country_code": "IN", "region": "Uttar Pradesh"}]})
    if path.endswith("/insights"):
        return JSONResponse({"data": []})
    if path.endswith("adimages") and method == "POST":
        return JSONResponse({"images": {"ad_image.png": {"hash": "e2esynthetichash"}}})
    if method == "GET" and len(parts) == 1 and path.startswith("act_"):
        return JSONResponse({"id": path, **STATE.account})
    if method == "GET" and len(parts) == 2 and parts[0].startswith("act_"):
        # Reconciliation lookups by name reference: list the objects created under this edge with their names.
        rows = [{"id": oid, "name": meta["name"], "status": STATE.statuses.get(oid, "PAUSED"),
                 "effective_status": STATE.statuses.get(oid, "PAUSED")}
                for oid, meta in STATE.names.items() if meta["edge"] == parts[1]]
        return JSONResponse({"data": rows})
    if method == "POST" and len(parts) == 2 and parts[0].startswith("act_"):
        oid = STATE.new_id()
        payload = body if isinstance(body, dict) else {}
        with STATE.lock:
            STATE.names[oid] = {"name": str(payload.get("name", "")), "edge": parts[1], "account": parts[0]}
            if "status" in payload:
                STATE.statuses[oid] = str(payload["status"])
            if "daily_budget" in payload:
                STATE.budgets[oid] = str(payload["daily_budget"])
        return JSONResponse({"id": oid})
    if method == "GET" and len(parts) == 1:
        status = STATE.statuses.get(path, "PAUSED")
        return JSONResponse({"id": path, "status": status, "effective_status": status,
                             "daily_budget": STATE.budgets.get(path, "40000"), "name": STATE.names.get(path, {}).get("name", "x")})
    if method == "POST" and len(parts) == 1:
        payload = body if isinstance(body, dict) else {}
        with STATE.lock:
            if "status" in payload:
                STATE.statuses[path] = str(payload["status"])
            if "daily_budget" in payload:
                STATE.budgets[path] = str(payload["daily_budget"])
        return JSONResponse({"success": True})
    return _error(100, subcode=33)


def set_rules(rules: list[dict]) -> None:
    parsed = [Rule(method=str(r.get("method", "*")).upper(), path=re.compile(str(r["path"])), mode=str(r["mode"]),
                   times=r.get("times", 1), status=int(r.get("status", 400)), body=r.get("body"), delay=float(r.get("delay", 5.0)))
              for r in rules]
    for rule in parsed:
        if rule.mode not in ("timeout", "timeout_after_apply", "error", "drop"):
            raise ValueError(f"unknown scenario mode {rule.mode}")
    with STATE.lock:
        STATE.rules = parsed


def snapshot() -> dict:
    with STATE.lock:
        return {"requests": list(STATE.requests), "statuses": dict(STATE.statuses), "budgets": dict(STATE.budgets)}
