"""``claude_cli`` provider, limits plumbing and the host bridge — against a fake ``claude`` (never the real CLI)."""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from app.ai import claude_cli, limits
from app.ai.errors import AIAuthError, AIDisabledError, AIInvalidOutputError, AIProviderUnavailableError, AIRateLimitedError, AITimeoutError
from app.ai.providers import ClaudeCLIProvider, build_provider
from app.ai.safety import mask_payload, mask_pii
from app.ai.schemas import ReplyDraft, json_schema
from app.core.config import DEFAULT_CLI_MODEL

from .conftest import UNREACHABLE_DB, make_settings
from .fake_claude import make_fake_cli

REPO = Path(__file__).resolve().parents[2]
SCHEMA = json_schema(ReplyDraft)
GOOD = {"reply": "Thank you {name}!", "intent": "positive_feedback", "confidence": 0.9}


def cli_settings(path: Path | str | None = None, **overrides):
    return make_settings(UNREACHABLE_DB, ai_provider="claude_cli", ai_cli_path=str(path) if path else None, **overrides)


@pytest.fixture
def fake(tmp_path):
    return make_fake_cli(tmp_path / "cli").set("ok", data=GOOD)


def call(provider):
    return provider.complete_structured(system="sys prompt", user="<<<INPUT_JSON\n{\"comment\": \"zq-user-marker\"}\nINPUT_JSON>>>", schema_name="ReplyDraft",
                                        schema=SCHEMA, max_output_tokens=200)


# ------------------------------------------------------------------------------------------------ config
def test_config_defaults_and_validation(fake):
    s = cli_settings(fake.path)
    assert s.ai_model == DEFAULT_CLI_MODEL == "claude-haiku-5-5"
    assert s.ai_api_key is None and s.ai_enabled
    assert (s.ai_cli_max_concurrency, s.ai_daily_call_limit, s.ai_hourly_call_limit, s.ai_cli_timeout_seconds) == (1, 200, 20, 120.0)
    assert cli_settings(fake.path, ai_model="claude-sonnet-4-6").ai_model == "claude-sonnet-4-6"
    with pytest.raises(ValidationError):
        cli_settings(None, ai_cli_bridge_url="http://host.docker.internal:8765")  # a URL without a token
    bridged = cli_settings(None, ai_cli_bridge_url="http://host.docker.internal:8765", ai_cli_bridge_token="t" * 32)
    assert bridged.ai_enabled


def test_tests_never_discover_the_real_cli(monkeypatch, tmp_path):
    # Even with a "claude" on PATH, the test environment never auto-discovers it: only an explicit AI_CLI_PATH counts.
    s = cli_settings(None)
    assert not s.ai_enabled
    with pytest.raises(AIDisabledError):
        build_provider(s)


# ------------------------------------------------------------------------------------------- discovery
def test_windows_path_discovery_picks_the_newest_bundled_cli(tmp_path):
    local = tmp_path / "LocalAppData"
    for version in ("2.1.9", "2.1.330", "2.1.40"):
        exe = local / "Claude-Data" / "claude_abc123" / "claude-code" / version / "f00d" / "claude.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"")
    env = {"LOCALAPPDATA": str(local), "PATH": ""}
    found = claude_cli.discover_claude_cli(env=env, windows=True)
    assert found and Path(found).parts[-3] == "2.1.330"
    assert claude_cli.find_claude_cli(None, discover=False, env=env, windows=True) is None
    explicit = tmp_path / "my-claude.exe"
    explicit.write_bytes(b"")
    assert claude_cli.find_claude_cli(str(explicit), env=env, windows=True) == str(explicit)
    assert claude_cli.find_claude_cli(str(tmp_path / "missing.exe"), env=env, windows=True) is None


def test_discovery_falls_back_to_local_bin(tmp_path):
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    (home / ".local" / "bin" / "claude").write_bytes(b"")
    assert claude_cli.discover_claude_cli(env={"HOME": str(home), "PATH": ""}, windows=False) == str(home / ".local" / "bin" / "claude")
    assert claude_cli.discover_claude_cli(env={"HOME": str(tmp_path / "nobody"), "PATH": ""}, windows=False) is None


# ------------------------------------------------------------------------------------------------- calls
def test_success_command_stdin_and_usage(fake):
    result = call(ClaudeCLIProvider(cli_settings(fake.path)))
    assert result.data == GOOD and result.calls == 1
    assert result.model == DEFAULT_CLI_MODEL
    assert (result.input_tokens, result.output_tokens, result.cost_usd) == (105, 20, 0.0012)
    [logged] = fake.calls()
    argv = logged["argv"]
    assert argv[0] == "-p" and "--model" in argv and argv[argv.index("--model") + 1] == DEFAULT_CLI_MODEL
    for flag in ("--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
        assert flag in argv
    assert argv[argv.index("--tools") + 1] == "" and argv[argv.index("--setting-sources") + 1] == ""
    assert argv[argv.index("--output-format") + 1] == "json" and json.loads(argv[argv.index("--json-schema") + 1]) == SCHEMA
    assert argv[argv.index("--system-prompt") + 1] == "sys prompt"
    # The user prompt goes on stdin, never on the command line.
    assert "zq-user-marker" in logged["stdin"] and not any("zq-user-marker" in a for a in argv)
    assert Path(logged["cwd"]).name.startswith("nadia-ai-")


def test_invalid_output_is_retried_once(fake):
    fake.set("invalid_once", data=GOOD)
    result = call(ClaudeCLIProvider(cli_settings(fake.path)))
    assert result.data == GOOD and result.calls == 2 and len(fake.calls()) == 2
    fake.reset_calls()
    fake.set("invalid")
    with pytest.raises(AIInvalidOutputError) as err:
        call(ClaudeCLIProvider(cli_settings(fake.path)))
    assert err.value.calls == 2 and len(fake.calls()) == 2  # once, then give up: no retry storm


def test_not_logged_in_maps_to_auth_error(fake):
    fake.set("not_logged_in")
    with pytest.raises(AIAuthError):
        call(ClaudeCLIProvider(cli_settings(fake.path)))
    assert len(fake.calls()) == 1


def test_usage_limit_maps_to_rate_limited_with_reset(fake):
    fake.set("usage_limit", reset=int(time.time()) + 1800)
    with pytest.raises(AIRateLimitedError) as err:
        call(ClaudeCLIProvider(cli_settings(fake.path)))
    assert 1700 < err.value.retry_after <= 1800 and "resets" in err.value.safe_message
    assert len(fake.calls()) == 1


def test_timeout(fake):
    fake.set("sleep", seconds=5, data=GOOD)
    with pytest.raises(AITimeoutError):
        call(ClaudeCLIProvider(cli_settings(fake.path, ai_cli_timeout_seconds=1)))


def test_env_secrets_are_stripped(fake, monkeypatch):
    provider = ClaudeCLIProvider(cli_settings(fake.path))  # settings first: they read the environment too
    for name, value in {"DATABASE_URL": "postgresql://x", "SECRET_KEY": "s", "INSTAGRAM_APP_SECRET": "i", "FACEBOOK_APP_SECRET": "f",
                        "META_ADS_ACCESS_TOKEN": "m", "GOOGLE_CLIENT_SECRET": "g", "SMTP_PASSWORD": "p", "KIOSK_KAI_TOKEN": "k",
                        "AI_API_KEY": "a", "REDIS_URL": "redis://x", "ANTHROPIC_API_KEY": "sk-ant", "AI_CLI_BRIDGE_TOKEN": "b",
                        "RANDOM_APP_SETTING": "r"}.items():
        monkeypatch.setenv(name, value)
    call(provider)
    env = {n.upper() for n in fake.calls()[0]["env"]}
    leaked = {n for n in env if n.startswith(claude_cli.ENV_DENY_PREFIXES) or n == "RANDOM_APP_SETTING"}
    assert not leaked
    assert "PATH" in env and "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC" in env


def test_child_env_unit():
    env = claude_cli.child_env({"PATH": "/bin", "HOME": "/home/m", "DATABASE_URL": "x", "REDIS_PASSWORD": "y", "ANTHROPIC_API_KEY": "z",
                                "SMTP_HOST": "h", "Path": "C:/x"})
    assert set(env) == {"PATH", "HOME", "Path", *claude_cli.ENV_FIXED}


def test_pii_is_masked():
    text = "Call me on +91 98765 43210 or 9876543210, mail asha.k@example.com, aadhaar 2345 6789 0123, PIN 110001"
    masked = mask_pii(text)
    for secret in ("98765", "9876543210", "asha.k@", "2345 6789", "0123"):
        assert secret not in masked
    assert "110001" in masked and "[phone]" in masked and "[email]" in masked and "[id-number]" in masked
    assert mask_payload({"a": ["x 9876543210"], "n": 3}) == {"a": ["x [phone]"], "n": 3}


def test_concurrency_one_serialises_threads(fake):
    fake.set("sleep", seconds=0.4, data=GOOD)
    provider = ClaudeCLIProvider(cli_settings(fake.path))
    errors: list[Exception] = []

    def worker():
        try:
            call(provider)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    a, b = sorted(fake.calls(), key=lambda c: c["start"])
    assert b["start"] >= a["end"]  # never overlapping


class FakeRedis:
    """Just enough Redis for the slot lock and the counters."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.lock = threading.Lock()

    def set(self, key, value, nx=False, px=None):
        with self.lock:
            if nx and key in self.data:
                return None
            self.data[key] = value
            return True

    def eval(self, script, numkeys, key, token):
        with self.lock:
            if self.data.get(key) == token:
                del self.data[key]
                return 1
            return 0

    def mget(self, keys):
        return [self.data.get(k) for k in keys]

    def incrby(self, key, n):
        with self.lock:
            self.data[key] = str(int(self.data.get(key) or 0) + n)

    def expire(self, key, ttl):
        return True


def test_redis_slot_lock_serialises_and_releases(fake, monkeypatch):
    redis = FakeRedis()
    monkeypatch.setitem(limits.redis_override, "redis://fake:6379/0", redis)
    settings = cli_settings(fake.path, redis_url="redis://fake:6379/0")
    with limits.cli_slot(settings):
        assert "nadia:ai:cli-slot:0" in redis.data
        with pytest.raises(limits.SlotBusy):
            with limits.cli_slot(settings, wait_seconds=0.3, poll=0.05):
                pass
    assert "nadia:ai:cli-slot:0" not in redis.data
    fake.set("sleep", seconds=0.3, data=GOOD)
    provider = ClaudeCLIProvider(settings)
    threads = [threading.Thread(target=call, args=(provider,)) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    a, b = sorted(fake.calls(), key=lambda c: c["start"])
    assert b["start"] >= a["end"]


def test_busy_slot_is_a_soft_failure(fake):
    settings = cli_settings(fake.path, ai_cli_timeout_seconds=1)
    provider = ClaudeCLIProvider(settings)
    with limits.cli_slot(settings):
        with pytest.raises(AIProviderUnavailableError) as err:
            provider.complete_structured(system="s", user="u", schema_name="ReplyDraft", schema=SCHEMA, max_output_tokens=10)
    assert err.value.calls == 0 and fake.calls() == []


# ---------------------------------------------------------------------------------------------- parsing
def test_classify_failure_and_parse():
    assert claude_cli.classify_failure("Invalid API key · Please run /login")[0] == "auth"
    kind, retry, hint = claude_cli.classify_failure("Claude AI usage limit reached|2000000000", now=1999999000)
    assert kind == "rate_limited" and retry == 1000 and hint
    assert claude_cli.classify_failure("5-hour limit reached ∙ resets 3pm")[2] == "3pm"
    assert claude_cli.classify_failure("something else")[0] == "other"
    parsed = claude_cli.parse_output('log line\n{"result": "{\\"a\\": 1}", "usage": {"input_tokens": 3, "output_tokens": 4}}')
    assert parsed.data == {"a": 1} and (parsed.input_tokens, parsed.output_tokens) == (3, 4)
    assert claude_cli.parse_output("not json") is None


def test_schema_errors():
    assert claude_cli.schema_errors(GOOD, SCHEMA) == []
    assert claude_cli.schema_errors({**GOOD, "intent": "nope"}, SCHEMA)
    assert claude_cli.schema_errors({**GOOD, "extra": 1}, SCHEMA)
    assert claude_cli.schema_errors({"reply": "x"}, SCHEMA)
    assert claude_cli.schema_errors({**GOOD, "confidence": 2}, SCHEMA)


# ------------------------------------------------------------------------------------------ bridge client
def test_bridge_client(fake):
    seen: list[httpx.Request] = []
    stdout = json.dumps({"is_error": False, "structured_output": GOOD, "modelUsage": {"claude-haiku-5-5": {"inputTokens": 7, "outputTokens": 3}}})

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        token = request.headers.get("authorization")
        if token != "Bearer " + "t" * 32:
            return httpx.Response(401, json={"error": "unauthorized"})
        body = json.loads(request.content)
        if body["user"] == "busy":
            return httpx.Response(429, json={"error": "busy"})
        return httpx.Response(200, json={"exitCode": 0, "stdout": stdout, "stderr": ""})

    s = cli_settings(None, ai_cli_bridge_url="http://bridge.test:8765", ai_cli_bridge_token="t" * 32)
    provider = ClaudeCLIProvider(s, transport=httpx.MockTransport(handler))
    result = call(provider)
    assert result.data == GOOD and (result.input_tokens, result.output_tokens) == (7, 3)
    body = json.loads(seen[0].content)
    assert set(body) == {"system", "user", "schema", "model"} and body["model"] == DEFAULT_CLI_MODEL
    assert str(seen[0].url) == "http://bridge.test:8765/v1/structured" and fake.calls() == []  # no local CLI in bridge mode
    with pytest.raises(AIProviderUnavailableError):
        provider.complete_structured(system="s", user="busy", schema_name="ReplyDraft", schema=SCHEMA, max_output_tokens=10)
    bad = cli_settings(None, ai_cli_bridge_url="http://bridge.test:8765", ai_cli_bridge_token="x" * 32)
    with pytest.raises(AIAuthError):
        call(ClaudeCLIProvider(bad, transport=httpx.MockTransport(handler)))


# ------------------------------------------------------------------------------------------ bridge server
def _load_bridge():
    spec = importlib.util.spec_from_file_location("claude_bridge", REPO / "deploy" / "claude-bridge" / "bridge.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["claude_bridge"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def bridge(fake):
    module = _load_bridge()
    token = "b" * 40
    import os

    cfg = module.Config({**os.environ, "CLAUDE_BRIDGE_TOKEN": token, "CLAUDE_BRIDGE_BIND": "127.0.0.1", "CLAUDE_BRIDGE_PORT": "0",
                         "CLAUDE_BRIDGE_CLI": str(fake.path), "CLAUDE_BRIDGE_QUEUE": "0", "CLAUDE_BRIDGE_TIMEOUT": "10"})
    servers = module.serve(cfg)
    port = servers[0].server_address[1]
    yield f"http://127.0.0.1:{port}", token
    for server in servers:
        server.shutdown()
        server.server_close()


def test_bridge_server_auth_and_success(bridge, fake):
    url, token = bridge
    body = {"system": "s", "user": "hello on stdin", "schema": SCHEMA, "model": "claude-haiku-5-5"}
    assert httpx.post(f"{url}/v1/structured", json=body).status_code == 401
    assert httpx.post(f"{url}/v1/structured", json=body, headers={"authorization": "Bearer wrong"}).status_code == 401
    response = httpx.post(f"{url}/v1/structured", json=body, headers={"authorization": f"Bearer {token}"}, timeout=30)
    assert response.status_code == 200
    out = response.json()
    assert out["exitCode"] == 0 and json.loads(out["stdout"])["structured_output"] == GOOD
    assert fake.calls()[0]["stdin"] == "hello on stdin"
    # A body over 1 MB is refused from its Content-Length, before anything is read.
    import socket

    host, port = url.removeprefix("http://").split(":")
    with socket.create_connection((host, int(port)), timeout=10) as sock:
        head = ["POST /v1/structured HTTP/1.1", "Host: x", f"Authorization: Bearer {token}", "Content-Type: application/json",
                f"Content-Length: {1024 * 1024 + 1}", "", ""]
        sock.sendall("\r\n".join(head).encode())
        assert b" 413 " in sock.recv(64)
    assert httpx.get(f"{url}/healthz").json()["ok"] is True


def test_bridge_server_queue_full_is_429(bridge, fake):
    url, token = bridge
    fake.set("sleep", seconds=1.0, data=GOOD)
    body = {"system": "s", "user": "u", "schema": SCHEMA, "model": "claude-haiku-5-5"}
    results: list[int] = []

    def post():
        results.append(httpx.post(f"{url}/v1/structured", json=body, headers={"authorization": f"Bearer {token}"}, timeout=30).status_code)

    first = threading.Thread(target=post)
    first.start()
    time.sleep(0.3)  # the first call is running; with queue 0 the second is refused
    post()
    first.join()
    assert sorted(results) == [200, 429]


def test_provider_through_the_bridge_server(bridge, fake):
    url, token = bridge
    s = cli_settings(None, ai_cli_bridge_url=url, ai_cli_bridge_token=token)
    result = call(ClaudeCLIProvider(s))
    assert result.data == GOOD and len(fake.calls()) == 1
