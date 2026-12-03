#!/usr/bin/env python3
"""Claude bridge: lets NADIA (in Docker) use the host's Claude Code CLI and Claude subscription.

Runs on the host as the Linux user that is logged in to the CLI (``mansi``), stdlib only (no pip install).

    POST /v1/structured   Authorization: Bearer <CLAUDE_BRIDGE_TOKEN>
    body  {"system": str, "user": str, "schema": {...JSON schema...}, "model": str}
    200   {"exitCode": int, "stdout": str, "stderr": str}   (the CLI's own --output-format json result; NADIA parses it)
    401   bad/missing token · 413 body over 1 MB · 400 bad body · 429 queue full · 504 CLI timeout
    GET  /healthz         200 {"ok": true, "busy": n, "queued": n}  (no auth, no details)

Safety:
* binds 127.0.0.1 and the Docker bridge gateway only (``CLAUDE_BRIDGE_BIND``), never 0.0.0.0 by default;
* the token is compared in constant time;
* one CLI call at a time (``CLAUDE_BRIDGE_CONCURRENCY``) plus a small wait queue (``CLAUDE_BRIDGE_QUEUE``); more → 429;
* the CLI runs with no shell, in an empty temp dir, with a minimal environment, no tools / MCP / settings / slash commands
  / saved session, the prompt on stdin, and a timeout;
* logs only timings and outcome — never prompts, outputs or the token.

Environment:
    CLAUDE_BRIDGE_TOKEN        required (long random string; the same value as NADIA's AI_CLI_BRIDGE_TOKEN)
    CLAUDE_BRIDGE_BIND         comma-separated addresses, default "127.0.0.1,172.17.0.1"
    CLAUDE_BRIDGE_PORT         default 8765
    CLAUDE_BRIDGE_CLI          path to claude (default: `claude` on PATH, then ~/.local/bin/claude)
    CLAUDE_BRIDGE_TIMEOUT      seconds per CLI call, default 120
    CLAUDE_BRIDGE_CONCURRENCY  default 1
    CLAUDE_BRIDGE_QUEUE        waiting requests allowed, default 4
    CLAUDE_BRIDGE_ALLOWED_MODELS  optional comma-separated allow-list of model ids
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_BODY = 1024 * 1024
MAX_SCHEMA = 64 * 1024
ENV_ALLOW = {"PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
             "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "CLAUDE_CONFIG_DIR", "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE",
             "SSL_CERT_DIR", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy",
             # Windows (only for running the bridge locally in tests)
             "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "HOMEDRIVE", "HOMEPATH"}
ENV_FIXED = {"CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1", "NO_COLOR": "1"}

log = logging.getLogger("claude-bridge")


class Config:
    def __init__(self, env: dict[str, str] | None = None) -> None:
        env = dict(os.environ) if env is None else env
        self.token = env.get("CLAUDE_BRIDGE_TOKEN", "")
        if len(self.token) < 24:
            raise SystemExit("CLAUDE_BRIDGE_TOKEN must be set (at least 24 characters).")
        self.binds = [b.strip() for b in env.get("CLAUDE_BRIDGE_BIND", "127.0.0.1,172.17.0.1").split(",") if b.strip()]
        self.port = int(env.get("CLAUDE_BRIDGE_PORT", "8765"))
        self.timeout = float(env.get("CLAUDE_BRIDGE_TIMEOUT", "120"))
        self.concurrency = max(1, int(env.get("CLAUDE_BRIDGE_CONCURRENCY", "1")))
        self.queue = max(0, int(env.get("CLAUDE_BRIDGE_QUEUE", "4")))
        self.models = {m.strip() for m in env.get("CLAUDE_BRIDGE_ALLOWED_MODELS", "").split(",") if m.strip()}
        cli = env.get("CLAUDE_BRIDGE_CLI") or shutil.which("claude") or str(Path.home() / ".local" / "bin" / "claude")
        self.cli = cli
        self.child_env = {k: v for k, v in env.items() if k in ENV_ALLOW}
        self.child_env.update(ENV_FIXED)


class Gate:
    """``concurrency`` running + ``queue`` waiting; anything more is refused (429)."""

    def __init__(self, concurrency: int, queue: int) -> None:
        self.sem = threading.BoundedSemaphore(concurrency)
        self._lock = threading.Lock()
        self._limit = concurrency + queue
        self.inside = 0
        self.busy = 0

    def enter(self) -> bool:
        with self._lock:
            if self.inside >= self._limit:
                return False
            self.inside += 1
        return True

    def leave(self) -> None:
        with self._lock:
            self.inside -= 1


def run_cli(cfg: Config, system: str, user: str, schema: dict, model: str) -> tuple[int, str, str]:
    head = [sys.executable, cfg.cli] if cfg.cli.endswith(".py") else [cfg.cli]  # .py = a test double
    command = [*head, "-p", "--system-prompt", system, "--json-schema", json.dumps(schema, separators=(",", ":")),
               "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence",
               "--model", model, "--output-format", "json"]
    with tempfile.TemporaryDirectory(prefix="claude-bridge-") as cwd:
        done = subprocess.run(command, input=user, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=cfg.timeout, cwd=cwd, env=cfg.child_env, shell=False)
    return done.returncode, done.stdout or "", (done.stderr or "")[-4000:]


def make_handler(cfg: Config, gate: Gate):
    class Handler(BaseHTTPRequestHandler):
        server_version = "claude-bridge"
        sys_version = ""

        def log_message(self, fmt: str, *args) -> None:  # the default logs request lines; we log our own (timings only)
            return

        def _send(self, status: int, body: dict) -> None:
            data = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/healthz":
                self._send(200, {"ok": True, "busy": gate.busy, "queued": max(0, gate.inside - gate.busy)})
            else:
                self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            started = time.monotonic()
            if self.path != "/v1/structured":
                self._send(404, {"error": "not_found"})
                return
            auth = self.headers.get("authorization", "")
            presented = auth[7:] if auth.lower().startswith("bearer ") else ""
            if not hmac.compare_digest(presented.encode("utf-8"), cfg.token.encode("utf-8")):
                self._send(401, {"error": "unauthorized"})
                return
            try:
                length = int(self.headers.get("content-length", "0"))
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY:
                self._send(413, {"error": "too_large"})
                return
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                system, user, schema, model = body["system"], body["user"], body["schema"], body["model"]
                if not all(isinstance(v, str) for v in (system, user, model)) or not isinstance(schema, dict):
                    raise ValueError
                if len(json.dumps(schema)) > MAX_SCHEMA or not model.replace("-", "").replace(".", "").replace("_", "").isalnum():
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                self._send(400, {"error": "bad_request"})
                return
            if cfg.models and model not in cfg.models:
                self._send(400, {"error": "model_not_allowed"})
                return
            if not gate.enter():
                log.info("refused: queue full")
                self._send(429, {"error": "busy"})
                return
            outcome = "ok"
            try:
                with gate.sem:
                    gate.busy += 1
                    try:
                        code, stdout, stderr = run_cli(cfg, system, user, schema, model)
                    finally:
                        gate.busy -= 1
                outcome = f"exit={code}"
                self._send(200, {"exitCode": code, "stdout": stdout, "stderr": stderr})
            except subprocess.TimeoutExpired:
                outcome = "timeout"
                self._send(504, {"error": "timeout"})
            except OSError:
                outcome = "cli_not_startable"
                self._send(502, {"error": "cli_unavailable"})
            finally:
                gate.leave()
                log.info("call %s in %.1fs", outcome, time.monotonic() - started)

    return Handler


def serve(cfg: Config) -> list[ThreadingHTTPServer]:
    gate = Gate(cfg.concurrency, cfg.queue)
    handler = make_handler(cfg, gate)
    servers = []
    for address in cfg.binds:
        try:
            server = ThreadingHTTPServer((address, cfg.port), handler)
        except OSError as exc:
            log.warning("cannot bind %s:%s (%s)", address, cfg.port, exc.strerror)
            continue
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        log.info("listening on %s:%s", address, server.server_address[1])
    if not servers:
        raise SystemExit("claude-bridge could not bind any address.")
    return servers


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", stream=sys.stdout)
    cfg = Config()
    serve(cfg)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
