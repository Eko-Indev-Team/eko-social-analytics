"""A small client for Kiosk KAI, Eko's read-only MCP server (streamable HTTP, JSON-RPC 2.0).

Protocol (MCP spec 2025-06-18, "Streamable HTTP" transport):
1. ``POST`` ``initialize`` → the server may answer with an ``Mcp-Session-Id`` header; every later request sends it back,
   together with ``MCP-Protocol-Version``;
2. ``POST`` the ``notifications/initialized`` notification (no id; the server answers 202);
3. ``POST`` ``tools/list`` / ``tools/call``.
A response is either ``application/json`` or a ``text/event-stream`` whose ``data:`` lines carry the JSON-RPC message.

Auth: ``KIOSK_KAI_TOKEN`` as ``Authorization: Bearer``. No token → ``KaiNotConfigured`` (the source is not configured).
Kai never returns a person's name or number; this client only passes through what it returns. Tests use a fake server
(an ``httpx.MockTransport``); nothing here is ever called against the real server in tests.
"""

from __future__ import annotations

import itertools
import json
from typing import Any

import httpx

from app.core.config import Settings

PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "nadia-funnel-roi", "version": "1.0"}


class KaiError(Exception):
    """Kai could not be reached or answered with an error (safe message, no token)."""


class KaiNotConfigured(KaiError):
    pass


def kai_configured(settings: Settings) -> bool:
    token = getattr(settings, "kiosk_kai_token", None)
    return bool(token and token.get_secret_value().strip() and getattr(settings, "kiosk_kai_url", None))


class KioskKaiClient:
    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> None:
        if not kai_configured(settings):
            raise KaiNotConfigured("KIOSK_KAI_TOKEN is not set")
        self._url = settings.kiosk_kai_url
        self._token = settings.kiosk_kai_token.get_secret_value().strip()
        self._http = httpx.Client(transport=transport, timeout=httpx.Timeout(float(getattr(settings, "kiosk_kai_timeout_seconds", 20.0))),
                                  follow_redirects=False)
        self._session_id: str | None = None
        self._ids = itertools.count(1)
        self._ready = False

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> KioskKaiClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---------------------------------------------------------------------------------------------- plumbing
    def _headers(self) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": PROTOCOL_VERSION}
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    def _post(self, message: dict[str, Any]) -> httpx.Response:
        try:
            response = self._http.post(self._url, content=json.dumps(message), headers=self._headers())
        except httpx.TimeoutException:
            raise KaiError("Kiosk KAI did not answer in time") from None
        except httpx.HTTPError:
            raise KaiError("Kiosk KAI could not be reached") from None
        if response.status_code in (401, 403):
            raise KaiError("Kiosk KAI refused the token (check KIOSK_KAI_TOKEN)")
        if response.status_code >= 400:
            raise KaiError(f"Kiosk KAI answered HTTP {response.status_code}")
        return response

    @staticmethod
    def _message(response: httpx.Response, request_id: int) -> dict[str, Any]:
        ctype = response.headers.get("content-type", "")
        candidates: list[Any] = []
        if "text/event-stream" in ctype:
            for line in response.text.splitlines():
                if line.startswith("data:"):
                    try:
                        candidates.append(json.loads(line[5:].strip()))
                    except ValueError:
                        continue
        else:
            try:
                body = response.json()
            except ValueError:
                raise KaiError("Kiosk KAI sent a response that is not JSON") from None
            candidates = body if isinstance(body, list) else [body]
        for msg in candidates:
            if isinstance(msg, dict) and msg.get("id") == request_id:
                if msg.get("error"):
                    err = msg["error"] if isinstance(msg["error"], dict) else {}
                    raise KaiError(f"Kiosk KAI error: {str(err.get('message') or 'unknown')[:200]}")
                return msg.get("result") or {}
        raise KaiError("Kiosk KAI sent no answer to the request")

    def _request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        request_id = next(self._ids)
        response = self._post({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}})
        return self._message(response, request_id)

    def initialize(self) -> dict[str, Any]:
        request_id = next(self._ids)
        response = self._post({"jsonrpc": "2.0", "id": request_id, "method": "initialize",
                               "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {}, "clientInfo": CLIENT_INFO}})
        self._session_id = response.headers.get("mcp-session-id") or self._session_id
        result = self._message(response, request_id)
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._ready = True
        return result

    # ------------------------------------------------------------------------------------------------- tools
    def list_tools(self) -> list[dict[str, Any]]:
        if not self._ready:
            self.initialize()
        return list(self._request("tools/list").get("tools") or [])

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """The tool's JSON result: ``structuredContent`` when given, else the first text content parsed as JSON."""
        if not self._ready:
            self.initialize()
        result = self._request("tools/call", {"name": name, "arguments": arguments or {}})
        if result.get("isError"):
            text = next((c.get("text") for c in result.get("content") or [] if isinstance(c, dict) and c.get("type") == "text"), "")
            raise KaiError(f"Kiosk KAI tool {name} failed: {str(text)[:200]}")
        structured = result.get("structuredContent")
        if isinstance(structured, dict):
            # FastMCP wraps non-object returns as {"result": ...}
            return structured.get("result") if set(structured) == {"result"} and isinstance(structured.get("result"), dict) else structured
        for content in result.get("content") or []:
            if isinstance(content, dict) and content.get("type") == "text":
                try:
                    parsed = json.loads(content.get("text") or "")
                except ValueError:
                    continue
                if isinstance(parsed, dict):
                    return parsed
        raise KaiError(f"Kiosk KAI tool {name} returned no JSON")
